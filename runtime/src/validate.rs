use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::config::ModelFormat;
use crate::error::{NauticalError, Result};

const GGUF_MAGIC: &[u8; 4] = b"GGUF";
const GPU_ONLY_QUANT_METHODS: &[&str] = &[
    "bitsandbytes",
    "awq",
    "awq_marlin",
    "gptq",
    "gptq_marlin",
    "marlin",
    "exl2",
    "fp8",
    "fbgemm_fp8",
    "compressed-tensors",
];

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct ModelOriginMetadata {
    #[serde(default)]
    pub profile: Option<String>,
    #[serde(default)]
    pub display_name: Option<String>,
    #[serde(default)]
    pub base_model: Option<String>,
    #[serde(default)]
    pub fine_tuned: Option<bool>,
    #[serde(default)]
    pub source: Option<String>,
    #[serde(default)]
    pub version: Option<String>,
}

impl ModelOriginMetadata {
    pub fn origin_label(&self) -> &'static str {
        match self.fine_tuned {
            Some(true) => "fine-tuned",
            Some(false) => "upstream",
            None => "unknown",
        }
    }
}

#[derive(Debug, Clone)]
pub struct ModelInspection {
    pub canonical_path: PathBuf,
    pub format: ModelFormat,
    pub architecture: Option<String>,
    pub model_type: Option<String>,
    pub quantization: Option<String>,
    pub gpu_only: bool,
    pub max_position_embeddings: Option<u32>,
    pub weight_file_count: usize,
    pub total_bytes: u64,
    pub origin: Option<ModelOriginMetadata>,
}

impl ModelInspection {
    pub fn origin_summary(&self) -> String {
        match &self.origin {
            Some(meta) => {
                let mut parts = vec![meta.origin_label().to_string()];
                if let Some(ft) = meta.fine_tuned {
                    parts.push(format!("fine_tuned={ft}"));
                }
                if let Some(base) = &meta.base_model {
                    parts.push(format!("base={base}"));
                }
                parts.join(", ")
            }
            None => "unknown (unmarked)".into(),
        }
    }
}

pub fn load_origin_metadata(model_path: &Path) -> Option<ModelOriginMetadata> {
    let candidate = if model_path.is_dir() {
        model_path.join("nautical-model.json")
    } else {
        let sidecar = PathBuf::from(format!("{}.nautical-model.json", model_path.display()));
        if sidecar.is_file() {
            sidecar
        } else if matches!(model_path.file_name().and_then(|n| n.to_str()), Some("light.gguf" | "full.gguf")) {
            model_path.with_extension("").join("nautical-model.json")
        } else {
            return None;
        }
    };
    // This file is an optional display hint, never a trust decision. A raw
    // training export has profile.id instead of the packager's tier name.
    const LIMIT: u64 = 64 * 1024;
    let stat = fs::symlink_metadata(&candidate).ok()?;
    if !stat.is_file() || stat.len() > LIMIT {
        return None;
    }
    let mut raw = Vec::new();
    File::open(candidate).ok()?.take(LIMIT + 1).read_to_end(&mut raw).ok()?;
    if raw.len() as u64 > LIMIT {
        return None;
    }
    let mut value: Value = serde_json::from_slice(&raw).ok()?;
    if value.get("profile").is_some_and(Value::is_object) {
        let profile = value.as_object_mut()?.remove("profile")?;
        if value.get("base_model").is_none() {
            value["base_model"] = profile.get("id")?.clone();
        }
    }
    let mut display: ModelOriginMetadata = serde_json::from_value(value).ok()?;
    // Identifiers can be displayed in the terminal and parsed as status lines.
    display.base_model = display.base_model.filter(|id| {
        !id.is_empty()
            && id.len() <= 256
            && id.bytes().all(|c| c.is_ascii_alphanumeric() || b"-_./:@+".contains(&c))
    });
    Some(display)
}

/// Returns true if `path` resides under `/tmp` or `/var/tmp`, which are isolated
/// inside `nautical-model.service` by `PrivateTmp=yes` (BUG-10).
pub fn is_private_tmp_path(path: &Path) -> bool {
    path.starts_with("/tmp") || path.starts_with("/var/tmp")
}

