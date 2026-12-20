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
use nautical_model::http_probe::{
    check_health, decode_chunked_body, parse_activity_metrics, HealthStatus,
};
use nautical_model::paths::{RuntimePaths, LOOPBACK_HOST, SERVED_MODEL_ALIAS};
use nautical_model::provider::{
    build_launch_spec, compute_gpu_memory_plan, parse_nvidia_smi_csv, select_provider,
    LaunchOverrides, ModelPayloads, NvidiaVram, ProfileKind, RuntimeCapabilities,
};
use nautical_model::validate::{
    inspect_gguf_file, inspect_hf_directory, inspect_model_path, validate_and_canonicalize_path,
};

static COUNTER: AtomicU64 = AtomicU64::new(0);

#[test]
fn built_in_gguf_uses_signed_profile_directory_metadata() {
    use nautical_model::checksum::verify_gguf_sidecar;
    use nautical_model::validate::load_origin_metadata;
    let dir = unique_temp_dir("bundled-gguf");
    let weight = dir.join("light.gguf");
    let data = b"GGUF sample";
    fs::write(&weight, data).unwrap();
    let profile = dir.join("light");
    fs::create_dir(&profile).unwrap();
    fs::write(
        profile.join("nautical-model.json"),
        r#"{"profile":"light","fine_tuned":true}"#,
    )
    .unwrap();
    assert_eq!(
        load_origin_metadata(&weight).unwrap().fine_tuned,
        Some(true)
    );
    let sha = profile.join("nautical-gguf.sha256");
    fs::write(&sha, format!("{}  light.gguf\n", sha256_bytes(data))).unwrap();
    assert_eq!(verify_gguf_sidecar(&weight).unwrap(), Some(1));
    fs::write(&weight, b"changed").unwrap();
    assert!(verify_gguf_sidecar(&weight).is_err());
    fs::write(dir.join("other.gguf"), data).unwrap();
    fs::write(&sha, format!("{}  other.gguf\n", sha256_bytes(data))).unwrap();
    assert!(verify_gguf_sidecar(&weight).is_err());
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn raw_trainer_origin_is_a_bounded_hint_without_implied_provenance() {
    use nautical_model::validate::load_origin_metadata;
    let dir = unique_temp_dir("trainer-metadata");
    let path = dir.join("nautical-model.json");
    assert!(load_origin_metadata(&dir).is_none());
    fs::write(
        &path,
        r#"{"profile":{"id":"Example/Small-1.5B","epochs":1},"provider":"vllm"}"#,
    )
    .unwrap();
    let meta = load_origin_metadata(&dir).unwrap();
    assert_eq!(meta.base_model.as_deref(), Some("Example/Small-1.5B"));
    assert_eq!(meta.profile, None);
    assert_eq!(meta.fine_tuned, None);
    assert_eq!(meta.origin_label(), "unknown");
    fs::write(&path, r#"{"base_model":"X\nhealth: ready","fine_tuned":false}"#).unwrap();
    let meta = load_origin_metadata(&dir).unwrap();
    assert_eq!(meta.base_model, None);
    assert_eq!(meta.fine_tuned, Some(false));
    fs::write(&path, format!("{{}}{}", " ".repeat(65_536))).unwrap();
    assert!(load_origin_metadata(&dir).is_none());
    fs::remove_dir_all(dir).unwrap();
}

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
fn catalog_checks_identity_instead_of_trusting_an_alias() {
    let tmp = unique_temp_dir("catalog-identity");
    let paths = make_test_paths(&tmp);
    let gguf = tmp.join("trial.gguf");
    write_valid_gguf(&gguf);
    fs::create_dir_all(paths.user_config_path.parent().unwrap()).unwrap();
    let digest = sha256_bytes(&fs::read(&gguf).unwrap());
    fs::write(
        paths.user_config_path.with_file_name("model-catalog.toml"),
        format!(
            r#"[[models]]
id = "fixture"
name = "Test profile"
repo = "fixture/repo"
file = "trial.gguf"
revision = "release"
sha256 = "{digest}"
"#
        ),
    )
    .unwrap();
    let mut cfg: UserConfig = serde_json::from_value(serde_json::json!({
        "custom_models": {
            "fixture": {
                "name":"fixture", "format":"gguf", "path":gguf,
                "checksums":{"trial.gguf":"0".repeat(64)}
            }
        }
    }))
    .unwrap();
    let listed = |cfg: &UserConfig| {
        cfg.save(&paths).unwrap();
        let mut plain = Vec::new();
        let mut json = Vec::new();
        dispatch(parse_args(["catalog"]).unwrap(), &paths, &mut plain).unwrap();
        dispatch(
            parse_args(["catalog", "--json"]).unwrap(),
            &paths,
            &mut json,
        )
        .unwrap();
        let response: serde_json::Value = serde_json::from_slice(&json).unwrap();
        let row = response["models"]
            .as_array()
            .unwrap()
            .iter()
            .find(|row| row["id"] == "fixture")
            .unwrap();
        assert_eq!(
            row["installed"],
            String::from_utf8(plain)
                .unwrap()
                .contains("fixture [installed]")
        );
        // A digest match on an imported GGUF allows selection, never replacement.
        assert_eq!(row["can_update"], false);
        row["installed_alias"].clone()
    };
    assert!(listed(&cfg).is_null());
    let mut renamed = cfg.custom_models["fixture"].clone();
    renamed.name = "renamed".into();
    renamed.checksums.insert("trial.gguf".into(), digest);
    cfg.custom_models.insert(renamed.name.clone(), renamed);
    assert_eq!(listed(&cfg), "renamed");
    fs::remove_file(&gguf).unwrap();
    assert!(listed(&cfg).is_null());
    fs::remove_dir_all(tmp).unwrap();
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
    assert_eq!(
        parse_nvidia_smi_csv("[Not Supported], [Not Supported]\n"),
        None
    );
    assert_eq!(parse_nvidia_smi_csv("0, 0\n"), None);
}

#[test]
fn gpu_memory_headroom_and_auto_gguf_fallback() {
    let rtx_5060_ti = NvidiaVram {
        total_mib: 16384,
        free_mib: 15100,
    };

    // Light on 16GB GPU: capped at ~4.25 GiB (4352 / 16384 = 0.265625 -> ~0.27)
    let light_plan = compute_gpu_memory_plan(ProfileKind::Light, Some(rtx_5060_ti), 0.85, false);
    assert!(!light_plan.insufficient_for_auto);
    assert!(light_plan.warning.is_none());
    assert!((light_plan.effective_utilization - 0.265625).abs() < 0.01);

    // Full on 16GB GPU: capped at ~8.0 GiB (8192 / 16384 = 0.5000)
    let full_plan = compute_gpu_memory_plan(ProfileKind::Full, Some(rtx_5060_ti), 0.85, false);
    assert!(!full_plan.insufficient_for_auto);
    assert!((full_plan.effective_utilization - 0.5000).abs() < 0.01);

    // User explicit lower cap (e.g. 0.30) is honored even if profile cap is higher.
    let capped_plan = compute_gpu_memory_plan(ProfileKind::Full, Some(rtx_5060_ti), 0.30, false);
    assert!((capped_plan.effective_utilization - 0.30).abs() < 0.01);
    assert!(capped_plan.insufficient_for_auto);

    // Existing apps count toward the 8/12 GiB targets even on a larger GPU.
    let busy = NvidiaVram {
        total_mib: 16384,
        free_mib: 12544,
    };
    let light = compute_gpu_memory_plan(ProfileKind::Light, Some(busy), 0.85, false);
    assert_eq!(light.target_budget_mib, Some(4096));
    assert!(!light.insufficient_for_auto);
    let over = NvidiaVram {
        total_mib: 16384,
        free_mib: 11000,
    };
    let full = compute_gpu_memory_plan(ProfileKind::Full, Some(over), 0.85, false);
    assert_eq!(full.target_budget_mib, Some(6648));
    assert!(full.insufficient_for_auto);
    let manual = compute_gpu_memory_plan(ProfileKind::Full, Some(over), 0.5, true);
    assert_eq!(manual.target_budget_mib, Some(8192));
    assert!(!manual.insufficient_for_auto);
    let unavailable = compute_gpu_memory_plan(ProfileKind::Full, None, 0.85, false);
    assert!(unavailable.insufficient_for_auto);
    assert_eq!(unavailable.target_budget_mib, None);
    assert!(
        compute_gpu_memory_plan(ProfileKind::Custom, None, 0.85, false)
            .warning
            .is_none()
    );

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

    let full_awq =
        inspect_hf_directory(&fixtures.join("full_awq")).expect("valid full_awq fixture");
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
    assert!(spec
        .args
        .windows(2)
        .any(|w| w == ["--max-model-len", "4096"]));
    assert!(spec
        .args
        .windows(2)
        .any(|w| w == ["--served-model-name", SERVED_MODEL_ALIAS]));
    assert!(spec.args.windows(2).any(|w| w == ["--host", LOOPBACK_HOST]));
    assert!(spec
        .args
        .windows(2)
        .any(|w| w == ["--quantization", "bitsandbytes"]));
    assert!(spec
        .args
        .windows(2)
        .any(|w| w == ["--load-format", "bitsandbytes"]));
    assert!(!spec.args.iter().any(|a| a == "--disable-log-requests"));
    assert!(!spec.args.iter().any(|a| a.contains("trust-remote-code")));
    assert_eq!(
        spec.env.get("HF_HUB_OFFLINE").map(String::as_str),
        Some("1")
    );
    assert_eq!(
        spec.env.get("VLLM_NO_USAGE_STATS").map(String::as_str),
        Some("1")
    );
    assert_eq!(
        spec.env.get("VLLM_DO_NOT_TRACK").map(String::as_str),
        Some("1")
    );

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
    let spec_awq =
        build_launch_spec(&sel_awq, &paths, &prefs, &LaunchOverrides::default()).unwrap();
    assert!(spec_awq
        .args
        .windows(2)
        .any(|w| w == ["--quantization", "awq"]));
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
    for slots in [1, 3] {
        let mut cpu_options = prefs.clone();
        cpu_options.max_num_seqs_cpu = slots;
        let cpu = build_launch_spec(
            &sel_no_nvidia,
            &paths,
            &cpu_options,
            &LaunchOverrides::default(),
        )
        .unwrap();
        let flag = |key: &str| cpu.args.windows(2).find(|pair| pair[0] == key).unwrap()[1].clone();
        assert_eq!(flag("--parallel"), slots.to_string());
        assert_eq!(flag("--ctx-size"), cpu.effective_context_length.to_string());
        assert_eq!(flag("--cache-ram"), "0");
        for option in ["--no-slots", "--no-ui", "--no-cache-idle-slots", "--metrics", "--kv-unified"] {
            assert!(cpu.args.iter().any(|item| item == option));
        }
    }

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
    assert!(!spec_vllm_cpu
        .args
        .iter()
        .any(|a| a == "--disable-log-requests"));
    assert!(spec_vllm_cpu
        .args
        .windows(2)
        .any(|w| w == ["--max-num-seqs", "1"]));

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

fn home_temp_dir(label: &str) -> PathBuf {
    let n = COUNTER.fetch_add(1, Ordering::Relaxed);
    let base = std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".cache");
    let dir = base.join(format!("nautical-model-test-{label}-{}-{n}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).expect("create home temp dir");
    dir
}

#[test]
fn cli_no_ai_mode_truthful_list_hot_import_and_checksums() {
    let tmp = home_temp_dir("cli-flow");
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
                    "HTTP/1.1 200 OK\r\nContent-Length: 66\r\nConnection: close\r\n\r\nllamacpp:requests_processing 0\nllamacpp:tokens_predicted_total 10\n"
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

    let state = RuntimeState {
        desired_target: Some("light".into()),
        desired_model_path: Some(light_dir.clone()),
        active_provider: Some(ProviderKind::VllmGpu),
        started_at_epoch: Some(now_epoch_secs().saturating_sub(300)),
        last_activity_epoch: Some(now_epoch_secs().saturating_sub(300)),
        last_request_counter: Some(10),
        ..Default::default()
    };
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

// Run the real CLI with no systemd access, no managed PID and an isolated
// loopback endpoint. Even a regression that tries to stop cannot affect a user.
fn first_idle_sample(body: &'static str, declared_len: usize) -> (String, RuntimeState) {
    let tmp = unique_temp_dir("first-sample");
    let paths = make_test_paths(&tmp);
    let mut cfg = UserConfig::default();
    cfg.preferences.idle_unload_minutes = 1;
    cfg.save(&paths).unwrap();
    let started = now_epoch_secs().saturating_sub(65);
    RuntimeState {
        desired_target: Some("light".into()),
        started_at_epoch: Some(started),
        last_activity_epoch: Some(started),
        ..Default::default()
    }
    .save(&paths)
    .unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let server = thread::spawn(move || {
        // A short port check precedes the HTTP request.
        drop(listener.accept().unwrap());
        let (mut stream, _) = listener.accept().unwrap();
        let mut bytes = [0; 1024];
        assert!(stream.read(&mut bytes).unwrap() > 0);
        write!(
            stream,
            "HTTP/1.1 200 OK\r\nContent-Length: {declared_len}\r\nConnection: close\r\n\r\n{body}"
        )
        .unwrap();
    });
    let result = std::process::Command::new(env!("CARGO_BIN_EXE_nautical-model"))
        .arg("idle-check")
        .env("NAUTICAL_NO_SYSTEMD", "1")
        .env("NAUTICAL_PORT", port.to_string())
        .env("NAUTICAL_SYSTEM_CONFIG", &paths.system_config_path)
        .env("NAUTICAL_CONFIG_PATH", &paths.user_config_path)
        .env("NAUTICAL_STATE_PATH", &paths.state_path)
        .env("NAUTICAL_API_KEY_PATH", tmp.join("absent-key"))
        .output()
        .unwrap();
    assert!(result.status.success(), "{result:?}");
    server.join().unwrap();
    let state = RuntimeState::load(&paths).unwrap();
    fs::remove_dir_all(tmp).unwrap();
    (String::from_utf8(result.stdout).unwrap(), state)
}

#[test]
fn first_idle_check_counts_completed_turns_without_delaying_an_unused_model() {
    let used = "llamacpp:requests_processing 0\nllamacpp:tokens_predicted_total 21\n";
    let (text, state) = first_idle_sample(used, used.len());
    assert_eq!(state.last_stop_reason, None, "{text}");
    assert_eq!(state.last_request_counter, Some(21));
    assert!(state.last_activity_epoch > state.started_at_epoch);

    let unused = "llamacpp:requests_processing 0\nllamacpp:tokens_predicted_total 0\n";
    let (text, state) = first_idle_sample(unused, unused.len());
    assert_eq!(
        state.last_stop_reason.as_deref(),
        Some("idle_unload"),
        "{text}"
    );
}

#[test]
fn first_idle_check_never_evicts_on_a_cut_off_metrics_response() {
    let prefix = "llamacpp:tokens_predicted_total 0\n";
    let (text, state) = first_idle_sample(prefix, prefix.len() + 80);
    assert_eq!(state.last_stop_reason, None, "{text}");
    assert_eq!(state.consecutive_metrics_failures, 1);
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
    assert!(parse_args(["forget", "my-model"]).is_ok());
    assert!(parse_args(["forget"]).is_err());
    assert!(parse_args(["forget", "a", "b"]).is_err());
    assert!(parse_args(["start", "invalid"]).is_err());

    let mut env_check = BTreeMap::new();
    env_check.insert("k", "v");
    assert_eq!(env_check.get("k"), Some(&"v"));
}

#[test]
fn forget_alias_protects_files_other_entries_system_profiles_and_running_models() {
    let tmp = home_temp_dir("forget");
    let paths = make_test_paths(&tmp);

    let alpha_dir = tmp.join("home-models/alpha");
    let beta_dir = tmp.join("home-models/beta");
    copy_dir_files(&fixture_dir().join("custom_valid"), &alpha_dir);
    copy_dir_files(&fixture_dir().join("custom_valid"), &beta_dir);

    // Import alpha (becomes default) and beta.
    let mut out = Vec::new();
    dispatch(
        parse_args([
            "import",
            alpha_dir.to_str().unwrap(),
            "--name",
            "alpha",
            "--set-default",
        ])
        .unwrap(),
        &paths,
        &mut out,
    )
    .expect("import alpha");
    let mut out = Vec::new();
    dispatch(
        parse_args(["import", beta_dir.to_str().unwrap(), "--name", "beta"]).unwrap(),
        &paths,
        &mut out,
    )
    .expect("import beta");

    // System profiles must be rejected.
    for reserved in ["light", "full", "custom", "none"] {
        let mut out = Vec::new();
        let err =
            dispatch(parse_args(["forget", reserved]).unwrap(), &paths, &mut out).unwrap_err();
        assert!(matches!(err, NauticalError::InvalidArgs(_)));
    }

    // Unknown alias rejected.
    let mut out = Vec::new();
    let err = dispatch(
        parse_args(["forget", "does-not-exist"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap_err();
    assert!(matches!(err, NauticalError::NotFound(_)));

    // Running alias must be rejected with actionable `nautical-model stop` guidance.
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback");
    let live_port = listener.local_addr().unwrap().port();
    let mut live_paths = paths.clone();
    live_paths.port = live_port;

    let state = RuntimeState {
        desired_target: Some("custom:alpha".into()),
        desired_custom_name: Some("alpha".into()),
        desired_model_path: Some(alpha_dir.clone()),
        ..Default::default()
    };
    state.save(&live_paths).unwrap();

    let mut out = Vec::new();
    let err = dispatch(
        parse_args(["forget", "alpha"]).unwrap(),
        &live_paths,
        &mut out,
    )
    .unwrap_err();
    assert!(matches!(err, NauticalError::Service(_)));
    assert!(err.to_string().contains("nautical-model stop"));
    drop(listener);

    // Once stopped, forget alpha succeeds, leaves disk files untouched, clears default, protects beta.
    let mut out = Vec::new();
    dispatch(parse_args(["forget", "alpha"]).unwrap(), &paths, &mut out).expect("forget alpha");
    let text = String::from_utf8(out).unwrap();
    assert!(text.contains("action: forgotten"));
    assert!(text.contains("name: alpha"));
    assert!(text.contains("default_custom: cleared"));

    assert!(alpha_dir.join("config.json").is_file());
    assert!(alpha_dir.join("model.safetensors").is_file());

    let cfg = UserConfig::load(&paths).unwrap();
    assert!(!cfg.custom_models.contains_key("alpha"));
    assert!(cfg.custom_models.contains_key("beta"));
    assert_eq!(cfg.active_custom, None);

    // Stale state pointer was also cleaned up.
    let cleaned_state = RuntimeState::load(&paths).unwrap();
    assert_eq!(cleaned_state.desired_target, None);
    assert_eq!(cleaned_state.desired_custom_name, None);

    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn idle_check_never_evicts_active_requests_or_failed_metrics_and_handles_chunked() {
    // Chunked HTTP/1.1 decoding
    let chunked = "1e\r\nvllm:num_requests_running 1.0\n\r\n0\r\n\r\n";
    let decoded = decode_chunked_body(chunked).expect("decode chunked");
    let parsed = parse_activity_metrics(&decoded);
    assert_eq!(parsed.active_requests, 1);
    assert_eq!(parsed.recognized_metrics, 1);

    // vLLM swapped + latency_count metrics recognized
    let vllm_swapped = "vllm:num_requests_swapped{model_name=\"nautical\"} 1.0\nvllm:e2e_request_latency_seconds_count 5\n";
    let pm = parse_activity_metrics(vllm_swapped);
    assert_eq!(pm.active_requests, 1);
    assert_eq!(pm.total_requests_or_tokens, 5);
    assert_eq!(pm.recognized_metrics, 2);

    // 1. Active in-flight request prevents eviction even past idle threshold.
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback");
    let port = listener.local_addr().unwrap().port();
    let handle = thread::spawn(move || {
        // First request: check_port_open, second: GET /metrics with active request,
        // third: check_port_open, fourth: GET /metrics returning 503 failure.
        for idx in 0..4 {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut buf = [0u8; 1024];
                let n = stream.read(&mut buf).unwrap_or(0);
                if n == 0 {
                    continue;
                }
                let resp = if idx <= 1 {
                    "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n38\r\nvllm:num_requests_running 1\nvllm:request_success_total 4\r\n0\r\n\r\n"
                } else {
                    "HTTP/1.1 503 Service Unavailable\r\nContent-Length: 4\r\nConnection: close\r\n\r\nbusy"
                };
                let _ = stream.write_all(resp.as_bytes());
            }
        }
    });

    let tmp = unique_temp_dir("idle-safe");
    let mut paths = make_test_paths(&tmp);
    paths.port = port;

    let mut cfg = UserConfig::default();
    cfg.preferences.idle_unload_minutes = 1;
    cfg.save(&paths).unwrap();

    let state = RuntimeState {
        desired_target: Some("light".into()),
        started_at_epoch: Some(now_epoch_secs().saturating_sub(600)),
        last_activity_epoch: Some(now_epoch_secs().saturating_sub(600)),
        last_request_counter: Some(4),
        ..Default::default()
    };
    state.save(&paths).unwrap();

    let mut out = Vec::new();
    dispatch(parse_args(["idle-check"]).unwrap(), &paths, &mut out).expect("idle-check active");
    let active_text = String::from_utf8(out).unwrap();
    assert!(active_text.contains("idle_check: active"));
    let st_after_active = RuntimeState::load(&paths).unwrap();
    assert_eq!(st_after_active.last_stop_reason, None);
    assert_eq!(st_after_active.consecutive_metrics_failures, 0);

    // 2. Failed /metrics (503) must NEVER evict and increments failure counter.
    let mut state2 = RuntimeState::load(&paths).unwrap();
    state2.last_activity_epoch = Some(now_epoch_secs().saturating_sub(600));
    state2.save(&paths).unwrap();

    let mut out = Vec::new();
    dispatch(parse_args(["idle-check"]).unwrap(), &paths, &mut out).expect("idle-check 503");
    let fail_text = String::from_utf8(out).unwrap();
    assert!(fail_text.contains("idle_check: metrics_unavailable"));
    let st_after_fail = RuntimeState::load(&paths).unwrap();
    assert_eq!(st_after_fail.last_stop_reason, None);
    assert_eq!(st_after_fail.consecutive_metrics_failures, 1);

    let _ = handle.join();
    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn bnb_without_quant_method_home_import_and_service_env_preserved() {
    let tmp = unique_temp_dir("bnb-implicit");
    let paths = make_test_paths(&tmp);
    let bnb_dir = tmp.join("home/user/models/qwen-bnb");
    fs::create_dir_all(&bnb_dir).unwrap();
    fs::write(
        bnb_dir.join("config.json"),
        r#"{
            "architectures": ["Qwen2ForCausalLM"],
            "model_type": "qwen2",
            "max_position_embeddings": 32768,
            "quantization_config": {
                "load_in_4bit": true,
                "bnb_4bit_quant_type": "nf4"
            }
        }"#,
    )
    .unwrap();
    fs::write(bnb_dir.join("tokenizer_config.json"), "{}").unwrap();
    fs::write(bnb_dir.join("model.safetensors"), "{}").unwrap();

    let info = inspect_hf_directory(&bnb_dir).expect("inspect implicit bnb");
    assert!(info.gpu_only);
    assert_eq!(info.quantization.as_deref(), Some("bitsandbytes-nf4"));

    let caps = RuntimeCapabilities {
        has_nvidia_gpu: true,
        nvidia_vram: Some(NvidiaVram {
            total_mib: 16384,
            free_mib: 15100,
        }),
        has_gpu_vllm: true,
        has_cpu_vllm: false,
        has_llama_server: false,
    };
    let prefs = Preferences::default();
    let sel = select_provider(
        &ModelPayloads {
            hf: Some(info),
            gguf: None,
        },
        &caps,
        ProfileKind::Custom,
        false,
        ProviderPreference::Auto,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .expect("select vllm-gpu");
    let spec = build_launch_spec(&sel, &paths, &prefs, &LaunchOverrides::default()).unwrap();
    assert!(spec
        .args
        .windows(2)
        .any(|w| w == ["--quantization", "bitsandbytes"]));
    assert!(spec
        .args
        .windows(2)
        .any(|w| w == ["--load-format", "bitsandbytes"]));
    assert!(spec.args.windows(2).any(|w| w == ["--host", LOOPBACK_HOST]));
    assert_eq!(
        spec.env.get("PYTHONNOUSERSITE").map(String::as_str),
        Some("1")
    );
    assert_eq!(
        spec.env.get("PYTHONDONTWRITEBYTECODE").map(String::as_str),
        Some("1")
    );

    // Verify systemd service preserves user's PATH and PYTHON* settings + Restart=no.
    let service_path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("overlay/usr/lib/systemd/user/nautical-model.service");
    let unit = fs::read_to_string(&service_path).expect("read systemd service");
    assert!(unit.contains("Environment=PATH=/opt/nautical/runtime/gpu/bin:/usr/bin"));
    assert!(unit.contains("Environment=PYTHONNOUSERSITE=1"));
    assert!(unit.contains("Environment=PYTHONDONTWRITEBYTECODE=1"));
    assert!(unit.contains("Restart=no"));

    let _ = fs::remove_dir_all(&tmp);
}

#[cfg(unix)]
#[test]
fn relative_symlinks_inside_hf_model_directory_work_and_broken_symlinks_fail_clearly() {
    use std::os::unix::fs::symlink;

    let tmp = unique_temp_dir("rel-symlink");
    let blobs = tmp.join("blobs");
    let model = tmp.join("snapshots/rev1");
    fs::create_dir_all(&blobs).unwrap();
    fs::create_dir_all(&model).unwrap();

    fs::copy(
        fixture_dir().join("light/config.json"),
        blobs.join("cfg.json"),
    )
    .unwrap();
    fs::copy(
        fixture_dir().join("light/tokenizer_config.json"),
        blobs.join("tok.json"),
    )
    .unwrap();
    fs::copy(
        fixture_dir().join("light/model.safetensors"),
        blobs.join("weights.safetensors"),
    )
    .unwrap();

    symlink("../../blobs/cfg.json", model.join("config.json")).unwrap();
    symlink("../../blobs/tok.json", model.join("tokenizer_config.json")).unwrap();
    symlink(
        "../../blobs/weights.safetensors",
        model.join("model.safetensors"),
    )
    .unwrap();

    let info = inspect_hf_directory(&model).expect("relative symlink HF model valid");
    assert_eq!(info.weight_file_count, 1);

    // Broken relative symlink produces clear ModelValidation error.
    symlink(
        "../../blobs/missing.safetensors",
        model.join("extra.safetensors"),
    )
    .unwrap();
    let err = inspect_hf_directory(&model).unwrap_err();
    assert!(matches!(err, NauticalError::ModelValidation { .. }));
    assert!(err.to_string().contains("broken symlink"));

    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn llama_gpu_layers_follow_backend_and_cpu_flag() {
    let tmp = unique_temp_dir("llama-gpu");
    let paths = make_test_paths(&tmp);
    let gguf_path = tmp.join("test.gguf");
    write_valid_gguf(&gguf_path);
    let gguf = inspect_gguf_file(&gguf_path).unwrap();
    let payloads = ModelPayloads {
        hf: None,
        gguf: Some(gguf),
    };
    let caps = RuntimeCapabilities {
        has_nvidia_gpu: false,
        nvidia_vram: None,
        has_gpu_vllm: false,
        has_cpu_vllm: false,
        has_llama_server: true,
    };
    let prefs = Preferences::default();

    unsafe { std::env::set_var("NAUTICAL_LLAMA_GPU", "1") };
    let gpu_sel = select_provider(
        &payloads,
        &caps,
        ProfileKind::Custom,
        false,
        ProviderPreference::LlamaServer,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .unwrap();
    let gpu_spec = build_launch_spec(&gpu_sel, &paths, &prefs, &LaunchOverrides::default()).unwrap();
    let gpu_layers = gpu_spec
        .args
        .windows(2)
        .find(|w| w[0] == "--n-gpu-layers")
        .unwrap()[1]
        .clone();
    assert_eq!(gpu_layers, "99");

    let cpu_sel = select_provider(
        &payloads,
        &caps,
        ProfileKind::Custom,
        true,
        ProviderPreference::LlamaServer,
        true,
        prefs.gpu_memory_utilization,
        false,
    )
    .unwrap();
    unsafe { std::env::remove_var("NAUTICAL_LLAMA_GPU") };
    let cpu_spec = build_launch_spec(&cpu_sel, &paths, &prefs, &LaunchOverrides::default()).unwrap();
    let cpu_layers = cpu_spec
        .args
        .windows(2)
        .find(|w| w[0] == "--n-gpu-layers")
        .unwrap()[1]
        .clone();
    assert_eq!(cpu_layers, "0");

    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn verification_cache_detects_replacements_and_changed_digests() {
    use nautical_model::checksum::verification_stamp;
    let dir = home_temp_dir("cache");
    let path = dir.join("cache.gguf");
    write_valid_gguf(&path);
    let (mut map, _) = compute_model_checksums(&path).unwrap();
    let stamp = verification_stamp(&path, Some(&map)).unwrap();
    let original_time = fs::metadata(&path).unwrap().modified().unwrap();
    let other = dir.join("replacement.gguf");
    write_valid_gguf(&other);
    fs::File::options().write(true).open(&other).unwrap().set_modified(original_time).unwrap();
    fs::rename(&other, &path).unwrap();
    let new = verification_stamp(&path, Some(&map)).unwrap();
    assert_ne!(stamp, new);
    map.insert("cache.gguf".into(), "0".repeat(64));
    assert_ne!(Some(new), verification_stamp(&path, Some(&map)));
    assert!(verification_stamp(&path, None).is_none());
    fs::remove_dir_all(dir).unwrap();
}

static ENV_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[test]
fn remove_delete_file_only_unlinks_managed_user_models() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let tmp = home_temp_dir("remove-guard");
    let paths = make_test_paths(&tmp);
    let managed = tmp.join("managed-models");
    let external = tmp.join("external");
    fs::create_dir_all(&managed).unwrap();
    fs::create_dir_all(&external).unwrap();

    let managed_gguf = managed.join("pulled.gguf");
    let ext_gguf = external.join("user-own.gguf");
    write_valid_gguf(&managed_gguf);
    write_valid_gguf(&ext_gguf);

    unsafe { std::env::set_var("NAUTICAL_USER_MODEL_DIR", &managed) };

    let mut out = Vec::new();
    dispatch(
        parse_args(["import", managed_gguf.to_str().unwrap(), "--name", "pulled", "--no-checksum"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap();
    dispatch(
        parse_args(["import", ext_gguf.to_str().unwrap(), "--name", "ext", "--no-checksum"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap();

    // A reimport of a managed download shares its payload with the original.
    let shared = managed_gguf.to_str().unwrap();
    dispatch(
        parse_args(["import", shared, "--name", "extra"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap();
    let mut removed = Vec::new();
    dispatch(
        parse_args(["remove", "extra", "--delete-file"]).unwrap(),
        &paths,
        &mut removed,
    )
    .unwrap();
    assert!(managed_gguf.is_file());
    assert!(String::from_utf8(removed)
        .unwrap()
        .contains("files_untouched:"));
    let cfg = UserConfig::load(&paths).unwrap();
    assert!(cfg.custom_models.contains_key("pulled"));
    assert!(!cfg.custom_models.contains_key("extra"));

    dispatch(
        parse_args(["remove", "pulled", "--delete-file"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap();
    assert!(!managed_gguf.exists(), "managed pulled GGUF should be deleted");

    dispatch(
        parse_args(["remove", "ext", "--delete-file"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap();
    assert!(ext_gguf.exists(), "external GGUF outside user_model_dir must never be deleted");

    unsafe { std::env::remove_var("NAUTICAL_USER_MODEL_DIR") };
    let _ = fs::remove_dir_all(&tmp);
}

#[test]
fn bug10_tmp_paths_isolated_from_private_tmp() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    use nautical_model::validate::is_private_tmp_path;
    assert!(is_private_tmp_path(Path::new("/tmp/foo.gguf")));
    assert!(is_private_tmp_path(Path::new("/var/tmp/foo.gguf")));
    assert!(!is_private_tmp_path(Path::new("/home/user/models/foo.gguf")));

    let tmp_src = unique_temp_dir("bug10-src");
    let home_dst = home_temp_dir("bug10-dst");
    let paths = make_test_paths(&home_dst);
    create_fake_executable(&paths.llama_server_bin);
    let managed = home_dst.join("managed");
    fs::create_dir_all(&managed).unwrap();

    // HF directory under /tmp must be refused.
    let hf_in_tmp = tmp_src.join("hf-tmp");
    copy_dir_files(&fixture_dir().join("custom_valid"), &hf_in_tmp);
    let mut out = Vec::new();
    let err = dispatch(
        parse_args(["import", hf_in_tmp.to_str().unwrap(), "--name", "tmp-hf"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap_err();
    assert!(err.to_string().contains("PrivateTmp=yes"));

    // GGUF under /tmp must be copied into managed storage rather than pointing at /tmp.
    let gguf_in_tmp = tmp_src.join("model-in-tmp.gguf");
    write_valid_gguf(&gguf_in_tmp);
    unsafe { std::env::set_var("NAUTICAL_USER_MODEL_DIR", &managed) };
    let mut out = Vec::new();
    dispatch(
        parse_args([
            "import",
            gguf_in_tmp.to_str().unwrap(),
            "--name",
            "copied-gguf",
            "--no-checksum",
        ])
        .unwrap(),
        &paths,
        &mut out,
    )
    .expect("GGUF import from /tmp should copy into managed dir");
    let msg = String::from_utf8(out).unwrap();
    assert!(msg.contains("copied out of PrivateTmp-isolated"));
    let cfg = UserConfig::load(&paths).unwrap();
    let stored = &cfg.custom_models["copied-gguf"].path;
    assert!(!is_private_tmp_path(stored));
    assert!(stored.is_file());

    // A repeated temporary import must not truncate a file already in use.
    let before = fs::read(stored).unwrap();
    let err = dispatch(parse_args(["import", gguf_in_tmp.to_str().unwrap(), "--name", "copied-gguf"]).unwrap(),
                       &paths, &mut Vec::new()).unwrap_err();
    assert!(err.to_string().contains("different --name"));
    assert_eq!(fs::read(stored).unwrap(), before);
    unsafe { std::env::remove_var("NAUTICAL_USER_MODEL_DIR") };

    // start --dry-run must also refuse a direct /tmp path registered manually.
    let mut cfg = UserConfig::load(&paths).unwrap();
    cfg.custom_models.insert(
        "stale-tmp".into(),
        nautical_model::config::CustomModelEntry {
            name: "stale-tmp".into(),
            path: fs::canonicalize(&gguf_in_tmp).unwrap(),
            format: ModelFormat::Gguf,
            architecture: Some("gguf-v3".into()),
            quantization: Some("gguf".into()),
            gpu_only: false,
            max_position_embeddings: None,
            imported_at_epoch: 0,
            total_bytes: 32,
            checksums: BTreeMap::new(),
            source_repo: None,
            source_file: None,
            source_revision: None,
            verification_stamp: None,
        },
    );
    cfg.save(&paths).unwrap();
    let mut out = Vec::new();
    let err = dispatch(
        parse_args(["start", "custom", "stale-tmp", "--cpu", "--dry-run"]).unwrap(),
        &paths,
        &mut out,
    )
    .unwrap_err();
    assert!(err.to_string().contains("PrivateTmp=yes"));

    let _ = fs::remove_dir_all(&tmp_src);
    let _ = fs::remove_dir_all(&home_dst);
}

#[test]
fn bug11_llama_server_api_key_and_cors_restriction() {
    use nautical_model::paths::{ensure_local_api_key, read_local_api_key};

    let tmp = home_temp_dir("bug11");
    let paths = make_test_paths(&tmp);
    create_fake_executable(&paths.llama_server_bin);
    let gguf = tmp.join("local.gguf");
    write_valid_gguf(&gguf);

    let key_path = tmp.join("state/model-api-key");
    let key = ensure_local_api_key(&key_path).expect("generate local api key");
    assert_eq!(key.len(), 64);
    assert_eq!(read_local_api_key(&key_path).as_deref(), Some(key.as_str()));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(fs::metadata(&key_path).unwrap().permissions().mode() & 0o777, 0o600);
        fs::set_permissions(&key_path, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(read_local_api_key(&key_path).is_none());
        assert!(ensure_local_api_key(&key_path).is_err());
        fs::set_permissions(&key_path, fs::Permissions::from_mode(0o600)).unwrap();
        assert_eq!(ensure_local_api_key(&key_path).unwrap(), key);
    }

    let payloads = ModelPayloads {
        hf: None,
        gguf: Some(inspect_model_path(&gguf).unwrap()),
    };
    let caps = RuntimeCapabilities {
        has_nvidia_gpu: false,
        nvidia_vram: None,
        has_gpu_vllm: false,
        has_cpu_vllm: false,
        has_llama_server: true,
    };
    let selected = select_provider(
        &payloads,
        &caps,
        ProfileKind::Custom,
        true,
        ProviderPreference::Auto,
        true,
        0.85,
        false,
    )
    .unwrap();
    let spec = build_launch_spec(
        &selected,
        &paths,
        &Preferences::default(),
        &LaunchOverrides {
            api_key_file: Some(key_path.clone()),
            ..Default::default()
        },
    )
    .unwrap();
    assert!(spec.args.windows(2).any(|w| w[0] == "--api-key-file" && w[1] == key_path.to_string_lossy()));
    assert!(spec.args.windows(2).any(|w| w[0] == "--cors-origins" && w[1] == format!("http://127.0.0.1:{}", paths.port)));
    assert!(spec.args.iter().any(|a| a == "--no-cors-credentials"));
    assert!(spec.args.iter().any(|a| a == "--no-ui"));
    assert!(!spec.args.iter().any(|a| a == "--no-webui"));
    assert!(spec.args.iter().any(|a| a == "--no-cache-idle-slots"));

    let _ = fs::remove_dir_all(&tmp);
}
