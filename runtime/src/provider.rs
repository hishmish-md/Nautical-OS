use std::collections::BTreeMap;
use std::env;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use crate::config::{ModelFormat, Preferences, ProviderKind, ProviderPreference};
use crate::error::{NauticalError, Result};
use crate::paths::{RuntimePaths, LOOPBACK_HOST, SERVED_MODEL_ALIAS};
use crate::validate::ModelInspection;

/// Minimum VRAM reserved for the desktop compositor / OS (1 GiB).
pub const DESKTOP_RESERVE_MIB: u64 = 1024;
/// Default VRAM cap for Light profile (~4.25 GiB).
pub const LIGHT_DEFAULT_CAP_MIB: u64 = 4352;
/// Default VRAM cap for Full profile (~8.0 GiB).
pub const FULL_DEFAULT_CAP_MIB: u64 = 8192;
/// Allow for transient allocations and sampling differences outside the KV cache.
const TRANSIENT_MIB: u64 = 256;
/// Minimum spendable VRAM (after 1 GiB reserve) for auto-selecting GPU for Light (3.75 GiB).
pub const LIGHT_MIN_SPENDABLE_MIB: u64 = 3840;
/// Minimum spendable VRAM (after 1 GiB reserve) for auto-selecting GPU for Full (7.0 GiB).
pub const FULL_MIN_SPENDABLE_MIB: u64 = 7168;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProfileKind {
    Light,
    Full,
    Custom,
}