/// Validates a user-supplied path for safety and canonicalizes it.
pub fn validate_and_canonicalize_path(raw: &Path) -> Result<PathBuf> {
    let raw_str = raw.to_string_lossy();
    if raw_str.trim().is_empty() {
        return Err(NauticalError::PathValidation {
            path: raw.to_path_buf(),
            reason: "path is empty".into(),
        });
    }
    if raw_str.chars().any(|c| c == '\0' || c.is_control()) {
        return Err(NauticalError::SecurityViolation(
            "path contains NUL or control characters".into(),
        ));
    }

    let canonical = fs::canonicalize(raw).map_err(|e| NauticalError::PathValidation {
        path: raw.to_path_buf(),
        reason: format!("cannot resolve path: {e}"),
    })?;

    let meta = fs::metadata(&canonical).map_err(|e| NauticalError::PathValidation {
        path: canonical.clone(),
        reason: format!("cannot stat path: {e}"),
    })?;

    if !meta.is_file() && !meta.is_dir() {
        return Err(NauticalError::SecurityViolation(format!(
            "path '{}' is neither a regular file nor a directory",
            canonical.display()
        )));
    }

    Ok(canonical)
}

/// Validates a custom model alias name (safe identifier for TOML keys and CLI).
pub fn validate_custom_name(name: &str) -> Result<String> {
    let trimmed = name.trim();
    if trimmed.is_empty() || trimmed.len() > 64 {
        return Err(NauticalError::InvalidArgs(
            "model name must be 1..=64 characters".into(),
        ));
    }
    if matches!(trimmed, "light" | "full" | "custom" | "none") {
        return Err(NauticalError::InvalidArgs(format!(
            "model name '{trimmed}' is reserved"
        )));
    }
    let valid = trimmed
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'));
    if !valid || trimmed.starts_with('.') {
        return Err(NauticalError::InvalidArgs(format!(
            "model name '{trimmed}' may only contain ASCII letters, digits, '-', '_', '.' and must not start with '.'"
        )));
    }
    Ok(trimmed.to_string())
}

/// Inspects and validates either a HuggingFace model directory or a GGUF file.
/// If a directory contains no `config.json` but exactly one `.gguf` file, it resolves to that GGUF.
pub fn inspect_model_path(path: &Path) -> Result<ModelInspection> {
    let canonical = validate_and_canonicalize_path(path)?;
    if canonical.is_file() {
        return inspect_gguf_file(&canonical);
    }

    let config_json = canonical.join("config.json");
    if config_json.is_file() {
        return inspect_hf_directory(&canonical);
    }

    // Check if directory contains a single GGUF file.
    let mut ggufs = Vec::new();
    let entries = fs::read_dir(&canonical)
        .map_err(|e| NauticalError::io(format!("failed to list '{}'", canonical.display()), e))?;
    for entry in entries {
        let entry = entry.map_err(|e| {
            NauticalError::io(format!("failed to read entry in '{}'", canonical.display()), e)
        })?;
        let p = entry.path();
        if p.is_file()
            && p.extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("gguf"))
                .unwrap_or(false)
        {
            ggufs.push(p);
        }
    }

    if ggufs.len() == 1 {
        return inspect_gguf_file(&ggufs[0]);
    }
    if ggufs.len() > 1 {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "directory contains multiple .gguf files; pass the specific .gguf file path"
                .into(),
        });
    }

    Err(NauticalError::ModelValidation {
        path: canonical,
        reason: "directory contains neither HuggingFace config.json nor a .gguf payload".into(),
    })
}

pub fn inspect_gguf_file(path: &Path) -> Result<ModelInspection> {
    inspect_gguf_inner(path, true)
}

/// Validates a staged GGUF payload (such as `<alias>.gguf.part`) without requiring
/// the final `.gguf` suffix. Checks regular file, >= 24-byte header, magic, and version.
pub fn inspect_gguf_payload(path: &Path) -> Result<ModelInspection> {
    inspect_gguf_inner(path, false)
}

