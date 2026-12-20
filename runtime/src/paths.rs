use std::env;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

use crate::error::{NauticalError, Result};

pub const LOOPBACK_HOST: &str = "127.0.0.1";
pub const DEFAULT_PORT: u16 = 8787;
pub const SERVED_MODEL_ALIAS: &str = "nautical";

pub const SYSTEMD_SERVICE_NAME: &str = "nautical-model.service";
pub const SYSTEMD_IDLE_TIMER_NAME: &str = "nautical-model-idle.timer";

pub const DEFAULT_SYSTEM_MODEL_DIR: &str = "/var/lib/nautical/models";
pub const DEFAULT_GPU_VLLM_BIN: &str = "/opt/nautical/runtime/gpu/bin/vllm";
pub const DEFAULT_CPU_VLLM_BIN: &str = "/opt/nautical/runtime/cpu/bin/vllm";
pub const DEFAULT_LLAMA_SERVER_BIN: &str = "/usr/bin/llama-server";
pub const DEFAULT_CURL_BIN: &str = "/usr/bin/curl";
pub const DEFAULT_SYSTEM_CONFIG: &str = "/etc/nautical/model-defaults.toml";
pub const DEFAULT_SYSTEM_CATALOG: &str = "/usr/share/nautical/model-catalog.toml";

/// Resolved runtime paths with environment overrides for testing and customization.
#[derive(Debug, Clone)]
pub struct RuntimePaths {
    pub model_dir: PathBuf,
    pub gpu_vllm_bin: PathBuf,
    pub cpu_vllm_bin: PathBuf,
    pub llama_server_bin: PathBuf,
    pub system_config_path: PathBuf,
    pub user_config_path: PathBuf,
    pub state_path: PathBuf,
    pub port: u16,
}

impl RuntimePaths {
    pub fn resolve() -> Self {
        let model_dir = env::var_os("NAUTICAL_MODEL_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(DEFAULT_SYSTEM_MODEL_DIR));

        let gpu_vllm_bin = env::var_os("NAUTICAL_GPU_VLLM_BIN")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(DEFAULT_GPU_VLLM_BIN));

        let cpu_vllm_bin = env::var_os("NAUTICAL_CPU_VLLM_BIN")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(DEFAULT_CPU_VLLM_BIN));

