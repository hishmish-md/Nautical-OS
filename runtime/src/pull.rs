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
use crate::validate::{inspect_gguf_payload, validate_custom_name};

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

// The UI cancels the model manager. Stop its download child too, so it
// cannot keep writing a partial file after the manager releases its lock.
fn curl_command(curl: &Path) -> Command {
    let mut command = Command::new(curl);
    command.env_remove("HF_TOKEN");
    #[cfg(target_os = "linux")]
    {
        use std::os::unix::process::CommandExt;
        let parent = std::process::id();
        // SAFETY: only perform Linux system calls between fork and exec.
        unsafe {
            command.pre_exec(move || {
                if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL, 0, 0, 0) != 0 {
                    return Err(std::io::Error::last_os_error());
                }
                if libc::getppid() as u32 != parent {
                    return Err(std::io::Error::from_raw_os_error(libc::ECANCELED));
                }
                Ok(())
            });
        }
    }
    command
}

// Report a useful next step without echoing curl's diagnostics, which
// can include private repository paths or temporary download URLs.
fn transfer_error(code: Option<i32>) -> NauticalError {
    let message = match code {
        Some(5..=7 | 28) => "Could not reach Hugging Face. Check your connection and retry, or continue without a model.",
        Some(18 | 52 | 55 | 56) => "The connection was interrupted. Retry the download when the connection is stable.",
        Some(22) => "Hugging Face rejected the request. Check the repository, file, revision and access permissions.",
        Some(23) => "Could not save the model. Check free disk space and write permissions in the model directory.",
        Some(35 | 60) => "Could not establish a trusted connection to Hugging Face. Check the system clock and trusted certificates.",
        Some(33) => "The server did not accept a resumed download. Check the partial file and the selected revision.",
        Some(n) => return NauticalError::Service(format!("Hugging Face transfer failed (curl error {n}).")),
        None => "The Hugging Face transfer stopped before completion.",
    };
    NauticalError::Service(message.into())
}