fn inspect_gguf_inner(path: &Path, require_extension: bool) -> Result<ModelInspection> {
    let canonical = validate_and_canonicalize_path(path)?;
    if !canonical.is_file() {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "expected a regular .gguf file".into(),
        });
    }

    if require_extension {
        let ext_ok = canonical
            .extension()
            .and_then(|e| e.to_str())
            .map(|e| e.eq_ignore_ascii_case("gguf"))
            .unwrap_or(false);
        if !ext_ok {
            return Err(NauticalError::ModelValidation {
                path: canonical,
                reason: "file does not have a .gguf extension".into(),
            });
        }
    }

    let meta = fs::metadata(&canonical)
        .map_err(|e| NauticalError::io(format!("failed to stat '{}'", canonical.display()), e))?;
    if meta.len() < 24 {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "GGUF file is truncated (smaller than 24-byte header)".into(),
        });
    }

    let mut file = File::open(&canonical)
        .map_err(|e| NauticalError::io(format!("failed to open '{}'", canonical.display()), e))?;
    let mut header = [0u8; 8];
    file.read_exact(&mut header).map_err(|e| {
        NauticalError::io(
            format!("failed to read GGUF header '{}'", canonical.display()),
            e,
        )
    })?;

    if &header[0..4] != GGUF_MAGIC {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "invalid GGUF magic header (expected 'GGUF')".into(),
        });
    }
    let version = u32::from_le_bytes([header[4], header[5], header[6], header[7]]);
    if !(2..=3).contains(&version) {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: format!("unsupported GGUF version {version} (expected 2 or 3)"),
        });
    }

    let origin = load_origin_metadata(&canonical);

    Ok(ModelInspection {
        canonical_path: canonical,
        format: ModelFormat::Gguf,
        architecture: Some(format!("gguf-v{version}")),
        model_type: Some("gguf".into()),
        quantization: Some("gguf".into()),
        gpu_only: false,
        max_position_embeddings: None,
        weight_file_count: 1,
        total_bytes: meta.len(),
        origin,
    })
}