        let llama_server_bin = env::var_os("NAUTICAL_LLAMA_SERVER_BIN")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(DEFAULT_LLAMA_SERVER_BIN));

        let system_config_path = env::var_os("NAUTICAL_SYSTEM_CONFIG")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(DEFAULT_SYSTEM_CONFIG));

        let user_config_path = env::var_os("NAUTICAL_CONFIG_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(default_user_config_path);

        let state_path = env::var_os("NAUTICAL_STATE_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(default_state_path);

        let port = env::var("NAUTICAL_PORT")
            .ok()
            .and_then(|v| v.parse::<u16>().ok())
            .filter(|&p| p > 0)
            .unwrap_or(DEFAULT_PORT);

        Self {
            model_dir,
            gpu_vllm_bin,
            cpu_vllm_bin,
            llama_server_bin,
            system_config_path,
            user_config_path,
            state_path,
            port,
        }
    }

    pub fn curl_bin(&self) -> PathBuf {
        env::var_os("NAUTICAL_CURL_BIN")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(DEFAULT_CURL_BIN))
    }

    pub fn user_model_dir(&self) -> PathBuf {
        env::var_os("NAUTICAL_USER_MODEL_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(default_user_model_dir)
    }

    pub fn system_catalog_path(&self) -> PathBuf {
        env::var_os("NAUTICAL_CATALOG_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(DEFAULT_SYSTEM_CATALOG))
    }

    pub fn user_catalog_path(&self) -> PathBuf {
        env::var_os("NAUTICAL_USER_CATALOG_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(|| self.user_config_path.with_file_name("model-catalog.toml"))
    }

    pub fn builtin_hf_dir(&self, profile: &str) -> PathBuf {
        self.model_dir.join(profile)
    }

    pub fn builtin_gguf_path(&self, profile: &str) -> PathBuf {
        self.model_dir.join(format!("{profile}.gguf"))
    }

    pub fn api_key_path(&self) -> PathBuf {
        env::var_os("NAUTICAL_API_KEY_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(default_api_key_path)
    }

    pub fn endpoint_url(&self) -> String {
        format!("http://{}:{}/v1/chat/completions", LOOPBACK_HOST, self.port)
    }
}

fn default_api_key_path() -> PathBuf {
    if let Some(xdg_state) = env::var_os("XDG_STATE_HOME") {
        if !xdg_state.is_empty() {
            return PathBuf::from(xdg_state)
                .join("nautical")
                .join("model-api-key");
        }
    }
    home_dir()
        .join(".local")
        .join("state")
        .join("nautical")
        .join("model-api-key")
}

/// Reads a valid 32..=128 hex character local API key file if present.
pub fn read_local_api_key(path: &Path) -> Option<String> {
    let meta = fs::symlink_metadata(path).ok()?;
    if !meta.is_file() || meta.len() == 0 || meta.len() > 256 {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.mode() & 0o077 != 0 || meta.nlink() != 1 {
            return None;
        }
    }
    let raw = fs::read_to_string(path).ok()?;
    let trimmed = raw.trim();
    if trimmed.len() >= 32 && trimmed.len() <= 128 && trimmed.bytes().all(|b| b.is_ascii_hexdigit())
    {
        Some(trimmed.to_owned())
    } else {
        None
    }
}

/// Ensures a mode-0600 per-user loopback API key exists (BUG-11).
pub fn ensure_local_api_key(path: &Path) -> Result<String> {
    if let Some(existing) = read_local_api_key(path) {
        return Ok(existing);
    }
    let parent = path.parent().ok_or_else(|| {
        NauticalError::Config(format!("invalid API key path '{}'", path.display()))
    })?;
    if path.symlink_metadata().is_ok() {
        return Err(NauticalError::SecurityViolation(format!(
            "invalid or non-private local API key at '{}'. Use a private regular file (mode 0600) or move it aside before restarting.",
            path.display()
        )));
    }
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder
        .recursive(true)
        .create(parent)
        .map_err(|e| NauticalError::io("failed to create the API key directory", e))?;
    let mut entropy = [0u8; 32];
    let mut rng = fs::File::open("/dev/urandom")
        .map_err(|e| NauticalError::io("failed to open /dev/urandom for API key", e))?;
    rng.read_exact(&mut entropy)
        .map_err(|e| NauticalError::io("failed to read randomness for API key", e))?;
    let hex: String = entropy.iter().map(|b| format!("{b:02x}")).collect();
    // Create with restricted permissions from the first byte. A second start
    // cannot replace the first process's credential or follow an existing link.
    let mut create = fs::OpenOptions::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        create.mode(0o600);
    }
    let mut file = create
        .create_new(true)
        .write(true)
        .open(path)
        .map_err(|e| NauticalError::io("failed to create the local API key", e))?;
    use std::io::Write;
    if let Err(e) = writeln!(file, "{hex}") {
        let _ = fs::remove_file(path);
        return Err(NauticalError::io("failed to write the local API key", e));
    }
    Ok(hex)
}

fn home_dir() -> PathBuf {
    env::var_os("HOME")
        .or_else(|| env::var_os("USERPROFILE"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

fn default_user_config_path() -> PathBuf {
    if let Some(xdg) = env::var_os("XDG_CONFIG_HOME") {
        if !xdg.is_empty() {
            return PathBuf::from(xdg).join("nautical").join("model.toml");
        }
    }
    home_dir()
        .join(".config")
        .join("nautical")
        .join("model.toml")
}

fn default_user_model_dir() -> PathBuf {
    if let Some(xdg) = env::var_os("XDG_DATA_HOME") {
        if !xdg.is_empty() {
            return PathBuf::from(xdg).join("nautical").join("models");
        }
    }
    home_dir()
        .join(".local")
        .join("share")
        .join("nautical")
        .join("models")
}

fn default_state_path() -> PathBuf {
    if let Some(xdg_runtime) = env::var_os("XDG_RUNTIME_DIR") {
        if !xdg_runtime.is_empty() {
            return PathBuf::from(xdg_runtime)
                .join("nautical")
                .join("model-state.toml");
        }
    }
    if let Some(xdg_state) = env::var_os("XDG_STATE_HOME") {
        if !xdg_state.is_empty() {
            return PathBuf::from(xdg_state)
                .join("nautical")
                .join("model-state.toml");
        }
    }
    home_dir()
        .join(".local")
        .join("state")
        .join("nautical")
        .join("model-state.toml")
}
