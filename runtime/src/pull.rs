use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use serde_json::{json, Value};

use crate::catalog::{
    load_catalog, validate_hf_file, validate_repo, validate_revision, CatalogEntry,
};
use crate::checksum::compute_model_checksums;
use crate::cli::PullOptions;
use crate::config::{now_epoch_secs, CustomModelEntry, ModelFormat, UserConfig};
use crate::error::{NauticalError, Result};
use crate::paths::RuntimePaths;
use crate::validate::{inspect_gguf_file, validate_custom_name};

#[derive(Debug, Clone)]
pub struct PulledModel {
    pub alias: String,
    pub path: PathBuf,
    pub repo: String,
    pub file: String,
    pub revision: String,
    pub total_bytes: u64,
    pub checksums: BTreeMap<String, String>,
    pub default_custom: bool,
    pub updated: bool,
}

pub fn build_hf_api_url(repo: &str, revision: &str) -> String {
    format!("https://huggingface.co/api/models/{repo}/revision/{revision}")
}

pub fn build_hf_download_url(repo: &str, revision: &str, file: &str) -> String {
    format!("https://huggingface.co/{repo}/resolve/{revision}/{file}")
}

/// Validates a Hugging Face bearer token so it can safely be written to curl's config stdin.
fn sanitize_token(raw: &str) -> Result<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(NauticalError::InvalidArgs(
            "Hugging Face token cannot be empty".into(),
        ));
    }
    if trimmed.len() > 512
        || trimmed
            .chars()
            .any(|c| c.is_control() || c == '"' || c == '\\' || c.is_whitespace())
    {
        return Err(NauticalError::SecurityViolation(
            "invalid characters in Hugging Face token".into(),
        ));
    }
    Ok(trimmed.to_owned())
}

fn format_curl_config(url: &str, token: Option<&str>) -> Result<String> {
    if !url.starts_with("https://huggingface.co/")
        || url
            .chars()
            .any(|c| c.is_control() || c == '"' || c.is_whitespace())
    {
        return Err(NauticalError::SecurityViolation(format!(
            "refused non-HuggingFace or malformed URL '{url}'"
        )));
    }
    let mut cfg = format!("url = \"{url}\"\n");
    if let Some(tok) = token {
        let clean = sanitize_token(tok)?;
        cfg.push_str(&format!("header = \"Authorization: Bearer {clean}\"\n"));
    }
    Ok(cfg)
}

fn curl_executable(paths: &RuntimePaths) -> Result<PathBuf> {
    let curl = paths.curl_bin();
    if !curl.is_file() {
        return Err(NauticalError::CapabilityUnsupported(format!(
            "curl executable not found ({}) for Hugging Face downloads",
            curl.display()
        )));
    }
    Ok(curl)
}

fn run_curl_to_stdout(curl: &Path, url: &str, token: Option<&str>) -> Result<Vec<u8>> {
    let cfg = format_curl_config(url, token)?;
    let mut child = Command::new(curl)
        .args([
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--connect-timeout",
            "20",
            "--max-time",
            "60",
            "-K",
            "-",
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| NauticalError::io("failed to execute curl", e))?;

    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(cfg.as_bytes())
            .map_err(|e| NauticalError::io("failed to pass request config to curl", e))?;
    }
    let out = child
        .wait_with_output()
        .map_err(|e| NauticalError::io("failed waiting for curl metadata request", e))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr).trim().to_owned();
        return Err(NauticalError::Service(if err.is_empty() {
            format!("Hugging Face request failed with status {}", out.status)
        } else {
            format!("Hugging Face request failed: {err}")
        }));
    }
    Ok(out.stdout)
}

fn run_curl_to_file(curl: &Path, url: &str, token: Option<&str>, dest: &Path) -> Result<()> {
    let cfg = format_curl_config(url, token)?;
    let mut child = Command::new(curl)
        .args([
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--continue-at",
            "-",
            "--connect-timeout",
            "20",
            "--output",
        ])
        .arg(dest)
        .args(["-K", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| NauticalError::io("failed to execute curl", e))?;

    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(cfg.as_bytes())
            .map_err(|e| NauticalError::io("failed to pass download config to curl", e))?;
    }
    let out = child
        .wait_with_output()
        .map_err(|e| NauticalError::io("failed waiting for curl download", e))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr).trim().to_owned();
        return Err(NauticalError::Service(if err.is_empty() {
            format!("Hugging Face download failed with status {}", out.status)
        } else {
            format!("Hugging Face download failed: {err}")
        }));
    }
    Ok(())
}