pub fn inspect_hf_directory(dir: &Path) -> Result<ModelInspection> {
    let canonical = validate_and_canonicalize_path(dir)?;
    if !canonical.is_dir() {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "expected a HuggingFace model directory".into(),
        });
    }

    let config_path = canonical.join("config.json");
    if !config_path.is_file() {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "missing config.json".into(),
        });
    }

    let config_raw = fs::read_to_string(&config_path).map_err(|e| {
        NauticalError::io(format!("failed to read '{}'", config_path.display()), e)
    })?;
    let config: Value = serde_json::from_str(&config_raw).map_err(|e| {
        NauticalError::ModelValidation {
            path: config_path.clone(),
            reason: format!("invalid JSON in config.json: {e}"),
        }
    })?;

    // Security policy: never allow models that require trust_remote_code.
    if config.get("auto_map").is_some() {
        return Err(NauticalError::SecurityViolation(format!(
            "model '{}' declares 'auto_map' in config.json which requires trust-remote-code (disallowed)",
            canonical.display()
        )));
    }

    let mut safetensors_count = 0usize;
    let mut pickle_weight_count = 0usize;
    let mut has_tokenizer = false;
    let mut total_bytes = 0u64;

    let entries = fs::read_dir(&canonical)
        .map_err(|e| NauticalError::io(format!("failed to read '{}'", canonical.display()), e))?;

    for entry in entries {
        let entry = entry.map_err(|e| {
            NauticalError::io(format!("failed to read entry in '{}'", canonical.display()), e)
        })?;
        let p = entry.path();
        let name = p
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default();

        // Security policy: disallow arbitrary Python modules inside model folders (even symlinks).
        if name.ends_with(".py") {
            return Err(NauticalError::SecurityViolation(format!(
                "model directory '{}' contains Python file '{name}'; custom remote code is disallowed",
                canonical.display()
            )));
        }

        // Detect broken symlinks cleanly (supports valid relative symlinks via metadata follow).
        let is_symlink = fs::symlink_metadata(&p)
            .map(|m| m.file_type().is_symlink())
            .unwrap_or(false);
        if is_symlink && !p.exists() {
            return Err(NauticalError::ModelValidation {
                path: canonical,
                reason: format!(
                    "broken symlink '{name}' in model directory; verify relative symlink targets exist"
                ),
            });
        }

        if !p.is_file() {
            continue;
        }

        if let Ok(meta) = fs::metadata(&p) {
            total_bytes = total_bytes.saturating_add(meta.len());
        }

        if name.ends_with(".safetensors") {
            safetensors_count += 1;
        } else if name.ends_with(".bin") || name.ends_with(".pt") || name.ends_with(".pth") {
            pickle_weight_count += 1;
        }

        if matches!(
            name,
            "tokenizer.json" | "tokenizer_config.json" | "tokenizer.model"
        ) {
            has_tokenizer = true;
        }
    }

    if !has_tokenizer {
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "missing tokenizer files (expected tokenizer.json or tokenizer_config.json)"
                .into(),
        });
    }

    if safetensors_count == 0 {
        if pickle_weight_count > 0 {
            return Err(NauticalError::SecurityViolation(format!(
                "model '{}' only contains pickle weight files (.bin/.pt); only .safetensors weights are permitted",
                canonical.display()
            )));
        }
        return Err(NauticalError::ModelValidation {
            path: canonical,
            reason: "no .safetensors weight files found".into(),
        });
    }

    let model_type = config
        .get("model_type")
        .and_then(Value::as_str)
        .map(ToString::to_string);

    let architecture = config
        .get("architectures")
        .and_then(Value::as_array)
        .and_then(|arr| arr.first())
        .and_then(Value::as_str)
        .map(ToString::to_string);

    let max_position_embeddings = config
        .get("max_position_embeddings")
        .and_then(Value::as_u64)
        .and_then(|v| u32::try_from(v).ok());

    let (quantization, gpu_only) = detect_quantization(&config);
    let origin = load_origin_metadata(&canonical);

    Ok(ModelInspection {
        canonical_path: canonical,
        format: ModelFormat::HuggingFace,
        architecture,
        model_type,
        quantization,
        gpu_only,
        max_position_embeddings,
        weight_file_count: safetensors_count,
        total_bytes,
        origin,
    })
}

fn detect_quantization(config: &Value) -> (Option<String>, bool) {
    let Some(qcfg) = config.get("quantization_config") else {
        return (None, false);
    };
    let method = qcfg
        .get("quant_method")
        .and_then(Value::as_str)
        .map(|s| s.to_ascii_lowercase());

    let Some(method_str) = method else {
        // Handle bitsandbytes HF configs where `quant_method` is omitted and `load_in_4bit` /
        // `load_in_8bit` / `bnb_4bit_quant_type` is declared directly.
        let has_bnb = qcfg.get("bnb_4bit_quant_type").is_some()
            || qcfg.get("load_in_4bit").and_then(Value::as_bool) == Some(true)
            || qcfg.get("load_in_8bit").and_then(Value::as_bool) == Some(true);
        if has_bnb {
            let qtype = qcfg
                .get("bnb_4bit_quant_type")
                .and_then(Value::as_str)
                .unwrap_or(if qcfg.get("load_in_8bit").and_then(Value::as_bool) == Some(true) {
                    "8bit"
                } else {
                    "4bit"
                });
            return (Some(format!("bitsandbytes-{qtype}")), true);
        }
        return (Some("unknown".into()), false);
    };

    let gpu_only = GPU_ONLY_QUANT_METHODS.contains(&method_str.as_str());

    if method_str == "bitsandbytes" {
        let qtype = qcfg
            .get("bnb_4bit_quant_type")
            .and_then(Value::as_str)
            .unwrap_or("4bit");
        return (Some(format!("bitsandbytes-{qtype}")), true);
    }

    (Some(method_str), gpu_only)
}
