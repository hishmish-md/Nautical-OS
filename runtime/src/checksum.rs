use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{BufReader, Read};
use std::path::{Component, Path};

use crate::error::{NauticalError, Result};

use sha2::{Digest, Sha256};

pub fn sha256_bytes(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}

/// Identify a particular Linux file, including replacements with preserved mtime.
#[cfg(unix)]
fn file_stamp(path: &Path) -> Option<String> {
    use std::os::unix::fs::MetadataExt;
    let md = fs::symlink_metadata(path).ok()?;
    md.is_file().then(|| {
        format!(
            "{}:{}:{}:{}:{}:{}:{}",
            md.dev(),
            md.ino(),
            md.len(),
            md.mtime(),
            md.mtime_nsec(),
            md.ctime(),
            md.ctime_nsec()
        )
    })
}

#[cfg(not(unix))]
fn file_stamp(_: &Path) -> Option<String> {
    None
}

/// Cache only single-file verifications. A changed digest or manifest also
/// invalidates the record. Missing metadata always triggers a fresh check.
pub fn verification_stamp(
    path: &Path,
    checksums: Option<&BTreeMap<String, String>>,
) -> Option<String> {
    let stamp = file_stamp(path)?;
    let expected = match checksums {
        Some(map) if map.len() == 1 => map.get(path.file_name()?.to_str()?)?.clone(),
        Some(_) => return None,
        None => file_stamp(&sidecar_path(path))?,
    };
    Some(format!("{stamp}:{expected}"))
}

pub fn sha256_file(path: &Path) -> Result<String> {
    let file = File::open(path).map_err(|e| {
        NauticalError::io(
            format!("failed to open '{}' for hashing", path.display()),
            e,
        )
    })?;
    let mut reader = BufReader::with_capacity(64 * 1024, file);
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = reader.read(&mut buf).map_err(|e| {
            NauticalError::io(
                format!("failed to read '{}' for hashing", path.display()),
                e,
            )
        })?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(format!("{:x}", hasher.finalize()))
}

/// Parses a standard `SHA256SUMS` file (`<64-hex>  <relative_path>` or `<64-hex> *<relative_path>`).
pub fn parse_sha256sums(content: &str) -> Result<BTreeMap<String, String>> {
    let mut map = BTreeMap::new();
    for (idx, raw_line) in content.lines().enumerate() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let line_no = idx + 1;
        let mut parts = line.splitn(2, char::is_whitespace);
        let digest = parts.next().unwrap_or("").trim().to_ascii_lowercase();
        let rest = parts.next().unwrap_or("").trim();
        let rel_path = rest.strip_prefix('*').unwrap_or(rest).trim();

        if digest.len() != 64 || !digest.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err(NauticalError::ChecksumError(format!(
                "invalid SHA-256 digest on line {line_no}"
            )));
        }
        if rel_path.is_empty() {
            return Err(NauticalError::ChecksumError(format!(
                "missing filename on line {line_no}"
            )));
        }
        validate_relative_manifest_path(rel_path)?;
        map.insert(rel_path.to_string(), digest);
    }
    Ok(map)
}

fn validate_relative_manifest_path(rel: &str) -> Result<()> {
    let p = Path::new(rel);
    if p.is_absolute() {
        return Err(NauticalError::SecurityViolation(format!(
            "checksum manifest contains absolute path '{rel}'"
        )));
    }
    for comp in p.components() {
        match comp {
            Component::Normal(_) | Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err(NauticalError::SecurityViolation(format!(
                    "checksum manifest contains disallowed path traversal '{rel}'"
                )));
            }
        }
    }
    Ok(())
}

/// Verifies `SHA256SUMS` inside a model directory if present.
/// Returns `Ok(Some(count))` when verified, `Ok(None)` when no manifest exists.
pub fn verify_directory_manifest(dir: &Path) -> Result<Option<usize>> {
    let manifest_path = ["SHA256SUMS", "manifest.sha256"]
        .iter()
        .map(|name| dir.join(name))
        .find(|p| p.is_file());

    let Some(manifest_path) = manifest_path else {
        return Ok(None);
    };

    let content = fs::read_to_string(&manifest_path).map_err(|e| {
        NauticalError::io(
            format!(
                "failed to read checksum manifest '{}'",
                manifest_path.display()
            ),
            e,
        )
    })?;
    let expected = parse_sha256sums(&content)?;
    verify_checksum_map(dir, &expected)?;
    Ok(Some(expected.len()))
}