/// Picks a single `.gguf` file from a Hugging Face repository file list, or lists candidates if ambiguous.
pub fn select_gguf_from_siblings(repo: &str, files: &[String]) -> Result<String> {
    let mut ggufs: Vec<&str> = files
        .iter()
        .map(String::as_str)
        .filter(|name| {
            let lower = name.to_ascii_lowercase();
            lower.ends_with(".gguf") && !lower.contains("mmproj")
        })
        .collect();
    ggufs.sort_unstable();
    match ggufs.len() {
        0 => Err(NauticalError::NotFound(format!(
            "no .gguf file found in Hugging Face repo '{repo}'; provide a GGUF repo or specify --file"
        ))),
        1 => validate_hf_file(ggufs[0]),
        _ => {
            let sample = ggufs
                .iter()
                .take(8)
                .copied()
                .collect::<Vec<_>>()
                .join(", ");
            let extra = if ggufs.len() > 8 { ", …" } else { "" };
            Err(NauticalError::InvalidArgs(format!(
                "multiple .gguf files found in '{repo}'; specify --file with one of: {sample}{extra}"
            )))
        }
    }
}

fn parse_siblings_json(bytes: &[u8]) -> Result<Vec<String>> {
    let value: Value = serde_json::from_slice(bytes).map_err(|e| {
        NauticalError::Service(format!("invalid Hugging Face metadata JSON: {e}"))
    })?;
    let arr = value["siblings"].as_array().ok_or_else(|| {
        NauticalError::Service("Hugging Face metadata response is missing 'siblings'".into())
    })?;
    Ok(arr
        .iter()
        .filter_map(|item| item.get("rfilename").and_then(Value::as_str))
        .map(ToString::to_string)
        .collect())
}

fn default_alias_for(repo: &str, file: &str) -> Result<String> {
    let candidate = Path::new(file)
        .file_stem()
        .and_then(|s| s.to_str())
        .or_else(|| repo.split('/').nth(1))
        .unwrap_or("custom-model");
    validate_custom_name(candidate)
}

fn resolved_source(
    opts: &PullOptions,
    catalog: &[CatalogEntry],
    curl: &Path,
    token: Option<&str>,
) -> Result<(
    String,
    String,
    String,
    String,
    Option<String>,
    Option<CatalogEntry>,
)> {
    if let Some(id) = opts.catalog_id.as_deref() {
        let entry = catalog
            .iter()
            .find(|item| item.id == id)
            .cloned()
            .ok_or_else(|| {
                NauticalError::NotFound(format!(
                    "catalog model '{id}' not found; run 'nautical-model catalog' or pass --repo <owner/repo>"
                ))
            })?;
        let revision = match opts.revision.as_deref() {
            Some(rev) => validate_revision(rev)?,
            None => entry.revision.clone(),
        };
        let file = match opts.file.as_deref() {
            Some(f) => validate_hf_file(f)?,
            None => entry.file.clone(),
        };
        let alias = match opts.name.as_deref() {
            Some(n) => validate_custom_name(n)?,
            None => entry.id.clone(),
        };
        let pinned_sha = if opts.file.is_none() && revision == entry.revision {
            entry.sha256.clone()
        } else {
            None
        };
        return Ok((
            alias,
            entry.repo.clone(),
            file,
            revision,
            pinned_sha,
            Some(entry),
        ));
    }

    let raw_repo = opts.repo.as_deref().ok_or_else(|| {
        NauticalError::InvalidArgs(
            "usage: nautical-model pull <catalog-id> | --repo <owner/repo> [--file <path.gguf>]"
                .into(),
        )
    })?;
    let repo = validate_repo(raw_repo)?;
    let revision = match opts.revision.as_deref() {
        Some(rev) => validate_revision(rev)?,
        None => "main".into(),
    };
    let file = match opts.file.as_deref() {
        Some(f) => validate_hf_file(f)?,
        None => {
            let api_url = build_hf_api_url(&repo, &revision);
            let meta = run_curl_to_stdout(curl, &api_url, token)?;
            let siblings = parse_siblings_json(&meta)?;
            select_gguf_from_siblings(&repo, &siblings)?
        }
    };
    let alias = match opts.name.as_deref() {
        Some(n) => validate_custom_name(n)?,
        None => default_alias_for(&repo, &file)?,
    };
    Ok((alias, repo, file, revision, None, None))
}

fn ensure_private_dir(dir: &Path) -> Result<()> {
    fs::create_dir_all(dir).map_err(|e| {
        NauticalError::io(
            format!("failed to create directory '{}'", dir.display()),
            e,
        )
    })?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(dir, fs::Permissions::from_mode(0o700)).map_err(|e| {
            NauticalError::io(
                format!("failed to set permissions on '{}'", dir.display()),
                e,
            )
        })?;
    }
    Ok(())
}

fn write_sidecar(dest: &Path, entry: &CatalogEntry, revision: &str) -> Result<()> {
    let sidecar = PathBuf::from(format!("{}.nautical-model.json", dest.display()));
    let payload = json!({
        "display_name": entry.name,
        "base_model": entry.base_model,
        "fine_tuned": entry.fine_tuned,
        "source": format!("hf:{}/{}:{}", entry.repo, entry.file, revision),
        "version": revision,
    });
    fs::write(&sidecar, serde_json::to_vec_pretty(&payload).unwrap_or_default()).map_err(|e| {
        NauticalError::io(
            format!("failed to write sidecar metadata '{}'", sidecar.display()),
            e,
        )
    })
}

