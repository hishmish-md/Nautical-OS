use std::fs;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::error::{NauticalError, Result};
use crate::paths::RuntimePaths;
use crate::validate::validate_custom_name;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CatalogEntry {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub description: String,
    pub repo: String,
    pub file: String,
    #[serde(default = "default_revision")]
    pub revision: String,
    #[serde(default)]
    pub size_gib: Option<f64>,
    #[serde(default)]
    pub recommended_vram_gib: Option<u32>,
    #[serde(default)]
    pub sha256: Option<String>,
    #[serde(default)]
    pub fine_tuned: Option<bool>,
    #[serde(default)]
    pub base_model: Option<String>,
}

fn default_revision() -> String {
    "main".into()
}

#[derive(Debug, Default, Deserialize)]
#[serde(default)]
struct CatalogFile {
    models: Vec<CatalogEntry>,
}

/// Validates a Hugging Face repository slug (`owner/repo`), accepting an optional `https://huggingface.co/` prefix.
pub fn validate_repo(raw: &str) -> Result<String> {
    let trimmed = raw
        .trim()
        .strip_prefix("https://huggingface.co/")
        .unwrap_or(raw.trim())
        .trim_end_matches('/');
    if trimmed.is_empty() || trimmed.len() > 160 || trimmed.chars().any(|c| c.is_control()) {
        return Err(NauticalError::InvalidArgs(
            "invalid Hugging Face repository; expected 'owner/repo'".into(),
        ));
    }
    let parts: Vec<&str> = trimmed.split('/').collect();
    if parts.len() != 2 {
        return Err(NauticalError::InvalidArgs(format!(
            "invalid Hugging Face repository '{raw}'; expected 'owner/repo'"
        )));
    }
    for part in &parts {
        if part.is_empty()
            || *part == "."
            || *part == ".."
            || !part
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
        {
            return Err(NauticalError::InvalidArgs(format!(
                "invalid Hugging Face repository segment '{part}'"
            )));
        }
    }
    Ok(trimmed.to_owned())
}

/// Validates a relative `.gguf` file path inside a Hugging Face repository.
pub fn validate_hf_file(raw: &str) -> Result<String> {
    let trimmed = raw.trim().trim_start_matches("./");
    if trimmed.is_empty()
        || trimmed.len() > 256
        || trimmed.starts_with('/')
        || trimmed.contains('\\')
        || trimmed.chars().any(|c| c.is_control() || c.is_whitespace())
    {
        return Err(NauticalError::InvalidArgs(format!(
            "invalid Hugging Face GGUF path '{raw}'"
        )));
    }
    if !trimmed.to_ascii_lowercase().ends_with(".gguf") {
        return Err(NauticalError::InvalidArgs(format!(
            "Hugging Face model file must end with '.gguf', got '{trimmed}'"
        )));
    }
    for seg in trimmed.split('/') {
        if seg.is_empty() || seg == "." || seg == ".." {
            return Err(NauticalError::InvalidArgs(format!(
                "invalid Hugging Face GGUF path segment in '{trimmed}'"
            )));
        }
        if !seg
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-+@".contains(&b))
        {
            return Err(NauticalError::InvalidArgs(format!(
                "unsupported character in Hugging Face file path '{trimmed}'"
            )));
        }
    }
    Ok(trimmed.to_owned())
}

/// Validates a Hugging Face Git revision (branch, tag, or commit hash).
pub fn validate_revision(raw: &str) -> Result<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty()
        || trimmed.len() > 128
        || trimmed.starts_with('/')
        || trimmed.ends_with('/')
        || trimmed.contains("..")
        || trimmed.chars().any(|c| c.is_control() || c.is_whitespace())
        || !trimmed
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-/".contains(&b))
    {
        return Err(NauticalError::InvalidArgs(format!(
            "invalid Hugging Face revision '{raw}'"
        )));
    }
    Ok(trimmed.to_owned())
}

/// Validates a 64-character SHA-256 digest if specified in a catalog file.
pub fn validate_sha256(raw: &str) -> Result<String> {
    let normalized = raw.trim().to_ascii_lowercase();
    if normalized.len() != 64 || !normalized.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(NauticalError::Config(format!(
            "invalid sha256 digest '{raw}' in model catalog"
        )));
    }
    Ok(normalized)
}

