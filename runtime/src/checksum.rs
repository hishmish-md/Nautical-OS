use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{BufReader, Read};
use std::path::{Component, Path};

use crate::error::{NauticalError, Result};

/// Pure Rust FIPS 180-4 SHA-256 implementation (zero external crypto dependencies).
#[derive(Clone)]
pub struct Sha256 {
    state: [u32; 8],
    buffer: [u8; 64],
    buffer_len: usize,
    total_bits: u64,
}

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

impl Default for Sha256 {
    fn default() -> Self {
        Self::new()
    }
}

impl Sha256 {
    pub fn new() -> Self {
        Self {
            state: [
                0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
                0x5be0cd19,
            ],
            buffer: [0u8; 64],
            buffer_len: 0,
            total_bits: 0,
        }
    }

    pub fn update(&mut self, mut data: &[u8]) {
        self.total_bits = self.total_bits.wrapping_add((data.len() as u64).wrapping_mul(8));

        if self.buffer_len > 0 {
            let need = 64 - self.buffer_len;
            if data.len() < need {
                self.buffer[self.buffer_len..self.buffer_len + data.len()].copy_from_slice(data);
                self.buffer_len += data.len();
                return;
            }
            self.buffer[self.buffer_len..64].copy_from_slice(&data[..need]);
            let block = self.buffer;
            self.compress(&block);
            self.buffer_len = 0;
            data = &data[need..];
        }

        while data.len() >= 64 {
            let mut block = [0u8; 64];
            block.copy_from_slice(&data[..64]);
            self.compress(&block);
            data = &data[64..];
        }

        if !data.is_empty() {
            self.buffer[..data.len()].copy_from_slice(data);
            self.buffer_len = data.len();
        }
    }

    pub fn finalize(mut self) -> [u8; 32] {
        let total_bits = self.total_bits;
        self.buffer[self.buffer_len] = 0x80;
        self.buffer_len += 1;

        if self.buffer_len > 56 {
            self.buffer[self.buffer_len..64].fill(0);
            let block = self.buffer;
            self.compress(&block);
            self.buffer_len = 0;
        }

        self.buffer[self.buffer_len..56].fill(0);
        self.buffer[56..64].copy_from_slice(&total_bits.to_be_bytes());
        let block = self.buffer;
        self.compress(&block);

        let mut out = [0u8; 32];
        for (i, word) in self.state.iter().enumerate() {
            out[i * 4..(i + 1) * 4].copy_from_slice(&word.to_be_bytes());
        }
        out
    }

    pub fn finalize_hex(self) -> String {
        let digest = self.finalize();
        let mut s = String::with_capacity(64);
        for b in digest {
            use std::fmt::Write;
            let _ = write!(&mut s, "{b:02x}");
        }
        s
    }

    fn compress(&mut self, block: &[u8; 64]) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([
                block[i * 4],
                block[i * 4 + 1],
                block[i * 4 + 2],
                block[i * 4 + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }

        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = self.state;

        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let temp1 = h
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let temp2 = s0.wrapping_add(maj);

            h = g;
            g = f;
            f = e;
            e = d.wrapping_add(temp1);
            d = c;
            c = b;
            b = a;
            a = temp1.wrapping_add(temp2);
        }

        self.state[0] = self.state[0].wrapping_add(a);
        self.state[1] = self.state[1].wrapping_add(b);
        self.state[2] = self.state[2].wrapping_add(c);
        self.state[3] = self.state[3].wrapping_add(d);
        self.state[4] = self.state[4].wrapping_add(e);
        self.state[5] = self.state[5].wrapping_add(f);
        self.state[6] = self.state[6].wrapping_add(g);
        self.state[7] = self.state[7].wrapping_add(h);
    }
}

pub fn sha256_bytes(data: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(data);
    hasher.finalize_hex()
}

pub fn sha256_file(path: &Path) -> Result<String> {
    let file = File::open(path)
        .map_err(|e| NauticalError::io(format!("failed to open '{}' for hashing", path.display()), e))?;
    let mut reader = BufReader::with_capacity(64 * 1024, file);
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = reader.read(&mut buf).map_err(|e| {
            NauticalError::io(format!("failed to read '{}' for hashing", path.display()), e)
        })?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hasher.finalize_hex())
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
        let digest = parts
            .next()
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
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
            format!("failed to read checksum manifest '{}'", manifest_path.display()),
            e,
        )
    })?;
    let expected = parse_sha256sums(&content)?;
    verify_checksum_map(dir, &expected)?;
    Ok(Some(expected.len()))
}

/// Verifies an optional sibling `<file>.sha256` manifest for a standalone `.gguf` file.
pub fn verify_gguf_sidecar(gguf_path: &Path) -> Result<Option<usize>> {
    let mut sidecar = Path::new(&format!("{}.sha256", gguf_path.display())).to_path_buf();
    let name = gguf_path.file_name().and_then(|s| s.to_str()).unwrap_or_default();
    if !sidecar.is_file() && matches!(name, "light.gguf" | "full.gguf") {
        // Signed media permits exactly one directory plus one GGUF per profile.
        sidecar = gguf_path.with_extension("").join("nautical-gguf.sha256");
    }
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