pub fn pull_from_huggingface(
    opts: &PullOptions,
    paths: &RuntimePaths,
    token: Option<&str>,
) -> Result<PulledModel> {
    let curl = curl_executable(paths)?;
    let catalog = load_catalog(paths)?;
    let env_token = std::env::var("HF_TOKEN").ok().filter(|s| !s.trim().is_empty());
    let effective_token = token.or(env_token.as_deref());

    let (alias, repo, file, revision, pinned_sha, catalog_meta) =
        resolved_source(opts, &catalog, &curl, effective_token)?;

    let user_dir = paths.user_model_dir();
    ensure_private_dir(&user_dir)?;

    let dest = user_dir.join(format!("{alias}.gguf"));
    let part = user_dir.join(format!("{alias}.gguf.part"));
    let url = build_hf_download_url(&repo, &revision, &file);

    run_curl_to_file(&curl, &url, effective_token, &part)?;

    let inspection = match inspect_gguf_file(&part) {
        Ok(info) => info,
        Err(e) => {
            let _ = fs::remove_file(&part);
            return Err(e);
        }
    };

    let (checksums, total_bytes) = if opts.no_checksum && pinned_sha.is_none() {
        (BTreeMap::new(), inspection.total_bytes)
    } else {
        compute_model_checksums(&part)?
    };

    if let Some(expected) = pinned_sha.as_deref() {
        let actual = checksums
            .values()
            .next()
            .map(String::as_str)
            .unwrap_or_default();
        if actual != expected {
            let _ = fs::remove_file(&part);
            return Err(NauticalError::ChecksumMismatch {
                file: format!("{repo}/{file}"),
                expected: expected.to_owned(),
                actual: actual.to_owned(),
            });
        }
    }

    fs::rename(&part, &dest).map_err(|e| {
        NauticalError::io(
            format!("failed to finalize downloaded model '{}'", dest.display()),
            e,
        )
    })?;

    if let Some(entry) = catalog_meta.as_ref() {
        write_sidecar(&dest, entry, &revision)?;
    }

    let canonical = fs::canonicalize(&dest).map_err(|e| {
        NauticalError::io(
            format!("failed to canonicalize '{}'", dest.display()),
            e,
        )
    })?;
    let final_checksums = if checksums.is_empty() {
        BTreeMap::new()
    } else {
        let mut map = BTreeMap::new();
        if let Some(fname) = canonical.file_name().and_then(|n| n.to_str()) {
            if let Some(digest) = checksums.values().next() {
                map.insert(fname.to_owned(), digest.clone());
            }
        }
        map
    };

    let mut cfg = UserConfig::load(paths)?;
    let updated = cfg.custom_models.contains_key(&alias);
    let set_as_default = opts.set_default || cfg.active_custom.is_none();
    cfg.custom_models.insert(
        alias.clone(),
        CustomModelEntry {
            name: alias.clone(),
            path: canonical.clone(),
            format: ModelFormat::Gguf,
            architecture: inspection.architecture,
            quantization: inspection.quantization,
            gpu_only: false,
            max_position_embeddings: inspection.max_position_embeddings,
            imported_at_epoch: now_epoch_secs(),
            total_bytes,
            checksums: final_checksums.clone(),
            source_repo: Some(repo.clone()),
            source_file: Some(file.clone()),
            source_revision: Some(revision.clone()),
        },
    );
    if set_as_default {
        cfg.active_custom = Some(alias.clone());
    }
    cfg.save(paths)?;

    Ok(PulledModel {
        alias,
        path: canonical,
        repo,
        file,
        revision,
        total_bytes,
        checksums: final_checksums,
        default_custom: set_as_default,
        updated,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_single_gguf_and_lists_multiple_candidates() {
        let single = vec![
            "README.md".into(),
            "gguf/full-q6_k.gguf".into(),
            "mmproj-model-f16.gguf".into(),
        ];
        assert_eq!(
            select_gguf_from_siblings("HishMish/nautical-full-7b", &single).unwrap(),
            "gguf/full-q6_k.gguf"
        );

        let multi = vec!["q4_k_m.gguf".into(), "q8_0.gguf".into()];
        let err = select_gguf_from_siblings("org/multi", &multi)
            .unwrap_err()
            .to_string();
        assert!(err.contains("multiple .gguf files") && err.contains("q4_k_m.gguf"));

        let none = vec!["README.md".into(), "model.safetensors".into()];
        assert!(select_gguf_from_siblings("org/hf-only", &none).is_err());
    }

    #[test]
    fn formats_https_curl_config_and_rejects_control_chars() {
        let cfg = format_curl_config(
            "https://huggingface.co/HishMish/nautical-light-3b/resolve/main/gguf/light-q8_0.gguf",
            Some("hf_test123"),
        )
        .unwrap();
        assert!(cfg.contains("url = \"https://huggingface.co/"));
        assert!(cfg.contains("header = \"Authorization: Bearer hf_test123\""));

        assert!(format_curl_config("http://huggingface.co/a/b", None).is_err());
        assert!(format_curl_config("https://example.com/a/b", None).is_err());
        assert!(sanitize_token("bad\"token").is_err());
        assert!(sanitize_token("bad\ntoken").is_err());
    }
}