fn validate_entry(mut entry: CatalogEntry) -> Result<CatalogEntry> {
    entry.id = validate_custom_name(&entry.id)?;
    entry.name = entry.name.trim().to_owned();
    if entry.name.is_empty() || entry.name.chars().any(char::is_control) {
        return Err(NauticalError::Config(format!(
            "catalog entry '{}' requires a single-line display name",
            entry.id
        )));
    }
    entry.description = entry.description.trim().to_owned();
    entry.repo = validate_repo(&entry.repo)?;
    entry.file = validate_hf_file(&entry.file)?;
    entry.revision = validate_revision(&entry.revision)?;
    entry.sha256 = entry
        .sha256
        .as_deref()
        .filter(|s| !s.trim().is_empty())
        .map(validate_sha256)
        .transpose()?;
    Ok(entry)
}

fn read_catalog_file(path: &Path) -> Result<Vec<CatalogEntry>> {
    if !path.is_file() {
        return Ok(Vec::new());
    }
    let raw = fs::read_to_string(path).map_err(|e| {
        NauticalError::io(format!("failed to read catalog '{}'", path.display()), e)
    })?;
    let parsed: CatalogFile = toml::from_str(&raw).map_err(|e| {
        NauticalError::Config(format!("failed to parse catalog '{}': {e}", path.display()))
    })?;
    parsed.models.into_iter().map(validate_entry).collect()
}

/// Loads the system Hugging Face catalog and applies any user overrides/additions by `id`.
pub fn load_catalog(paths: &RuntimePaths) -> Result<Vec<CatalogEntry>> {
    let mut entries = read_catalog_file(&paths.system_catalog_path())?;
    for custom in read_catalog_file(&paths.user_catalog_path())? {
        if let Some(slot) = entries.iter_mut().find(|existing| existing.id == custom.id) {
            *slot = custom;
        } else {
            entries.push(custom);
        }
    }
    Ok(entries)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_repo_file_and_revision_inputs() {
        assert_eq!(
            validate_repo("https://huggingface.co/HishMish/nautical-full-7b/").unwrap(),
            "HishMish/nautical-full-7b"
        );
        assert!(validate_repo("HishMish").is_err());
        assert!(validate_repo("https://evil.invalid/a/b").is_err());
        assert!(validate_repo("../a/b").is_err());

        assert_eq!(
            validate_hf_file("./gguf/full-q6_k.gguf").unwrap(),
            "gguf/full-q6_k.gguf"
        );
        assert!(validate_hf_file("/etc/passwd.gguf").is_err());
        assert!(validate_hf_file("../secret.gguf").is_err());
        assert!(validate_hf_file("model.safetensors").is_err());

        assert_eq!(validate_revision("main").unwrap(), "main");
        assert!(validate_revision("../main").is_err());
        assert!(validate_revision("main --flag").is_err());
    }

    #[test]
    fn merges_user_catalog_overrides_and_additions() {
        let dir = std::env::temp_dir().join(format!("nautical-cat-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let sys = dir.join("sys.toml");
        let usr = dir.join("usr.toml");
        fs::write(
            &sys,
            r#"
[[models]]
id = "nautical-light-3b"
name = "Nautical Light"
repo = "HishMish/nautical-light-3b"
file = "gguf/light-q8_0.gguf"
"#,
        )
        .unwrap();
        fs::write(
            &usr,
            r#"
[[models]]
id = "nautical-light-3b"
name = "Nautical Light Custom"
repo = "HishMish/nautical-light-3b"
file = "gguf/light-q8_0.gguf"
revision = "v2"

[[models]]
id = "custom-qwen"
name = "Custom Qwen"
repo = "Qwen/Qwen2.5-3B-Instruct-GGUF"
file = "qwen2.5-3b-instruct-q4_k_m.gguf"
"#,
        )
        .unwrap();
        let paths = RuntimePaths {
            model_dir: dir.clone(),
            gpu_vllm_bin: dir.join("gpu"),
            cpu_vllm_bin: dir.join("cpu"),
            llama_server_bin: dir.join("llama"),
            system_config_path: dir.join("sys-cfg.toml"),
            user_config_path: dir.join("usr-cfg.toml"),
            state_path: dir.join("state.toml"),
            port: 8787,
        };
        unsafe {
            std::env::set_var("NAUTICAL_CATALOG_PATH", &sys);
            std::env::set_var("NAUTICAL_USER_CATALOG_PATH", &usr);
        }
        let merged = load_catalog(&paths).unwrap();
        unsafe {
            std::env::remove_var("NAUTICAL_CATALOG_PATH");
            std::env::remove_var("NAUTICAL_USER_CATALOG_PATH");
        }
        assert_eq!(merged.len(), 2);
        assert_eq!(merged[0].name, "Nautical Light Custom");
        assert_eq!(merged[0].revision, "v2");
        assert_eq!(merged[1].id, "custom-qwen");
        let _ = fs::remove_dir_all(&dir);
    }
}