impl ProfileKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Light => "light",
            Self::Full => "full",
            Self::Custom => "custom",
        }
    }

    pub fn min_spendable_mib(&self) -> Option<u64> {
        match self {
            Self::Light => Some(LIGHT_MIN_SPENDABLE_MIB),
            Self::Full => Some(FULL_MIN_SPENDABLE_MIB),
            Self::Custom => None,
        }
    }

    pub fn default_cap_mib(&self) -> Option<u64> {
        match self {
            Self::Light => Some(LIGHT_DEFAULT_CAP_MIB),
            Self::Full => Some(FULL_DEFAULT_CAP_MIB),
            Self::Custom => None,
        }
    }

    /// Total device budget, including existing desktop work on larger cards.
    pub fn session_target_mib(&self) -> Option<u64> {
        match self {
            Self::Light => Some(8 * 1024),
            Self::Full => Some(12 * 1024),
            Self::Custom => None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NvidiaVram {
    pub total_mib: u64,
    pub free_mib: u64,
}

impl NvidiaVram {
    pub fn spendable_mib(&self) -> u64 {
        self.free_mib.saturating_sub(DESKTOP_RESERVE_MIB)
    }
}

#[derive(Debug, Clone)]
pub struct RuntimeCapabilities {
    pub has_nvidia_gpu: bool,
    pub nvidia_vram: Option<NvidiaVram>,
    pub has_gpu_vllm: bool,
    pub has_cpu_vllm: bool,
    pub has_llama_server: bool,
}

impl RuntimeCapabilities {
    pub fn detect(paths: &RuntimePaths) -> Self {
        let nvidia_vram = query_nvidia_vram();
        let has_nvidia_gpu = detect_nvidia_gpu(nvidia_vram);
        Self {
            has_nvidia_gpu,
            nvidia_vram,
            has_gpu_vllm: is_executable(&paths.gpu_vllm_bin),
            has_cpu_vllm: is_executable(&paths.cpu_vllm_bin),
            has_llama_server: is_executable(&paths.llama_server_bin),
        }
    }
}

/// CUDA-only GPU detection: supports native NVIDIA (`/dev/nvidia0`, `/dev/nvidiactl`)
/// and WSL2 NVIDIA (`/dev/dxg` verified with `nvidia-smi`). Never loads AMD (`/dev/kfd`) into CUDA.
fn detect_nvidia_gpu(nvidia_vram: Option<NvidiaVram>) -> bool {
    if let Ok(val) = env::var("NAUTICAL_ASSUME_GPU") {
        match val.trim().to_ascii_lowercase().as_str() {
            "1" | "true" | "yes" => return true,
            "0" | "false" | "no" => return false,
            _ => {}
        }
    }
    if Path::new("/dev/nvidia0").exists() || Path::new("/dev/nvidiactl").exists() {
        return true;
    }
    // WSL2 exposes GPU paravirtualization via /dev/dxg; verify an NVIDIA GPU is actually present.
    if Path::new("/dev/dxg").exists() {
        return nvidia_vram.is_some();
    }
    false
}

/// Detects whether `llama-server` can offload layers to a GPU via ggml-vulkan or ggml-cuda.
/// Respects `NAUTICAL_LLAMA_GPU` (`1`/`true`/`yes` vs `0`/`false`/`no`) for deterministic testing.
pub fn detect_llama_gpu_backend(caps: &RuntimeCapabilities) -> bool {
    if let Ok(val) = env::var("NAUTICAL_LLAMA_GPU") {
        match val.trim().to_ascii_lowercase().as_str() {
            "1" | "true" | "yes" => return true,
            "0" | "false" | "no" => return false,
            _ => {}
        }
    }
    let has_backend_lib = [
        "/usr/lib/libggml-vulkan.so",
        "/usr/lib/ggml/libggml-vulkan.so",
        "/usr/lib/libggml-cuda.so",
        "/usr/lib/ggml/libggml-cuda.so",
    ]
    .iter()
    .any(|p| Path::new(p).exists());
    let has_gpu_dev = caps.has_nvidia_gpu
        || Path::new("/dev/dri/renderD128").exists()
        || Path::new("/dev/dxg").exists();
    has_backend_lib && has_gpu_dev
}

/// Queries NVIDIA total and free VRAM in MiB via:
/// `nvidia-smi --query-gpu=memory.total,memory.free --format=csv,noheader,nounits`
/// Supports `NAUTICAL_NVIDIA_MEMORY_MIB` override for deterministic testing.
pub fn query_nvidia_vram() -> Option<NvidiaVram> {
    if let Ok(override_csv) = env::var("NAUTICAL_NVIDIA_MEMORY_MIB") {
        if override_csv.trim().eq_ignore_ascii_case("none") {
            return None;
        }
        return parse_nvidia_smi_csv(&override_csv);
    }

    let output = Command::new("nvidia-smi")
        .args([
            "--query-gpu=memory.total,memory.free",
            "--format=csv,noheader,nounits",
        ])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;

    if !output.status.success() {
        return None;
    }
    let stdout = String::from_utf8_lossy(&output.stdout);
    parse_nvidia_smi_csv(&stdout)
}

/// Robust CSV parser for `nvidia-smi --query-gpu=memory.total,memory.free --format=csv,noheader,nounits`.
pub fn parse_nvidia_smi_csv(csv: &str) -> Option<NvidiaVram> {
    for raw_line in csv.lines() {
        let line = raw_line.trim();
        if line.is_empty() {
            continue;
        }
        let mut cols = line.split(',');
        let total_raw = cols.next()?.trim();
        let free_raw = cols.next()?.trim();

        let Ok(total_f) = total_raw.parse::<f64>() else {
            continue;
        };
        let Ok(free_f) = free_raw.parse::<f64>() else {
            continue;
        };
        if !total_f.is_finite() || !free_f.is_finite() || total_f <= 0.0 || free_f < 0.0 {
            continue;
        }

        let total_mib = total_f.round() as u64;
        let free_mib = (free_f.round() as u64).min(total_mib);
        if total_mib == 0 {
            continue;
        }
        return Some(NvidiaVram {
            total_mib,
            free_mib,
        });
    }
    None
}

pub fn is_executable(path: &Path) -> bool {
    let Ok(meta) = std::fs::metadata(path) else {
        return false;
    };
    if !meta.is_file() {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        (meta.permissions().mode() & 0o111) != 0
    }
    #[cfg(not(unix))]
    {
        true
    }
}

#[derive(Debug, Clone)]
pub struct GpuMemoryPlan {
    pub effective_utilization: f32,
    pub spendable_mib: Option<u64>,
    pub target_budget_mib: Option<u64>,
    pub insufficient_for_auto: bool,
    pub warning: Option<String>,
}

/// Computes automatic GPU memory utilization honoring:
/// - >= 1 GiB (1024 MiB) free reserved for desktop
/// - Default cap ~4.25 GiB for Light, ~8.0 GiB for Full
/// - User's explicit utilization cap (`user_limit_util`)
/// - Actionable warning when spendable VRAM is low
pub fn compute_gpu_memory_plan(
    profile: ProfileKind,
    vram: Option<NvidiaVram>,
    user_limit_util: f32,
    explicit_gpu_memory: bool,
) -> GpuMemoryPlan {
    let clamped_user_util = user_limit_util.clamp(0.10, 0.98);

    let Some(vram) = vram else {
        let unknown = !explicit_gpu_memory && profile.session_target_mib().is_some();
        return GpuMemoryPlan {
            effective_utilization: clamped_user_util,
            spendable_mib: None,
            target_budget_mib: None,
            insufficient_for_auto: unknown,
            warning: unknown.then(|| "NVIDIA memory counters are unavailable. Cannot estimate the whole desktop budget.".into()),
        };
    };

    let spendable_mib = vram.spendable_mib();
    let user_cap_mib = ((vram.total_mib as f64) * (clamped_user_util as f64)).floor() as u64;
    let min_needed = profile.min_spendable_mib();
    let already_used_mib = vram.total_mib.saturating_sub(vram.free_mib);

    let mut warning: Option<String> = None;

    let budget_mib = if explicit_gpu_memory {
        if user_cap_mib > spendable_mib {
            let clamped_ratio =
                ((spendable_mib as f64) / (vram.total_mib as f64)).clamp(0.10, 0.98);
            warning = Some(format!(
                "requested --gpu-memory {clamped_user_util:.2} ({user_cap_mib} MiB) leaves less than 1 GiB desktop headroom \
                 (free={} MiB, spendable={spendable_mib} MiB); clamping utilization to {clamped_ratio:.2}",
                vram.free_mib
            ));
            spendable_mib
        } else {
            if let Some(min_req) = min_needed {
                if spendable_mib < min_req {
                    warning = Some(format!(
                        "low GPU VRAM for '{}' profile: spendable={} MiB after 1 GiB desktop reserve (recommended >= {min_req} MiB); \
                         close GPU workloads or run with '--cpu'",
                        profile.as_str(),
                        spendable_mib
                    ));
                }
            }
            user_cap_mib
        }
    } else {
        let profile_cap_mib = profile.default_cap_mib().unwrap_or(user_cap_mib);
        let remaining_session = profile
            .session_target_mib()
            .map(|limit| {
                limit
                    .saturating_sub(already_used_mib)
                    .saturating_sub(TRANSIENT_MIB)
            })
            .unwrap_or(spendable_mib);
        let target = spendable_mib
            .min(profile_cap_mib)
            .min(user_cap_mib)
            .min(remaining_session);
        if let Some(min_req) = min_needed {
            if target < min_req {
                warning = Some(format!(
                    "GPU budget for '{}' is {target} MiB after limits ({already_used_mib} MiB currently used, {min_req} MiB recommended). Close GPU workloads or use the CPU model.",
                    profile.as_str()
                ));
            }
        }
        target
    };

    let insufficient_for_auto = min_needed.is_some_and(|minimum| budget_mib < minimum);
    let effective_utilization =
        ((budget_mib as f64) / (vram.total_mib as f64)).clamp(0.10, 0.98) as f32;

    GpuMemoryPlan {
        effective_utilization,
        spendable_mib: Some(spendable_mib),
        target_budget_mib: Some(budget_mib),
        insufficient_for_auto,
        warning,
    }
}

#[derive(Debug, Clone, Default)]
pub struct ModelPayloads {
    pub hf: Option<ModelInspection>,
    pub gguf: Option<ModelInspection>,
}

#[derive(Debug, Clone)]
pub struct SelectedLaunch {
    pub provider: ProviderKind,
    pub inspection: ModelInspection,
    pub gpu_plan: Option<GpuMemoryPlan>,
    pub llama_gpu_layers: u32,
    pub warnings: Vec<String>,
}

#[allow(clippy::too_many_arguments)]
pub fn select_provider(
    payloads: &ModelPayloads,
    caps: &RuntimeCapabilities,
    profile: ProfileKind,
    cpu_only: bool,
    preference: ProviderPreference,
    allow_gguf_fallback: bool,
    user_gpu_limit: f32,
    explicit_gpu_memory: bool,
) -> Result<SelectedLaunch> {
    if payloads.hf.is_none() && payloads.gguf.is_none() {
        return Err(NauticalError::NotFound(
            "no valid model payload found for this target".into(),
        ));
    }

    if cpu_only && preference == ProviderPreference::VllmGpu {
        return Err(NauticalError::InvalidArgs(
            "cannot combine --cpu with --provider vllm-gpu".into(),
        ));
    }

    match preference {
        ProviderPreference::VllmGpu => {
            let hf = payloads.hf.as_ref().ok_or_else(|| {
                NauticalError::CapabilityUnsupported(
                    "provider vllm-gpu requires a HuggingFace model directory".into(),
                )
            })?;
            if !caps.has_nvidia_gpu {
                return Err(NauticalError::CapabilityUnsupported(
                    "provider vllm-gpu requires an NVIDIA CUDA GPU (/dev/nvidia0 or WSL /dev/dxg with NVIDIA); none detected"
                        .into(),
                ));
            }
            if !caps.has_gpu_vllm {
                return Err(NauticalError::CapabilityUnsupported(
                    "provider vllm-gpu executable not found (/opt/nautical/runtime/gpu/bin/vllm)"
                        .into(),
                ));
            }
            let plan = compute_gpu_memory_plan(
                profile,
                caps.nvidia_vram,
                user_gpu_limit,
                explicit_gpu_memory,
            );
            let mut warnings = Vec::new();
            if let Some(w) = &plan.warning {
                warnings.push(w.clone());
            }
            return Ok(SelectedLaunch {
                provider: ProviderKind::VllmGpu,
                inspection: hf.clone(),
                gpu_plan: Some(plan),
                llama_gpu_layers: 0,
                warnings,
            });
        }
        ProviderPreference::LlamaServer => {
            let gguf = payloads.gguf.as_ref().ok_or_else(|| {
                NauticalError::CapabilityUnsupported(
                    "provider llama-server requires a .gguf model payload".into(),
                )
            })?;
            if !caps.has_llama_server {
                return Err(NauticalError::CapabilityUnsupported(
                    "provider llama-server executable not found (/usr/bin/llama-server)".into(),
                ));
            }
            let llama_gpu_layers = if !cpu_only && detect_llama_gpu_backend(caps) {
                99
            } else {
                0
            };
            return Ok(SelectedLaunch {
                provider: ProviderKind::LlamaServer,
                inspection: gguf.clone(),
                gpu_plan: None,
                llama_gpu_layers,
                warnings: Vec::new(),
            });
        }
        ProviderPreference::VllmCpu => {
            let hf = payloads.hf.as_ref().ok_or_else(|| {
                NauticalError::CapabilityUnsupported(
                    "provider vllm-cpu requires a HuggingFace model directory".into(),
                )
            })?;
            if hf.gpu_only {
                return Err(NauticalError::CapabilityUnsupported(format!(
                    "model uses GPU-only quantization ({}) and cannot run on vllm-cpu; provide a sibling .gguf for llama-server or use NVIDIA GPU",
                    hf.quantization.as_deref().unwrap_or("unknown")
                )));
            }
            if !caps.has_cpu_vllm {
                return Err(NauticalError::CapabilityUnsupported(
                    "provider vllm-cpu executable not found (/opt/nautical/runtime/cpu/bin/vllm)"
                        .into(),
                ));
            }
            return Ok(SelectedLaunch {
                provider: ProviderKind::VllmCpu,
                inspection: hf.clone(),
                gpu_plan: None,
                llama_gpu_layers: 0,
                warnings: Vec::new(),
            });
        }
        ProviderPreference::Auto => {}
    }

    // Auto selection path.
    if !cpu_only {
        if let Some(hf) = payloads.hf.as_ref() {
            if caps.has_nvidia_gpu && caps.has_gpu_vllm {
                let plan = compute_gpu_memory_plan(
                    profile,
                    caps.nvidia_vram,
                    user_gpu_limit,
                    explicit_gpu_memory,
                );
                // If spendable GPU VRAM is below threshold and CPU GGUF is available, auto-pick CPU GGUF.
                if plan.insufficient_for_auto && allow_gguf_fallback && caps.has_llama_server {
                    if let Some(gguf) = payloads.gguf.as_ref() {
                        let spendable = plan.target_budget_mib;
                        let min_req = profile.min_spendable_mib().unwrap_or(0);
                        let reason = spendable.map_or_else(
                            || "NVIDIA memory counters are unavailable.".to_owned(),
                            |limit| format!("NVIDIA budget is too small ({limit} MiB < {min_req} MiB recommended for '{}').", profile.as_str()),
                        );
                        return Ok(SelectedLaunch {
                            provider: ProviderKind::LlamaServer,
                            inspection: gguf.clone(),
                            gpu_plan: Some(plan),
                            llama_gpu_layers: 0,
                            warnings: vec![format!(
                                "{reason} Automatically selected CPU GGUF via llama-server."
                            )],
                        });
                    }
                }
                let mut warnings = Vec::new();
                if let Some(w) = &plan.warning {
                    warnings.push(w.clone());
                }
                return Ok(SelectedLaunch {
                    provider: ProviderKind::VllmGpu,
                    inspection: hf.clone(),
                    gpu_plan: Some(plan),
                    llama_gpu_layers: 0,
                    warnings,
                });
            }
        }
    }

    // GPU/CPU GGUF path (no NVIDIA GPU, GGUF-only model, or explicit --cpu mode).
    if allow_gguf_fallback || payloads.hf.is_none() {
        if let Some(gguf) = payloads.gguf.as_ref() {
            if caps.has_llama_server {
                let llama_gpu_layers = if !cpu_only && detect_llama_gpu_backend(caps) {
                    99
                } else {
                    0
                };
                return Ok(SelectedLaunch {
                    provider: ProviderKind::LlamaServer,
                    inspection: gguf.clone(),
                    gpu_plan: None,
                    llama_gpu_layers,
                    warnings: Vec::new(),
                });
            }
        }
    }

    if let Some(hf) = payloads.hf.as_ref() {
        if !hf.gpu_only && caps.has_cpu_vllm {
            return Ok(SelectedLaunch {
                provider: ProviderKind::VllmCpu,
                inspection: hf.clone(),
                gpu_plan: None,
                llama_gpu_layers: 0,
                warnings: Vec::new(),
            });
        }
        if hf.gpu_only {
            return Err(NauticalError::CapabilityUnsupported(format!(
                "model '{}' uses GPU-only quantization ({}) which cannot run on CPU vLLM; \
                 use an NVIDIA CUDA GPU with /opt/nautical/runtime/gpu/bin/vllm or provide a sibling .gguf with /usr/bin/llama-server",
                hf.canonical_path.display(),
                hf.quantization.as_deref().unwrap_or("unknown")
            )));
        }
    }

    let mut reasons = Vec::new();
    if !cpu_only && payloads.hf.is_some() {
        if !caps.has_nvidia_gpu {
            reasons.push("no NVIDIA CUDA GPU detected");
        } else if !caps.has_gpu_vllm {
            reasons.push("missing /opt/nautical/runtime/gpu/bin/vllm");
        }
    }
    if payloads.gguf.is_some() && !caps.has_llama_server {
        reasons.push("missing /usr/bin/llama-server");
    }
    if payloads.hf.is_some() && !caps.has_cpu_vllm {
        reasons.push("missing /opt/nautical/runtime/cpu/bin/vllm");
    }
    if reasons.is_empty() {
        reasons.push("no compatible provider/payload pair available");
    }

    Err(NauticalError::CapabilityUnsupported(format!(
        "no usable provider found ({})",
        reasons.join("; ")
    )))
}

#[derive(Debug, Clone, Default)]
pub struct LaunchOverrides {
    pub context_length: Option<u32>,
    pub gpu_memory_utilization: Option<f32>,
    pub cpu_threads: Option<u32>,
    pub api_key_file: Option<PathBuf>,
}

#[derive(Debug, Clone)]
pub struct LaunchSpec {
    pub provider: ProviderKind,
    pub executable: PathBuf,
    pub args: Vec<String>,
    pub env: BTreeMap<String, String>,
    pub env_remove: Vec<String>,
    pub effective_context_length: u32,
    pub effective_gpu_memory_utilization: Option<f32>,
    pub warnings: Vec<String>,
}

pub fn build_launch_spec(
    selected: &SelectedLaunch,
    paths: &RuntimePaths,
    prefs: &Preferences,
    overrides: &LaunchOverrides,
) -> Result<LaunchSpec> {
    let requested_ctx = overrides.context_length.unwrap_or(prefs.context_length);
    let effective_ctx = match selected.inspection.max_position_embeddings {
        Some(max_pos) if max_pos >= 256 => requested_ctx.min(max_pos),
        _ => requested_ctx,
    };

    let gpu_mem = selected
        .gpu_plan
        .as_ref()
        .map(|p| p.effective_utilization)
        .unwrap_or_else(|| {
            overrides
                .gpu_memory_utilization
                .unwrap_or(prefs.gpu_memory_utilization)
        });

    if !(0.10..=0.98).contains(&gpu_mem) || !gpu_mem.is_finite() {
        return Err(NauticalError::InvalidArgs(format!(
            "gpu memory utilization must be between 0.10 and 0.98, got {gpu_mem}"
        )));
    }

    let cpu_threads = overrides
        .cpu_threads
        .unwrap_or_else(|| prefs.effective_cpu_threads());
    if !(1..=256).contains(&cpu_threads) {
        return Err(NauticalError::InvalidArgs(format!(
            "cpu threads must be between 1 and 256, got {cpu_threads}"
        )));
    }

    // Strict offline environment variables & analytics opt-out enforced on every launch.
    let mut env = BTreeMap::new();
    env.insert("HF_HUB_OFFLINE".into(), "1".into());
    env.insert("TRANSFORMERS_OFFLINE".into(), "1".into());
    env.insert("HF_DATASETS_OFFLINE".into(), "1".into());
    env.insert("HF_HUB_DISABLE_TELEMETRY".into(), "1".into());
    env.insert("VLLM_DO_NOT_TRACK".into(), "1".into());
    env.insert("VLLM_NO_USAGE_STATS".into(), "1".into());
    env.insert("DO_NOT_TRACK".into(), "1".into());
    env.insert("ANONYMIZED_TELEMETRY".into(), "false".into());
    env.insert("NO_PROXY".into(), "127.0.0.1,localhost".into());
    env.insert("no_proxy".into(), "127.0.0.1,localhost".into());

    let env_remove = vec![
        "HTTP_PROXY".into(),
        "HTTPS_PROXY".into(),
        "ALL_PROXY".into(),
        "http_proxy".into(),
        "https_proxy".into(),
        "all_proxy".into(),
    ];

    let model_path = selected
        .inspection
        .canonical_path
        .to_string_lossy()
        .to_string();
    let port_str = paths.port.to_string();
    let ctx_str = effective_ctx.to_string();

    let (executable, args, effective_gpu_util) = match selected.provider {
        ProviderKind::VllmGpu => {
            if selected.inspection.format != ModelFormat::HuggingFace {
                return Err(NauticalError::CapabilityUnsupported(
                    "vllm-gpu requires a HuggingFace model directory".into(),
                ));
            }
            env.insert("PYTHONNOUSERSITE".into(), "1".into());
            env.insert("PYTHONDONTWRITEBYTECODE".into(), "1".into());
            let mut args = vec![
                "serve".into(),
                model_path,
                "--host".into(),
                LOOPBACK_HOST.into(),
                "--port".into(),
                port_str,
                "--served-model-name".into(),
                SERVED_MODEL_ALIAS.into(),
                "--enforce-eager".into(),
                "--max-num-seqs".into(),
                prefs.max_num_seqs_gpu.to_string(),
                "--max-model-len".into(),
                ctx_str,
                "--gpu-memory-utilization".into(),
                format!("{gpu_mem:.6}"),
            ];
            if let Some(q) = selected.inspection.quantization.as_deref() {
                if q.starts_with("bitsandbytes") {
                    args.push("--quantization".into());
                    args.push("bitsandbytes".into());
                    args.push("--load-format".into());
                    args.push("bitsandbytes".into());
                } else if q == "awq" {
                    args.push("--quantization".into());
                    args.push("awq".into());
                } else if q == "awq_marlin" {
                    args.push("--quantization".into());
                    args.push("awq_marlin".into());
                } else if q == "gptq" || q == "gptq_marlin" {
                    args.push("--quantization".into());
                    args.push(q.into());
                }
            }
            (paths.gpu_vllm_bin.clone(), args, Some(gpu_mem))
        }
        ProviderKind::VllmCpu => {
            if selected.inspection.format != ModelFormat::HuggingFace {
                return Err(NauticalError::CapabilityUnsupported(
                    "vllm-cpu requires a HuggingFace model directory".into(),
                ));
            }
            if selected.inspection.gpu_only {
                return Err(NauticalError::CapabilityUnsupported(
                    "GPU-only quantized model cannot be launched on vllm-cpu".into(),
                ));
            }
            env.insert("PYTHONNOUSERSITE".into(), "1".into());
            env.insert("PYTHONDONTWRITEBYTECODE".into(), "1".into());
            env.insert(
                "VLLM_CPU_KVCACHE_SPACE".into(),
                prefs.cpu_kv_cache_space_gib.to_string(),
            );
            env.insert("OMP_NUM_THREADS".into(), cpu_threads.to_string());
            env.insert("VLLM_TARGET_DEVICE".into(), "cpu".into());

            let args = vec![
                "serve".into(),
                model_path,
                "--host".into(),
                LOOPBACK_HOST.into(),
                "--port".into(),
                port_str,
                "--served-model-name".into(),
                SERVED_MODEL_ALIAS.into(),
                "--max-num-seqs".into(),
                prefs.max_num_seqs_cpu.to_string(),
                "--max-model-len".into(),
                ctx_str,
                "--dtype".into(),
                "auto".into(),
            ];
            (paths.cpu_vllm_bin.clone(), args, None)
        }
        ProviderKind::LlamaServer => {
            if selected.inspection.format != ModelFormat::Gguf {
                return Err(NauticalError::CapabilityUnsupported(
                    "llama-server requires a .gguf model file".into(),
                ));
            }
            // Honor explicit CPU mode (0 layers); otherwise honor llama_gpu_layers preference or detected GPU backend.
            let gpu_layers = if selected.llama_gpu_layers == 0 {
                0
            } else {
                prefs.llama_gpu_layers.unwrap_or(selected.llama_gpu_layers)
            };
            let mut args = vec![
                "--model".into(),
                model_path,
                "--host".into(),
                LOOPBACK_HOST.into(),
                "--port".into(),
                port_str,
                "--alias".into(),
                SERVED_MODEL_ALIAS.into(),
                "--ctx-size".into(),
                ctx_str,
                // An automatic slot count can start four slots even when the
                // desktop has only one user. Share one bounded context pool.
                "--parallel".into(),
                prefs.max_num_seqs_cpu.to_string(),
                "--kv-unified".into(),
                "--cache-ram".into(),
                "0".into(),
                "--no-cache-idle-slots".into(),
                "--threads".into(),
                cpu_threads.to_string(),
                "--n-gpu-layers".into(),
                gpu_layers.to_string(),
                "--cors-origins".into(),
                format!("http://{LOOPBACK_HOST}:{}", paths.port),
                "--no-cors-credentials".into(),
                "--metrics".into(),
                "--no-slots".into(),
                "--no-ui".into(),
            ];
            if let Some(key_file) = overrides.api_key_file.as_ref() {
                args.push("--api-key-file".into());
                args.push(key_file.to_string_lossy().to_string());
            }
            (paths.llama_server_bin.clone(), args, None)
        }
    };

    // Defensive invariant checks: never allow trust-remote-code or obsolete --disable-log-requests.
    if args
        .iter()
        .any(|a| a.contains("trust-remote-code") || a.contains("trust_remote_code"))
    {
        return Err(NauticalError::SecurityViolation(
            "trust-remote-code is strictly prohibited".into(),
        ));
    }

    Ok(LaunchSpec {
        provider: selected.provider,
        executable,
        args,
        env,
        env_remove,
        effective_context_length: effective_ctx,
        effective_gpu_memory_utilization: effective_gpu_util,
        warnings: selected.warnings.clone(),
    })
}
