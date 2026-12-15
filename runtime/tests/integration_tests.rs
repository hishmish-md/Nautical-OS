use std::collections::BTreeMap;
use std::fs;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::thread;

use nautical_model::checksum::{
    compute_model_checksums, parse_sha256sums, sha256_bytes, verify_checksum_map,
    verify_directory_manifest,
};
use nautical_model::cli::parse_args;
use nautical_model::commands::dispatch;
use nautical_model::config::{
    now_epoch_secs, ModelFormat, Preferences, ProviderKind, ProviderPreference, RuntimeState,
    UserConfig,
};
use nautical_model::error::NauticalError;
use nautical_model::http_probe::{check_health, parse_activity_metrics, HealthStatus};
use nautical_model::paths::{RuntimePaths, LOOPBACK_HOST, SERVED_MODEL_ALIAS};
use nautical_model::provider::{
    build_launch_spec, compute_gpu_memory_plan, parse_nvidia_smi_csv, select_provider,
    LaunchOverrides, ModelPayloads, NvidiaVram, ProfileKind, RuntimeCapabilities,
};
use nautical_model::validate::{
    inspect_gguf_file, inspect_hf_directory, inspect_model_path, validate_and_canonicalize_path,
};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn unique_temp_dir(label: &str) -> PathBuf {
    let n = COUNTER.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!(
        "nautical-model-test-{}-{}-{n}",
        label,
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).expect("create temp test dir");
    dir
}

fn fixture_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("fixtures")
        .join("models")
}

fn write_valid_gguf(path: &Path) {
    let mut bytes = Vec::new();
    bytes.extend_from_slice(b"GGUF");
    bytes.extend_from_slice(&3u32.to_le_bytes()); // GGUF v3
    bytes.extend_from_slice(&0u64.to_le_bytes()); // tensor_count
    bytes.extend_from_slice(&0u64.to_le_bytes()); // metadata_kv_count
    bytes.extend_from_slice(&[0u8; 16]);
    fs::write(path, bytes).expect("write valid gguf fixture");
}

fn create_fake_executable(path: &Path) {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).expect("create fake bin dir");
    }
    fs::write(path, "#!/bin/sh\nexit 0\n").expect("write fake bin");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mut perms = fs::metadata(path).unwrap().permissions();
        perms.set_mode(0o755);
        fs::set_permissions(path, perms).unwrap();
    }
}

fn copy_dir_files(src: &Path, dst: &Path) {
    fs::create_dir_all(dst).expect("create dst dir");
    for entry in fs::read_dir(src).expect("read src dir") {
        let entry = entry.unwrap();
        let p = entry.path();
        if p.is_file() {
            fs::copy(&p, dst.join(entry.file_name())).expect("copy fixture file");
        }
    }
}

fn make_test_paths(root: &Path) -> RuntimePaths {
    RuntimePaths {
        model_dir: root.join("models"),
        gpu_vllm_bin: root.join("bin/gpu-vllm"),
        cpu_vllm_bin: root.join("bin/cpu-vllm"),
        llama_server_bin: root.join("bin/llama-server"),
        system_config_path: root.join("etc/model-defaults.toml"),
        user_config_path: root.join("config/model.toml"),
        state_path: root.join("state/model-state.toml"),
        port: 18787,
    }
}