fn sidecar_path(gguf_path: &Path) -> std::path::PathBuf {
    let mut sidecar = Path::new(&format!("{}.sha256", gguf_path.display())).to_path_buf();
    let name = gguf_path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or_default();
    if !sidecar.is_file() && matches!(name, "light.gguf" | "full.gguf") {
        // Signed media permits exactly one directory plus one GGUF per profile.
        sidecar = gguf_path.with_extension("").join("nautical-gguf.sha256");
    }
    sidecar
}

/// Verifies an optional sibling checksum manifest for a standalone GGUF.
pub fn verify_gguf_sidecar(gguf_path: &Path) -> Result<Option<usize>> {
    let sidecar = sidecar_path(gguf_path);
    let name = gguf_path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or_default();
    if !sidecar.is_file() {
        return Ok(None);
    }
    let content = fs::read_to_string(&sidecar).map_err(|e| {
        NauticalError::io(
            format!("failed to read checksum sidecar '{}'", sidecar.display()),
            e,
        )
    })?;
    let expected = parse_sha256sums(&content)?;
    if expected.len() != 1 || !expected.contains_key(name) {
        return Err(NauticalError::ChecksumError(
            "the GGUF checksum must identify exactly the selected model".into(),
        ));
    }
    let parent = gguf_path.parent().unwrap_or_else(|| Path::new("."));
    verify_checksum_map(parent, &expected)?;
    Ok(Some(expected.len()))
}

/// Verifies a map of `relative_path -> expected_sha256` rooted at `base_dir`.
pub fn verify_checksum_map(base_dir: &Path, expected: &BTreeMap<String, String>) -> Result<()> {
    for (rel, expected_hex) in expected {
        validate_relative_manifest_path(rel)?;
        let target = base_dir.join(rel);
        if !target.is_file() {
            return Err(NauticalError::ChecksumError(format!(
                "expected file '{}' is missing",
                target.display()
            )));
        }
        let actual = sha256_file(&target)?;
        if actual != expected_hex.to_ascii_lowercase() {
            return Err(NauticalError::ChecksumMismatch {
                file: rel.clone(),
                expected: expected_hex.clone(),
                actual,
            });
        }
    }
    Ok(())
}

/// Computes SHA-256 checksums for all payload files in an HF directory or a single GGUF file.
/// Returns `(checksum_map, total_bytes)`.
pub fn compute_model_checksums(path: &Path) -> Result<(BTreeMap<String, String>, u64)> {
    let mut map = BTreeMap::new();
    let mut total_bytes = 0u64;

    if path.is_file() {
        let name = path
            .file_name()
            .and_then(|n| n.to_str())
            .ok_or_else(|| NauticalError::PathValidation {
                path: path.to_path_buf(),
                reason: "non-UTF8 filename".into(),
            })?
            .to_string();
        let meta = fs::metadata(path)
            .map_err(|e| NauticalError::io(format!("failed to stat '{}'", path.display()), e))?;
        total_bytes += meta.len();
        let digest = sha256_file(path)?;
        map.insert(name, digest);
        return Ok((map, total_bytes));
    }

    let entries = fs::read_dir(path)
        .map_err(|e| NauticalError::io(format!("failed to read dir '{}'", path.display()), e))?;

    let mut files = Vec::new();
    for entry in entries {
        let entry = entry.map_err(|e| {
            NauticalError::io(format!("failed to read entry in '{}'", path.display()), e)
        })?;
        let p = entry.path();
        if p.is_file() {
            if let Some(name) = p.file_name().and_then(|n| n.to_str()) {
                if name == "SHA256SUMS" || name == "manifest.sha256" {
                    continue;
                }
                files.push((name.to_string(), p));
            }
        }
    }
    files.sort_by(|a, b| a.0.cmp(&b.0));

    for (name, p) in files {
        let meta = fs::metadata(&p)
            .map_err(|e| NauticalError::io(format!("failed to stat '{}'", p.display()), e))?;
        total_bytes = total_bytes.saturating_add(meta.len());
        let digest = sha256_file(&p)?;
        map.insert(name, digest);
    }

    Ok((map, total_bytes))
}