fn run_curl_to_stdout(curl: &Path, url: &str, token: Option<&str>) -> Result<Vec<u8>> {
    let cfg = format_curl_config(url, token)?;
    let mut child = curl_command(curl)
        .args([
            "--disable",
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
        return Err(transfer_error(out.status.code()));
    }
    Ok(out.stdout)
}

fn run_curl_to_file(
    curl: &Path,
    url: &str,
    token: Option<&str>,
    dest: &Path,
    resume_sha: Option<&str>,
) -> Result<()> {
    let cfg = format_curl_config(url, token)?;
    let mut command = curl_command(curl);
    command.args([
        "--disable",
        "--fail",
        "--silent",
        "--show-error",
        "--location",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--speed-time",
        "120",
        "--speed-limit",
        "1024",
        "--connect-timeout",
        "20",
    ]);
    if resume_sha.is_some() {
        // Identify HTTP 416 separately from credentials and other HTTP errors.
        command.args(["--continue-at", "-", "--write-out", "%{response_code}"]);
    }
    let mut child = command
        .arg("--output")
        .arg(dest)
        .args(["-K", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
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
        if let Some(expected) = resume_sha {
            // A cancellation at EOF can leave a complete, pinned payload.
            if crate::checksum::sha256_file(dest).ok().as_deref() == Some(expected) {
                return Ok(());
            }
            // A server that refuses ranges would reject every subsequent
            // retry of this partial. Retry once from byte zero, still to
            // staging and still subject to the original pinned checksum.
            if out.status.code() == Some(33)
                || (out.status.code() == Some(22) && out.stdout == b"416")
            {
                return run_curl_to_file(curl, url, token, dest, None);
            }
        }
        return Err(transfer_error(out.status.code()));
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
    let value: Value = serde_json::from_slice(bytes)
        .map_err(|e| NauticalError::Service(format!("invalid Hugging Face metadata JSON: {e}")))?;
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
        if entry.sha256.is_some() && (file != entry.file || revision != entry.revision) {
            return Err(NauticalError::InvalidArgs(
                "Use --repo with a different alias to download a different file or revision of a pinned model".into(),
            ));
        }
        let pinned_sha = if file == entry.file && revision == entry.revision {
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
    // Per-model Update replays the saved repo, file and revision. Preserve
    // the release pin and metadata even when the user chose another alias.
    let release = catalog.iter().find(|entry| {
        entry.sha256.is_some()
            && entry.repo == repo
            && entry.file == file
            && entry.revision == revision
    });
    let pin = release.and_then(|entry| entry.sha256.clone());
    Ok((alias, repo, file, revision, pin, release.cloned()))
}

// A catalog ID and a user alias can coincide. Only a previous download
// from the same source may be replaced, and only at its own managed path.
pub(crate) fn check_destination(
    cfg: &UserConfig,
    dest: &Path,
    alias: &str,
    repo: &str,
    file: &str,
) -> Result<()> {
    let registered = cfg.custom_models.get(alias);
    let occupied = match dest.symlink_metadata() {
        Ok(meta) => !meta.is_file() || registered.is_none(),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => false,
        Err(e) => return Err(NauticalError::io("cannot inspect the model destination", e)),
    };
    let unrelated = registered.is_some_and(|m| {
        m.path != dest
            || m.source_repo.as_deref() != Some(repo)
            || m.source_file.as_deref() != Some(file)
    });
    let shared = cfg
        .custom_models
        .iter()
        .any(|(other, m)| other != alias && m.path == dest);
    if occupied || unrelated || shared {
        return Err(NauticalError::InvalidArgs(format!(
            "'{alias}' is already in use by another model or file. Choose an unused local alias with --name. Existing files were kept."
        )));
    }
    Ok(())
}

pub(crate) fn ensure_private_dir(dir: &Path) -> Result<()> {
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder.recursive(true).create(dir).map_err(|e| {
        NauticalError::io(format!("failed to create directory '{}'", dir.display()), e)
    })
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
    crate::config::atomic_write(
        &sidecar,
        &serde_json::to_vec_pretty(&payload).unwrap_or_default(),
    )
}

pub fn pull_from_huggingface(
    opts: &PullOptions,
    paths: &RuntimePaths,
    token: Option<&str>,
) -> Result<PulledModel> {
    let curl = curl_executable(paths)?;
    let user_dir = paths.user_model_dir();
    ensure_private_dir(&user_dir)?;
    let user_dir = fs::canonicalize(&user_dir)
        .map_err(|e| NauticalError::io("cannot resolve managed model directory", e))?;
    if crate::validate::is_private_tmp_path(&user_dir) {
        return Err(NauticalError::SecurityViolation(
            "Move the managed model directory outside /tmp and /var/tmp (PrivateTmp=yes).".into(),
        ));
    }
    pull_with_curl(opts, paths, token, &curl, &user_dir)
}

fn pull_with_curl(
    opts: &PullOptions,
    paths: &RuntimePaths,
    token: Option<&str>,
    curl: &Path,
    user_dir: &Path,
) -> Result<PulledModel> {
    let catalog = load_catalog(paths)?;
    let env_token = std::env::var("HF_TOKEN")
        .ok()
        .filter(|s| !s.trim().is_empty());
    let effective_token = token.or(env_token.as_deref());

    let (alias, repo, file, revision, pinned_sha, catalog_meta) =
        resolved_source(opts, &catalog, curl, effective_token)?;

    ensure_private_dir(user_dir)?;

    let dest = user_dir.join(format!("{alias}.gguf"));
    let part = user_dir.join(format!("{alias}.gguf.part"));
    let url = build_hf_download_url(&repo, &revision, &file);

    // Keep concurrent downloads from interleaving data or replacing a sibling
    // profile's configuration. The OS releases the lock after cancellation.
    let transfer = fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(user_dir.join(".download.lock"))
        .map_err(|e| NauticalError::io("cannot open the download lock", e))?;
    transfer.try_lock().map_err(|_| NauticalError::Service(
        "A model download is already in progress. Wait for it to finish before starting another.".into()
    ))?;
    check_destination(&UserConfig::load(paths)?, &dest, &alias, &repo, &file)?;
    if let Ok(meta) = part.symlink_metadata() {
        #[cfg(unix)]
        let linked = std::os::unix::fs::MetadataExt::nlink(&meta) != 1;
        #[cfg(not(unix))]
        let linked = false;
        if !meta.is_file() || linked {
            return Err(NauticalError::SecurityViolation(
                "invalid partial download path".into(),
            ));
        }
    }
    // A custom mutable URL without a pinned hash can change between
    // attempts. Never splice a previous partial download onto such a file.
    let resume_sha = pinned_sha.as_deref().filter(|_| part.is_file());
    run_curl_to_file(curl, &url, effective_token, &part, resume_sha)?;

    let inspection = match inspect_gguf_payload(&part) {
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

    // A local import or a new alias may have appeared during a long pull.
    let mut cfg = UserConfig::load(paths)?;
    check_destination(&cfg, &dest, &alias, &repo, &file)?;
    fs::rename(&part, &dest).map_err(|e| {
        NauticalError::io(
            format!("failed to finalize downloaded model '{}'", dest.display()),
            e,
        )
    })?;

    if let Some(entry) = catalog_meta.as_ref() {
        write_sidecar(&dest, entry, &revision)?;
    } else {
        // An explicit --repo pull can replace the payload of an old catalog
        // alias. Its previous model identity no longer describes these bytes.
        let sidecar = dest.with_extension("gguf.nautical-model.json");
        if let Err(e) = fs::remove_file(sidecar) {
            if e.kind() != std::io::ErrorKind::NotFound {
                return Err(NauticalError::io("cannot clear stale model metadata", e));
            }
        }
    }

    let canonical = fs::canonicalize(&dest).map_err(|e| {
        NauticalError::io(format!("failed to canonicalize '{}'", dest.display()), e)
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
            verification_stamp: crate::checksum::verification_stamp(
                &canonical,
                Some(&final_checksums),
            ),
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
    fn transfer_failures_offer_specific_recovery_steps() {
        for code in [5, 6, 7, 28] {
            assert!(transfer_error(Some(code))
                .to_string()
                .contains("continue without a model"));
        }
        assert!(transfer_error(Some(22))
            .to_string()
            .contains("access permissions"));
        assert!(transfer_error(Some(23)).to_string().contains("disk space"));
        assert!(transfer_error(Some(60))
            .to_string()
            .contains("trusted certificates"));
        assert!(transfer_error(Some(82))
            .to_string()
            .contains("curl error 82"));
    }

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

    #[cfg(unix)]
    #[test]
    fn pull_validates_gguf_part_then_renames_and_registers() {
        use std::os::unix::fs::PermissionsExt;
        use std::time::{SystemTime, UNIX_EPOCH};

        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tmp =
            std::env::temp_dir().join(format!("nautical-pull-test-{}-{nanos}", std::process::id()));
        let user_dir = tmp.join("models");
        let sys_catalog = tmp.join("model-catalog.toml");
        fs::create_dir_all(&tmp).unwrap();

        let mut payload = Vec::new();
        payload.extend_from_slice(b"GGUF");
        payload.extend_from_slice(&3u32.to_le_bytes());
        payload.extend_from_slice(&0u64.to_le_bytes());
        payload.extend_from_slice(&0u64.to_le_bytes());
        payload.extend_from_slice(b"TESTDATA");
        let payload_src = tmp.join("fixture.bin");
        fs::write(&payload_src, &payload).unwrap();

        let mock_curl = tmp.join("mock-curl.sh");
        fs::write(
            &mock_curl,
            r#"#!/bin/sh
set -eu
root=$(dirname "$0")
resume=no
while [ $# -gt 0 ]; do
  case "$1" in
    --output) out=$2; shift ;;
    --continue-at) resume=yes ;;
  esac
  shift
done
cat >/dev/null
echo "$resume" >> "$root/attempts"
if [ "$resume" = yes ]; then
  case "$(cat "$root/response")" in
    33) exit 33 ;;
    416|403) cat "$root/response"; exit 22 ;;
  esac
fi
cp "$root/fixture.bin" "$out"
"#,
        )
        .unwrap();
        fs::set_permissions(&mock_curl, fs::Permissions::from_mode(0o755)).unwrap();

        fs::write(
            &sys_catalog,
            r#"
[[models]]
id = "nautical-light-3b"
name = "Nautical Light 3B"
repo = "HishMish/nautical-light-3b"
file = "gguf/light-q8_0.gguf"
revision = "main"
"#,
        )
        .unwrap();

        let paths = RuntimePaths {
            model_dir: tmp.join("sys-models"),
            gpu_vllm_bin: tmp.join("no-gpu"),
            cpu_vllm_bin: tmp.join("no-cpu"),
            llama_server_bin: tmp.join("no-llama"),
            system_config_path: tmp.join("sys.toml"),
            user_config_path: tmp.join("user.toml"),
            state_path: tmp.join("state.toml"),
            port: 18787,
        };
        let opts = PullOptions {
            catalog_id: None,
            repo: Some("HishMish/nautical-light-3b".into()),
            file: Some("gguf/light-q8_0.gguf".into()),
            name: Some("nautical-light-3b".into()),
            revision: Some("main".into()),
            set_default: true,
            no_checksum: false,
            token_stdin: false,
        };

        let pulled = pull_with_curl(&opts, &paths, None, &mock_curl, &user_dir)
            .expect("pull should validate .gguf.part, rename to .gguf, and register");
        let final_path = user_dir.join("nautical-light-3b.gguf");
        let part_path = user_dir.join("nautical-light-3b.gguf.part");
        assert!(final_path.is_file());
        assert!(!part_path.exists());
        assert_eq!(pulled.path, fs::canonicalize(&final_path).unwrap());
        assert!(pulled.default_custom);
        assert_eq!(pulled.checksums.len(), 1);
        assert!(pulled.checksums.contains_key("nautical-light-3b.gguf"));

        let cfg = UserConfig::load(&paths).unwrap();
        assert_eq!(cfg.active_custom.as_deref(), Some("nautical-light-3b"));
        assert!(cfg.custom_models.contains_key("nautical-light-3b"));

        let entry = &cfg.custom_models["nautical-light-3b"];
        assert!(entry.verification_stamp.is_some());
        let catalog = fs::read_to_string(&sys_catalog).unwrap();
        let pinned = PullOptions {
            catalog_id: Some(entry.name.clone()),
            repo: None,
            file: None,
            revision: None,
            no_checksum: true,
            ..opts.clone()
        };
        fs::write(
            &sys_catalog,
            format!("{catalog}sha256 = \"{}\"\n", "0".repeat(64)),
        )
        .unwrap();
        let result = pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir);
        assert!(matches!(
            result,
            Err(NauticalError::ChecksumMismatch { .. })
        ));
        assert_eq!(fs::read(&final_path).unwrap(), payload);
        assert!(!part_path.exists());
        fs::write(
            &sys_catalog,
            format!(
                "{catalog}sha256 = \"{}\"\n",
                crate::checksum::sha256_bytes(&payload)
            ),
        )
        .unwrap();
        let sidecar = user_dir.join("nautical-light-3b.gguf.nautical-model.json");
        let preserved = tmp.join("untouched.txt");
        fs::write(&preserved, "unchanged").unwrap();
        std::os::unix::fs::symlink(&preserved, &sidecar).unwrap();
        let verified = pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir).unwrap();
        assert_eq!(fs::read_to_string(&preserved).unwrap(), "unchanged");
        assert!(!sidecar.is_symlink());
        assert_eq!(verified.checksums.len(), 1);

        let response = tmp.join("response");
        let attempts = tmp.join("attempts");
        for code in ["33", "416"] {
            fs::write(&response, code).unwrap();
            fs::write(&attempts, "").unwrap();
            fs::write(&part_path, &payload[..10]).unwrap();
            pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir).unwrap();
            assert_eq!(fs::read_to_string(&attempts).unwrap(), "yes\nno\n");
            assert_eq!(fs::read(&final_path).unwrap(), payload);
            assert!(!part_path.exists());
        }
        // A complete pinned file can finish without a second download.
        fs::write(&attempts, "").unwrap();
        fs::write(&part_path, &payload).unwrap();
        pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir).unwrap();
        assert_eq!(fs::read_to_string(&attempts).unwrap(), "yes\n");
        // A permission failure preserves the partial and the prior install.
        fs::write(&response, "403").unwrap();
        fs::write(&attempts, "").unwrap();
        fs::write(&part_path, &payload[..10]).unwrap();
        assert!(pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir).is_err());
        assert_eq!(fs::read_to_string(&attempts).unwrap(), "yes\n");
        assert_eq!(fs::read(&part_path).unwrap(), payload[..10]);
        assert_eq!(fs::read(&final_path).unwrap(), payload);
        assert!(sidecar.exists());
        // Never replace another repository's model under the same alias.
        let replacement = PullOptions {
            repo: Some("test/other".into()),
            ..opts.clone()
        };
        fs::write(&payload_src, [&payload[..], b"more"].concat()).unwrap();
        assert!(pull_with_curl(&replacement, &paths, None, &mock_curl, &user_dir).is_err());
        assert_eq!(fs::read_to_string(&attempts).unwrap(), "yes\n");
        assert_eq!(fs::read(&final_path).unwrap(), payload);
        // The desktop's per-model Update uses --repo with the exact saved
        // revision. It must enforce the pin and keep the original metadata.
        let update = pull_with_curl(&opts, &paths, None, &mock_curl, &user_dir);
        assert!(update.is_err()); // 403 on the staged partial
        fs::remove_file(&part_path).unwrap();
        let update = pull_with_curl(&opts, &paths, None, &mock_curl, &user_dir);
        assert!(matches!(
            update,
            Err(NauticalError::ChecksumMismatch { .. })
        ));
        assert_eq!(fs::read(&final_path).unwrap(), payload);
        assert!(sidecar.exists());
        // A deliberate change of revision starts fresh and drops old labels.
        let revised = PullOptions {
            revision: Some("newer".into()),
            ..opts.clone()
        };
        fs::write(&attempts, "").unwrap();
        fs::write(&part_path, &payload[..10]).unwrap();
        pull_with_curl(&revised, &paths, None, &mock_curl, &user_dir).unwrap();
        assert_eq!(fs::read_to_string(&attempts).unwrap(), "no\n");
        assert!(!sidecar.exists());
        fs::write(&payload_src, &payload).unwrap();
        pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir).unwrap();

        let lock = fs::File::open(user_dir.join(".download.lock")).unwrap();
        lock.try_lock().unwrap();
        let err = pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir).unwrap_err();
        assert!(err.to_string().contains("already in progress"));
        drop(lock);
        std::os::unix::fs::symlink(&final_path, &part_path).unwrap();
        assert!(pull_with_curl(&pinned, &paths, None, &mock_curl, &user_dir).is_err());
        assert_eq!(fs::read(&final_path).unwrap(), payload);
        fs::remove_file(&part_path).unwrap();

        // Negative case: invalid GGUF magic must still reject and remove .gguf.part.
        fs::write(&payload_src, b"NOT-A-GGUF-PAYLOAD-0123456789").unwrap();
        let bad_opts = PullOptions {
            name: Some("bad-model".into()),
            ..opts
        };
        let err = pull_with_curl(&bad_opts, &paths, None, &mock_curl, &user_dir).unwrap_err();
        assert!(err.to_string().contains("invalid GGUF magic header"));
        assert!(!user_dir.join("bad-model.gguf.part").exists());
        assert!(!user_dir.join("bad-model.gguf").exists());

        let _ = fs::remove_dir_all(&tmp);
    }
}
