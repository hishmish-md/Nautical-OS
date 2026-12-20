use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use crate::error::{NauticalError, Result};
use crate::paths::RuntimePaths;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum ModelFormat {
    HuggingFace,
    Gguf,
}

impl ModelFormat {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::HuggingFace => "hf",
            Self::Gguf => "gguf",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "kebab-case")]
pub enum ProviderPreference {
    #[default]
    Auto,
    VllmGpu,
    VllmCpu,
    LlamaServer,
}

impl ProviderPreference {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::VllmGpu => "vllm-gpu",
            Self::VllmCpu => "vllm-cpu",
            Self::LlamaServer => "llama-server",
        }
    }

    pub fn parse(s: &str) -> Result<Self> {
        match s.trim().to_ascii_lowercase().as_str() {
            "auto" => Ok(Self::Auto),
            "vllm-gpu" | "gpu" => Ok(Self::VllmGpu),
            "vllm-cpu" => Ok(Self::VllmCpu),
            "llama-server" | "llama" | "gguf" => Ok(Self::LlamaServer),
            other => Err(NauticalError::InvalidArgs(format!(
                "unknown provider '{other}'; expected one of: auto, vllm-gpu, vllm-cpu, llama-server"
            ))),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum ProviderKind {
    VllmGpu,
    VllmCpu,
    LlamaServer,
}

impl ProviderKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::VllmGpu => "vllm-gpu",
            Self::VllmCpu => "vllm-cpu",
            Self::LlamaServer => "llama-server",
        }
    }

    pub fn is_cpu(&self) -> bool {
        matches!(self, Self::VllmCpu | Self::LlamaServer)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Preferences {
    pub gpu_memory_utilization: f32,
    pub context_length: u32,
    pub cpu_threads: Option<u32>,
    pub llama_gpu_layers: Option<u32>,
    pub cpu_kv_cache_space_gib: u32,
    pub max_num_seqs_gpu: u32,
    pub max_num_seqs_cpu: u32,
    pub idle_unload_minutes: u32,
    pub verify_checksums: bool,
    pub prefer_provider: ProviderPreference,
    pub allow_gguf_fallback: bool,
}

impl Default for Preferences {
    fn default() -> Self {
        Self {
            gpu_memory_utilization: 0.85,
            context_length: 4096,
            cpu_threads: None,
            llama_gpu_layers: None,
            cpu_kv_cache_space_gib: 4,
            max_num_seqs_gpu: 1,
            max_num_seqs_cpu: 1,
            idle_unload_minutes: 30,
            verify_checksums: true,
            prefer_provider: ProviderPreference::Auto,
            allow_gguf_fallback: true,
        }
    }
}

impl Preferences {
    pub fn validate(&self) -> Result<()> {
        if !(0.10..=0.98).contains(&self.gpu_memory_utilization)
            || !self.gpu_memory_utilization.is_finite()
        {
            return Err(NauticalError::Config(format!(
                "gpu_memory_utilization must be between 0.10 and 0.98, got {}",
                self.gpu_memory_utilization
            )));
        }
        if !(256..=131_072).contains(&self.context_length) {
            return Err(NauticalError::Config(format!(
                "context_length must be between 256 and 131072, got {}",
                self.context_length
            )));
        }
        if let Some(threads) = self.cpu_threads {
            if !(1..=256).contains(&threads) {
                return Err(NauticalError::Config(format!(
                    "cpu_threads must be between 1 and 256, got {threads}"
                )));
            }
        }
        if let Some(layers) = self.llama_gpu_layers {
            if layers > 999 {
                return Err(NauticalError::Config(format!(
                    "llama_gpu_layers must be between 0 and 999, got {layers}"
                )));
            }
        }
        if !(1..=128).contains(&self.cpu_kv_cache_space_gib) {
            return Err(NauticalError::Config(format!(
                "cpu_kv_cache_space_gib must be between 1 and 128, got {}",
                self.cpu_kv_cache_space_gib
            )));
        }
        if !(1..=256).contains(&self.max_num_seqs_gpu) {
            return Err(NauticalError::Config(format!(
                "max_num_seqs_gpu must be between 1 and 256, got {}",
                self.max_num_seqs_gpu
            )));
        }
        if !(1..=64).contains(&self.max_num_seqs_cpu) {
            return Err(NauticalError::Config(format!(
                "max_num_seqs_cpu must be between 1 and 64, got {}",
                self.max_num_seqs_cpu
            )));
        }
        if self.idle_unload_minutes > 1440 {
            return Err(NauticalError::Config(format!(
                "idle_unload_minutes must be between 0 and 1440, got {}",
                self.idle_unload_minutes
            )));
        }
        Ok(())
    }

    pub fn effective_cpu_threads(&self) -> u32 {
        if let Some(t) = self.cpu_threads {
            return t;
        }
        let avail = std::thread::available_parallelism()
            .map(|n| n.get() as u32)
            .unwrap_or(4);
        // Leave headroom for the OS desktop session.
        if avail > 2 {
            (avail - 1).min(16)
        } else {
            avail.max(1)
        }
    }

    pub fn set_key(&mut self, key: &str, value: &str) -> Result<()> {
        match key {
            "gpu_memory_utilization" => {
                self.gpu_memory_utilization = value.parse::<f32>().map_err(|_| {
                    NauticalError::Config(format!("invalid float for {key}: '{value}'"))
                })?;
            }
            "context_length" => {
                self.context_length = value.parse::<u32>().map_err(|_| {
                    NauticalError::Config(format!("invalid integer for {key}: '{value}'"))
                })?;
            }
            "cpu_threads" => {
                if value.eq_ignore_ascii_case("auto") || value.eq_ignore_ascii_case("none") {
                    self.cpu_threads = None;
                } else {
                    self.cpu_threads = Some(value.parse::<u32>().map_err(|_| {
                        NauticalError::Config(format!(
                            "invalid integer or 'auto' for {key}: '{value}'"
                        ))
                    })?);
                }
            }
            "llama_gpu_layers" => {
                if value.eq_ignore_ascii_case("auto") || value.eq_ignore_ascii_case("none") {
                    self.llama_gpu_layers = None;
                } else {
                    self.llama_gpu_layers = Some(value.parse::<u32>().map_err(|_| {
                        NauticalError::Config(format!(
                            "invalid integer or 'auto' for {key}: '{value}'"
                        ))
                    })?);
                }
            }
            "cpu_kv_cache_space_gib" => {
                self.cpu_kv_cache_space_gib = value.parse::<u32>().map_err(|_| {
                    NauticalError::Config(format!("invalid integer for {key}: '{value}'"))
                })?;
            }
            "max_num_seqs_gpu" => {
                self.max_num_seqs_gpu = value.parse::<u32>().map_err(|_| {
                    NauticalError::Config(format!("invalid integer for {key}: '{value}'"))
                })?;
            }
            "max_num_seqs_cpu" => {
                self.max_num_seqs_cpu = value.parse::<u32>().map_err(|_| {
                    NauticalError::Config(format!("invalid integer for {key}: '{value}'"))
                })?;
            }
            "idle_unload_minutes" => {
                self.idle_unload_minutes = value.parse::<u32>().map_err(|_| {
                    NauticalError::Config(format!("invalid integer for {key}: '{value}'"))
                })?;
            }
            "verify_checksums" => {
                self.verify_checksums = parse_bool(key, value)?;
            }
            "allow_gguf_fallback" => {
                self.allow_gguf_fallback = parse_bool(key, value)?;
            }
            "prefer_provider" => {
                self.prefer_provider = ProviderPreference::parse(value)?;
            }
            _ => {
                return Err(NauticalError::Config(format!(
                    "unknown preference key '{key}'"
                )));
            }
        }
        self.validate()
    }
}

fn parse_bool(key: &str, value: &str) -> Result<bool> {
    match value.trim().to_ascii_lowercase().as_str() {
        "true" | "1" | "yes" | "on" => Ok(true),
        "false" | "0" | "no" | "off" => Ok(false),
        _ => Err(NauticalError::Config(format!(
            "invalid boolean for {key}: '{value}' (expected true/false)"
        ))),
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CustomModelEntry {
    pub name: String,
    pub path: PathBuf,
    pub format: ModelFormat,
    #[serde(default)]
    pub architecture: Option<String>,
    #[serde(default)]
    pub quantization: Option<String>,
    #[serde(default)]
    pub gpu_only: bool,
    #[serde(default)]
    pub max_position_embeddings: Option<u32>,
    #[serde(default)]
    pub imported_at_epoch: u64,
    #[serde(default)]
    pub total_bytes: u64,
    #[serde(default)]
    pub checksums: BTreeMap<String, String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_repo: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_file: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_revision: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub verified_size: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub verified_mtime_secs: Option<u64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct UserConfig {
    pub preferences: Preferences,
    pub active_custom: Option<String>,
    pub custom_models: BTreeMap<String, CustomModelEntry>,
}

impl UserConfig {
    pub fn load(paths: &RuntimePaths) -> Result<Self> {
        let mut cfg = if paths.system_config_path.is_file() {
            let raw = fs::read_to_string(&paths.system_config_path).map_err(|e| {
                NauticalError::io(
                    format!(
                        "failed to read system config '{}'",
                        paths.system_config_path.display()
                    ),
                    e,
                )
            })?;
            toml::from_str::<UserConfig>(&raw).map_err(|e| {
                NauticalError::Config(format!(
                    "failed to parse system config '{}': {e}",
                    paths.system_config_path.display()
                ))
            })?
        } else {
            UserConfig::default()
        };

        if paths.user_config_path.is_file() {
            let raw = fs::read_to_string(&paths.user_config_path).map_err(|e| {
                NauticalError::io(
                    format!(
                        "failed to read user config '{}'",
                        paths.user_config_path.display()
                    ),
                    e,
                )
            })?;
            cfg = toml::from_str::<UserConfig>(&raw).map_err(|e| {
                NauticalError::Config(format!(
                    "failed to parse user config '{}': {e}",
                    paths.user_config_path.display()
                ))
            })?;
        }

        cfg.preferences.validate()?;
        Ok(cfg)
    }

    pub fn save(&self, paths: &RuntimePaths) -> Result<()> {
        self.preferences.validate()?;
        let rendered = toml::to_string_pretty(self)
            .map_err(|e| NauticalError::Config(format!("failed to serialize user config: {e}")))?;
        atomic_write(&paths.user_config_path, rendered.as_bytes())
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct RuntimeState {
    pub desired_target: Option<String>,
    pub desired_custom_name: Option<String>,
    pub desired_cpu_only: bool,
    pub desired_provider: Option<ProviderKind>,
    pub requested_provider: Option<ProviderPreference>,
    pub requested_gpu_memory_utilization: Option<f32>,
    pub desired_model_path: Option<PathBuf>,
    pub desired_context_length: Option<u32>,
    pub desired_gpu_memory_utilization: Option<f32>,
    pub desired_cpu_threads: Option<u32>,
    pub verify_checksums: bool,
    pub active_provider: Option<ProviderKind>,
    pub active_pid: Option<u32>,
    pub started_at_epoch: Option<u64>,
    pub last_activity_epoch: Option<u64>,
    pub last_request_counter: Option<u64>,
    pub consecutive_metrics_failures: u32,
    pub last_stop_reason: Option<String>,
    pub verified_model_path: Option<PathBuf>,
    pub verified_model_size: Option<u64>,
    pub verified_model_mtime_secs: Option<u64>,
}

impl RuntimeState {
    pub fn load(paths: &RuntimePaths) -> Result<Self> {
        if !paths.state_path.is_file() {
            return Ok(Self::default());
        }
        let raw = fs::read_to_string(&paths.state_path).map_err(|e| {
            NauticalError::io(
                format!("failed to read state '{}'", paths.state_path.display()),
                e,
            )
        })?;
        toml::from_str::<RuntimeState>(&raw).map_err(|e| {
            NauticalError::Config(format!(
                "failed to parse state '{}': {e}",
                paths.state_path.display()
            ))
        })
    }

    pub fn save(&self, paths: &RuntimePaths) -> Result<()> {
        let rendered = toml::to_string_pretty(self)
            .map_err(|e| NauticalError::Config(format!("failed to serialize state: {e}")))?;
        atomic_write(&paths.state_path, rendered.as_bytes())
    }
}

pub fn now_epoch_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

pub fn atomic_write(path: &Path, data: &[u8]) -> Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| {
            NauticalError::io(
                format!("failed to create directory '{}'", parent.display()),
                e,
            )
        })?;
    }
    let tmp_name = format!(
        ".{}.tmp.{}",
        path.file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("nautical"),
        std::process::id()
    );
    let tmp_path = path.with_file_name(tmp_name);
    fs::write(&tmp_path, data).map_err(|e| {
        NauticalError::io(
            format!("failed to write temporary file '{}'", tmp_path.display()),
            e,
        )
    })?;
    if let Err(e) = fs::rename(&tmp_path, path) {
        // On Windows, rename fails if target exists; remove then rename.
        if path.exists() {
            let _ = fs::remove_file(path);
            fs::rename(&tmp_path, path).map_err(|e2| {
                let _ = fs::remove_file(&tmp_path);
                NauticalError::io(format!("failed to persist '{}'", path.display()), e2)
            })?;
        } else {
            let _ = fs::remove_file(&tmp_path);
            return Err(NauticalError::io(
                format!("failed to persist '{}'", path.display()),
                e,
            ));
        }
    }
    Ok(())
}