#[test]
fn sha256_matches_nist_vectors() {
    assert_eq!(
        sha256_bytes(b""),
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    );
    assert_eq!(
        sha256_bytes(b"abc"),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    assert_eq!(
        sha256_bytes(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
        "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
    );
}

#[test]
fn sha256sums_manifest_validation_and_traversal_rejection() {
    let valid = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  config.json\n";
    let parsed = parse_sha256sums(valid).expect("valid manifest");
    assert_eq!(parsed.len(), 1);

    let traversal =
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  ../etc/passwd\n";
    let err = parse_sha256sums(traversal).unwrap_err();
    assert!(matches!(err, NauticalError::SecurityViolation(_)));
}

#[test]
fn nvidia_smi_csv_parser_handles_valid_and_fallback_cases() {
    // RTX 5060 Ti 16GB typical output
    let vram = parse_nvidia_smi_csv("16384, 15120\n").expect("parse valid csv");
    assert_eq!(vram.total_mib, 16384);
    assert_eq!(vram.free_mib, 15120);
    assert_eq!(vram.spendable_mib(), 14096);

    // Multi-GPU and floats / leading blank lines
    let multi = parse_nvidia_smi_csv("\n[N/A], [N/A]\n16303.0, 14800.4\n8192, 7000\n")
        .expect("skip N/A and parse first valid GPU");
    assert_eq!(multi.total_mib, 16303);
    assert_eq!(multi.free_mib, 14800);

    // Invalid / missing output returns None gracefully
    assert_eq!(parse_nvidia_smi_csv(""), None);
    assert_eq!(parse_nvidia_smi_csv("[Not Supported], [Not Supported]\n"), None);
    assert_eq!(parse_nvidia_smi_csv("0, 0\n"), None);
}

#[test]
fn gpu_memory_headroom_and_auto_gguf_fallback() {
    let rtx_5060_ti = NvidiaVram {
        total_mib: 16384,
        free_mib: 15100,
    };

    // Light on 16GB GPU: capped at ~5.5 GiB (5632 / 16384 = 0.34375 -> ~0.34)
    let light_plan = compute_gpu_memory_plan(ProfileKind::Light, Some(rtx_5060_ti), 0.85, false);
    assert!(!light_plan.insufficient_for_auto);
    assert!(light_plan.warning.is_none());
    assert!((light_plan.effective_utilization - 0.34375).abs() < 0.01);

    // Full on 16GB GPU: capped at ~9.0 GiB (9216 / 16384 = 0.5625)
    let full_plan = compute_gpu_memory_plan(ProfileKind::Full, Some(rtx_5060_ti), 0.85, false);
    assert!(!full_plan.insufficient_for_auto);
    assert!((full_plan.effective_utilization - 0.5625).abs() < 0.01);

    // User explicit lower cap (e.g. 0.30) is honored even if profile cap is higher.
    let capped_plan = compute_gpu_memory_plan(ProfileKind::Full, Some(rtx_5060_ti), 0.30, false);
    assert!((capped_plan.effective_utilization - 0.30).abs() < 0.01);

    // Low VRAM for Light (< 3.75 GiB spendable: free=4608 -> spendable=3584 < 3840)
    let low_light_vram = NvidiaVram {
        total_mib: 8192,
        free_mib: 4608,
    };
    let low_light = compute_gpu_memory_plan(ProfileKind::Light, Some(low_light_vram), 0.85, false);
    assert!(low_light.insufficient_for_auto);
    assert!(low_light.warning.is_some());

    // Low VRAM for Full (< 7.0 GiB spendable: free=7680 -> spendable=6656 < 7168)
    let low_full_vram = NvidiaVram {
        total_mib: 8192,
        free_mib: 7680,
    };
    let low_full = compute_gpu_memory_plan(ProfileKind::Full, Some(low_full_vram), 0.85, false);
    assert!(low_full.insufficient_for_auto);
    assert!(low_full.warning.is_some());

    // Explicit --gpu-memory leaving < 1 GiB desktop headroom clamps and emits actionable warning.
    let tight_vram = NvidiaVram {
        total_mib: 8192,
        free_mib: 6144,
    };
    let explicit_tight = compute_gpu_memory_plan(ProfileKind::Light, Some(tight_vram), 0.90, true);
    assert!(explicit_tight.warning.as_deref().unwrap().contains("1 GiB"));
    assert!((explicit_tight.effective_utilization - (5120.0 / 8192.0)).abs() < 0.01);
}

#[test]
fn inspect_fixtures_origin_metadata_and_security_policies() {
    let fixtures = fixture_dir();

    let light = inspect_hf_directory(&fixtures.join("light")).expect("valid light fixture");
    assert_eq!(light.format, ModelFormat::HuggingFace);
    assert!(!light.gpu_only);
    assert_eq!(light.max_position_embeddings, Some(32768));
    assert_eq!(
        light.origin.as_ref().and_then(|o| o.fine_tuned),
        Some(false)
    );
    assert!(light.origin_summary().contains("upstream"));

    let light_nf4 =
        inspect_hf_directory(&fixtures.join("light_nf4")).expect("valid light_nf4 fixture");
    assert!(light_nf4.gpu_only);
    assert_eq!(light_nf4.quantization.as_deref(), Some("bitsandbytes-nf4"));

    let full = inspect_hf_directory(&fixtures.join("full")).expect("valid full fixture");
    assert_eq!(full.format, ModelFormat::HuggingFace);
    assert!(full.gpu_only);
    assert_eq!(full.quantization.as_deref(), Some("bitsandbytes-nf4"));
    assert_eq!(full.origin.as_ref().and_then(|o| o.fine_tuned), Some(true));
    assert!(full.origin_summary().contains("fine-tuned"));

    let full_awq = inspect_hf_directory(&fixtures.join("full_awq")).expect("valid full_awq fixture");
    assert!(full_awq.gpu_only);
    assert_eq!(full_awq.quantization.as_deref(), Some("awq"));
    assert_eq!(
        full_awq.origin.as_ref().and_then(|o| o.fine_tuned),
        Some(false)
    );

    // auto_map (trust_remote_code) must be rejected.
    let err = inspect_hf_directory(&fixtures.join("unsafe_remote_code")).unwrap_err();
    assert!(matches!(err, NauticalError::SecurityViolation(_)));

    // Python file inside model folder must be rejected.
    let tmp = unique_temp_dir("unsafe-py");
    copy_dir_files(&fixtures.join("light"), &tmp);
    fs::write(tmp.join("modeling_evil.py"), "print('evil')").unwrap();
    let err = inspect_hf_directory(&tmp).unwrap_err();
    assert!(matches!(err, NauticalError::SecurityViolation(_)));

    // Pickle-only weights must be rejected.
    let tmp_bin = unique_temp_dir("unsafe-pickle");
    copy_dir_files(&fixtures.join("light"), &tmp_bin);
    fs::remove_file(tmp_bin.join("model.safetensors")).unwrap();
    fs::write(tmp_bin.join("pytorch_model.bin"), b"fake-pickle").unwrap();
    let err = inspect_hf_directory(&tmp_bin).unwrap_err();
    assert!(matches!(err, NauticalError::SecurityViolation(_)));

    // Valid GGUF v3 vs corrupt GGUF.
    let tmp_gguf = unique_temp_dir("gguf");
    let valid_gguf = tmp_gguf.join("light.gguf");
    write_valid_gguf(&valid_gguf);
    let gguf_info = inspect_gguf_file(&valid_gguf).expect("valid gguf");
    assert_eq!(gguf_info.format, ModelFormat::Gguf);
    assert!(!gguf_info.gpu_only);

    let corrupt_gguf = tmp_gguf.join("corrupt.gguf");
    fs::write(&corrupt_gguf, b"NOTGGUF0000000000000000000000000").unwrap();
    let err = inspect_gguf_file(&corrupt_gguf).unwrap_err();
    assert!(matches!(err, NauticalError::ModelValidation { .. }));

    // Path with NUL byte rejected.
    let err = validate_and_canonicalize_path(Path::new("bad\0path")).unwrap_err();
    assert!(matches!(err, NauticalError::SecurityViolation(_)));

    let _ = fs::remove_dir_all(&tmp);
    let _ = fs::remove_dir_all(&tmp_bin);
    let _ = fs::remove_dir_all(&tmp_gguf);
}

#[test]
fn validated_vllm_035_argv_nf4_awq_and_cpu_fallbacks() {
    let tmp = unique_temp_dir("provider");
    let paths = make_test_paths(&tmp);
    let fixtures = fixture_dir();

    let light_hf = inspect_hf_directory(&fixtures.join("light")).unwrap();
    let light_nf4 = inspect_hf_directory(&fixtures.join("light_nf4")).unwrap();
    let full_nf4 = inspect_hf_directory(&fixtures.join("full")).unwrap();
    let full_awq = inspect_hf_directory(&fixtures.join("full_awq")).unwrap();
    let gguf_path = tmp.join("light.gguf");
    write_valid_gguf(&gguf_path);
    let light_gguf = inspect_gguf_file(&gguf_path).unwrap();

    let rtx_caps = RuntimeCapabilities {
        has_nvidia_gpu: true,
        nvidia_vram: Some(NvidiaVram {
            total_mib: 16384,
            free_mib: 15100,
        }),
        has_gpu_vllm: true,
        has_cpu_vllm: true,
        has_llama_server: true,
    };
    let prefs = Preferences::default();
    assert_eq!(prefs.max_num_seqs_gpu, 1);
    assert_eq!(prefs.max_num_seqs_cpu, 1);

    // 1. Validated Light (Qwen2.5-3B NF4) on RTX 5060 Ti 16GB:
    let payloads_light_nf4 = ModelPayloads {
        hf: Some(light_nf4),
        gguf: Some(light_gguf.clone()),
    };
    let sel = select_provider(
        &payloads_light_nf4,
        &rtx_caps,
        ProfileKind::Light,
        false,
        ProviderPreference::Auto,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .expect("select vllm-gpu for light NF4");
    assert_eq!(sel.provider, ProviderKind::VllmGpu);
    let spec = build_launch_spec(&sel, &paths, &prefs, &LaunchOverrides::default()).unwrap();
    assert!(spec.args.contains(&"--enforce-eager".to_string()));
    assert!(spec.args.windows(2).any(|w| w == ["--max-num-seqs", "1"]));
    assert!(spec.args.windows(2).any(|w| w == ["--max-model-len", "4096"]));
    assert!(spec.args.windows(2).any(|w| w == ["--served-model-name", SERVED_MODEL_ALIAS]));
    assert!(spec.args.windows(2).any(|w| w == ["--host", LOOPBACK_HOST]));
    assert!(spec.args.windows(2).any(|w| w == ["--quantization", "bitsandbytes"]));
    assert!(spec.args.windows(2).any(|w| w == ["--load-format", "bitsandbytes"]));
    assert!(!spec.args.iter().any(|a| a == "--disable-log-requests"));
    assert!(!spec.args.iter().any(|a| a.contains("trust-remote-code")));
    assert_eq!(spec.env.get("HF_HUB_OFFLINE").map(String::as_str), Some("1"));
    assert_eq!(spec.env.get("VLLM_NO_USAGE_STATS").map(String::as_str), Some("1"));
    assert_eq!(spec.env.get("VLLM_DO_NOT_TRACK").map(String::as_str), Some("1"));

    // 2. Full stock 7B AWQ infers `--quantization awq` (no bitsandbytes flags).
    let payloads_full_awq = ModelPayloads {
        hf: Some(full_awq),
        gguf: None,
    };
    let sel_awq = select_provider(
        &payloads_full_awq,
        &rtx_caps,
        ProfileKind::Full,
        false,
        ProviderPreference::Auto,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .expect("select vllm-gpu for full AWQ");
    let spec_awq = build_launch_spec(&sel_awq, &paths, &prefs, &LaunchOverrides::default()).unwrap();
    assert!(spec_awq.args.windows(2).any(|w| w == ["--quantization", "awq"]));
    assert!(!spec_awq.args.iter().any(|a| a == "bitsandbytes"));
    assert!(!spec_awq.args.iter().any(|a| a == "--disable-log-requests"));

    // 3. Auto-pick CPU GGUF when spendable VRAM < 7 GiB for Full (free=7680 -> spendable=6656).
    let low_vram_caps = RuntimeCapabilities {
        has_nvidia_gpu: true,
        nvidia_vram: Some(NvidiaVram {
            total_mib: 8192,
            free_mib: 7680,
        }),
        has_gpu_vllm: true,
        has_cpu_vllm: true,
        has_llama_server: true,
    };
    let payloads_full_both = ModelPayloads {
        hf: Some(full_nf4.clone()),
        gguf: Some(light_gguf.clone()),
    };
    let sel_auto_gguf = select_provider(
        &payloads_full_both,
        &low_vram_caps,
        ProfileKind::Full,
        false,
        ProviderPreference::Auto,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .expect("auto fallback to llama-server on low VRAM");
    assert_eq!(sel_auto_gguf.provider, ProviderKind::LlamaServer);
    assert!(!sel_auto_gguf.warnings.is_empty());

    // 4. Explicit `--provider vllm-gpu` on low VRAM is honored with an actionable warning.
    let sel_explicit_gpu = select_provider(
        &payloads_full_both,
        &low_vram_caps,
        ProfileKind::Full,
        false,
        ProviderPreference::VllmGpu,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .expect("explicit vllm-gpu honored");
    assert_eq!(sel_explicit_gpu.provider, ProviderKind::VllmGpu);
    assert!(!sel_explicit_gpu.warnings.is_empty());

    // 5. No NVIDIA GPU (e.g. AMD-only or CPU-only machine): prefers CPU GGUF, never CUDA.
    let no_nvidia_caps = RuntimeCapabilities {
        has_nvidia_gpu: false,
        nvidia_vram: None,
        has_gpu_vllm: true,
        has_cpu_vllm: true,
        has_llama_server: true,
    };
    let payloads_light_both = ModelPayloads {
        hf: Some(light_hf.clone()),
        gguf: Some(light_gguf.clone()),
    };
    let sel_no_nvidia = select_provider(
        &payloads_light_both,
        &no_nvidia_caps,
        ProfileKind::Light,
        false,
        ProviderPreference::Auto,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .expect("prefer CPU GGUF when no NVIDIA GPU");
    assert_eq!(sel_no_nvidia.provider, ProviderKind::LlamaServer);

    // 6. CPU vLLM argv also omits `--disable-log-requests` and uses `--max-num-seqs 1`.
    let payloads_light_hf_only = ModelPayloads {
        hf: Some(light_hf),
        gguf: None,
    };
    let sel_vllm_cpu = select_provider(
        &payloads_light_hf_only,
        &no_nvidia_caps,
        ProfileKind::Light,
        true,
        ProviderPreference::Auto,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .expect("select vllm-cpu");
    assert_eq!(sel_vllm_cpu.provider, ProviderKind::VllmCpu);
    let spec_vllm_cpu =
        build_launch_spec(&sel_vllm_cpu, &paths, &prefs, &LaunchOverrides::default()).unwrap();
    assert!(!spec_vllm_cpu.args.iter().any(|a| a == "--disable-log-requests"));
    assert!(spec_vllm_cpu.args.windows(2).any(|w| w == ["--max-num-seqs", "1"]));

    // 7. `start full --cpu` (bitsandbytes NF4, no GGUF) is rejected cleanly.
    let payloads_full_no_gguf = ModelPayloads {
        hf: Some(full_nf4),
        gguf: None,
    };
    let err = select_provider(
        &payloads_full_no_gguf,
        &rtx_caps,
        ProfileKind::Full,
        true,
        ProviderPreference::Auto,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .unwrap_err();
    assert!(matches!(err, NauticalError::CapabilityUnsupported(_)));

    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn cli_no_ai_mode_truthful_list_hot_import_and_checksums() {
    let tmp = unique_temp_dir("cli-flow");
    let paths = make_test_paths(&tmp);
    create_fake_executable(&paths.cpu_vllm_bin);
    create_fake_executable(&paths.llama_server_bin);

    // 1. No-AI mode: no models exist at all; list, status, and stop all succeed cleanly.
    let mut out = Vec::new();
    dispatch(parse_args(["list"]).unwrap(), &paths, &mut out).expect("list in no-ai");
    let list_text = String::from_utf8(out).unwrap();
    assert!(list_text.contains("no-ai:        supported"));
    assert!(list_text.contains("absent"));

    let mut out = Vec::new();
    dispatch(parse_args(["status"]).unwrap(), &paths, &mut out).expect("status in no-ai");
    let status_text = String::from_utf8(out).unwrap();
    assert!(status_text.contains("state: stopped (no-ai)"));
    assert!(status_text.contains("mode: no-ai"));
    assert!(status_text.contains("installed_profiles: none"));
    assert!(status_text.contains("model_alias: nautical"));

    let mut out = Vec::new();
    dispatch(parse_args(["stop"]).unwrap(), &paths, &mut out).expect("stop idempotent");
    let stop_text = String::from_utf8(out).unwrap();
    assert!(stop_text.contains("action: stopped"));

    // 2. Stage built-in light (upstream, fine_tuned=false) & full (fine-tuned, fine_tuned=true)
    // and verify truthful `list` reporting.
    let light_dir = paths.builtin_hf_dir("light");
    copy_dir_files(&fixture_dir().join("light"), &light_dir);
    let full_dir = paths.builtin_hf_dir("full");
    copy_dir_files(&fixture_dir().join("full"), &full_dir);

    let mut out = Vec::new();
    dispatch(parse_args(["list"]).unwrap(), &paths, &mut out).expect("list with profiles");
    let list_profiles = String::from_utf8(out).unwrap();
    assert!(list_profiles.contains("upstream, fine_tuned=false"));
    assert!(list_profiles.contains("fine-tuned, fine_tuned=true"));

    // 3. Hot import a custom model folder (no rebuild, pointer in user config, checksums recorded).
    let custom_dir = tmp.join("user-models/my-qwen");
    copy_dir_files(&fixture_dir().join("custom_valid"), &custom_dir);

    let mut out = Vec::new();
    dispatch(
        parse_args([
            "import",
            custom_dir.to_str().unwrap(),
            "--name",
            "my-qwen",
            "--set-default",
        ])
        .unwrap(),
        &paths,
        &mut out,
    )
    .expect("import custom model");
    let import_text = String::from_utf8(out).unwrap();
    assert!(import_text.contains("action: imported"));
    assert!(import_text.contains("name: my-qwen"));
    assert!(import_text.contains("checksums_recorded: 3"));

    // 4. Dry-run `start custom --cpu` succeeds and verifies checksums.
    let mut out = Vec::new();
    dispatch(
        parse_args(["start", "custom", "--cpu", "--dry-run"]).unwrap(),
        &paths,
        &mut out,
    )
    .expect("start custom --cpu --dry-run");
    let plan_text = String::from_utf8(out).unwrap();
    assert!(plan_text.contains("provider: vllm-cpu"));
    assert!(plan_text.contains("checksums: verified (3 files)"));
    assert!(plan_text.contains("HF_HUB_OFFLINE=1"));
    assert!(!plan_text.contains("--disable-log-requests"));

    // 5. Tampering with a weight file must fail checksum verification!
    fs::write(custom_dir.join("model.safetensors"), b"tampered-bytes").unwrap();
    let mut out = Vec::new();
    let err = dispatch(
        parse_args(["start", "custom", "--cpu", "--dry-run"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap_err();
    assert!(matches!(err, NauticalError::ChecksumMismatch { .. }));

    // 6. Verify SHA256SUMS manifest in built-in light dir.
    let (sums, _) = compute_model_checksums(&light_dir).unwrap();
    let manifest: String = sums.iter().map(|(k, v)| format!("{v}  {k}\n")).collect();
    fs::write(light_dir.join("SHA256SUMS"), manifest).unwrap();
    assert_eq!(verify_directory_manifest(&light_dir).unwrap(), Some(4));
    verify_checksum_map(&light_dir, &sums).unwrap();

    // Test directory containing a single GGUF file works with inspect_model_path.
    let gguf_folder = tmp.join("gguf-folder");
    fs::create_dir_all(&gguf_folder).unwrap();
    write_valid_gguf(&gguf_folder.join("model.gguf"));
    let inspected = inspect_model_path(&gguf_folder).unwrap();
    assert_eq!(inspected.format, ModelFormat::Gguf);

    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn prometheus_metrics_parsing_and_loopback_idle_unload() {
    let vllm_metrics = r#"
# HELP vllm:num_requests_running Number of requests currently running on GPU.
# TYPE vllm:num_requests_running gauge
vllm:num_requests_running{model_name="nautical"} 1.0
vllm:num_requests_waiting{model_name="nautical"} 2.0
vllm:request_success_total{finished_reason="stop",model_name="nautical"} 14.0
vllm:generation_tokens_total{model_name="nautical"} 1200.0
"#;
    let m = parse_activity_metrics(vllm_metrics);
    assert_eq!(m.active_requests, 3);
    assert_eq!(m.total_requests_or_tokens, 1214);

    let llama_metrics = r#"
llamacpp:requests_processing 0
llamacpp:requests_deferred 0
llamacpp:tokens_predicted_total 450
llamacpp:prompt_tokens_total 100
"#;
    let m2 = parse_activity_metrics(llama_metrics);
    assert_eq!(m2.active_requests, 0);
    assert_eq!(m2.total_requests_or_tokens, 550);

    // Spin up a minimal loopback HTTP server serving /health and /metrics.
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback");
    let port = listener.local_addr().unwrap().port();
    let handle = thread::spawn(move || {
        for _ in 0..4 {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut buf = [0u8; 1024];
                let n = stream.read(&mut buf).unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]);
                let resp = if req.starts_with("GET /health ") {
                    "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"
                } else if req.starts_with("GET /metrics ") {
                    "HTTP/1.1 200 OK\r\nContent-Length: 62\r\nConnection: close\r\n\r\nllamacpp:requests_processing 0\nllamacpp:tokens_predicted_total 10\n"
                } else {
                    "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                };
                let _ = stream.write_all(resp.as_bytes());
            }
        }
    });

    assert_eq!(check_health(port), HealthStatus::Ready);

    let tmp = unique_temp_dir("idle");
    let mut paths = make_test_paths(&tmp);
    paths.port = port;

    let mut cfg = UserConfig::default();
    cfg.preferences.idle_unload_minutes = 1;
    cfg.save(&paths).unwrap();

    let light_dir = paths.builtin_hf_dir("light");
    copy_dir_files(&fixture_dir().join("light"), &light_dir);

    let mut state = RuntimeState::default();
    state.desired_target = Some("light".into());
    state.desired_model_path = Some(light_dir.clone());
    state.active_provider = Some(ProviderKind::VllmGpu);
    state.started_at_epoch = Some(now_epoch_secs().saturating_sub(300));
    state.last_activity_epoch = Some(now_epoch_secs().saturating_sub(300));
    state.last_request_counter = Some(10);
    state.save(&paths).unwrap();

    // Verify truthful status shows running, origin, fine_tuned=false, and idle timing.
    let mut status_out = Vec::new();
    dispatch(parse_args(["status"]).unwrap(), &paths, &mut status_out).expect("status while live");
    let status_text = String::from_utf8(status_out).unwrap();
    assert!(status_text.contains("state: running"));
    assert!(status_text.contains("model_origin: upstream"));
    assert!(status_text.contains("fine_tuned: false"));
    assert!(status_text.contains("idle_seconds:"));
    assert!(status_text.contains("idle_remaining_seconds:"));

    let mut out = Vec::new();
    dispatch(parse_args(["idle-check"]).unwrap(), &paths, &mut out).expect("idle-check");
    let idle_text = String::from_utf8(out).unwrap();
    assert!(idle_text.contains("idle_check: unloaded"));

    let updated = RuntimeState::load(&paths).unwrap();
    assert_eq!(updated.last_stop_reason.as_deref(), Some("idle_unload"));

    // Cleanly wake remaining accept if any.
    let _ = check_health(port);
    let _ = handle.join();
    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn cli_parser_covers_required_commands() {
    assert!(parse_args(["list"]).is_ok());
    assert!(parse_args(["status"]).is_ok());
    assert!(parse_args(["stop"]).is_ok());
    assert!(parse_args(["start", "light"]).is_ok());
    assert!(parse_args(["start", "light", "--cpu"]).is_ok());
    assert!(parse_args(["start", "full"]).is_ok());
    assert!(parse_args(["start", "custom"]).is_ok());
    assert!(parse_args(["start", "custom", "my-model", "--cpu"]).is_ok());
    assert!(parse_args(["import", "/tmp/some-model"]).is_ok());
    assert!(parse_args(["start", "invalid"]).is_err());

    let mut env_check = BTreeMap::new();
    env_check.insert("k", "v");
    assert_eq!(env_check.get("k"), Some(&"v"));
}
