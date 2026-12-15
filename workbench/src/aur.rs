use std::env;
use std::io::{self, IsTerminal, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::json;

mod baseline;
mod storage;
pub use baseline::{diff_pkg, save_review};

const SOURCE: &str = "https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=";
const MAX_LINES: usize = 16_384;
pub const MAX_PKGBUILD_BYTES: usize = 256 * 1024; // 256 KiB hard cap
pub const CURL_CONNECT_TIMEOUT_SECS: &str = "10";
pub const CURL_MAX_TIME_SECS: &str = "20";

#[derive(Debug, Clone)]
pub struct AurContext {
    pub is_root: bool,
    pub is_local_tty: bool,
    pub state_file: PathBuf,
}

impl AurContext {
    pub fn detect() -> Self {
        // Never use an opt-in marker from an untrusted project working directory.
        Self {
            is_root: detect_is_root(),
            is_local_tty: detect_is_local_tty(),
            state_file: state_file_path().unwrap_or_default(),
        }
    }

    fn require_local_user(&self) -> Result<(), String> {
        if self.is_root || !self.is_local_tty {
            return Err("BLOCKED. Use a local TTY as a regular user. Root, pipes and SSH sessions cannot review AUR recipes.".into());
        }
        Ok(())
    }

    fn request_url(&self, pkg: &str, one_shot: bool) -> Result<String, String> {
        self.require_local_user()?;
        if !one_shot && !is_opted_in_at(&self.state_file) {
            return Err("BLOCKED. Add `--opt-in` for one request or enable `nautical-workbench aur opt-in`.".into());
        }
        build_pkgbuild_url(pkg)
    }
}

#[cfg(unix)]
fn effective_uid() -> u32 {
    extern "C" {
        fn geteuid() -> u32;
    }
    // SAFETY: POSIX geteuid has no arguments or side effects.
    unsafe { geteuid() }
}

#[cfg(unix)]
fn detect_is_root() -> bool {
    effective_uid() == 0
}

#[cfg(not(unix))]
fn detect_is_root() -> bool {
    false
}

fn detect_is_local_tty() -> bool {
    let interactive = io::stdin().is_terminal() && io::stdout().is_terminal();
    let is_ssh = env::var_os("SSH_CONNECTION").is_some()
        || env::var_os("SSH_CLIENT").is_some()
        || env::var_os("SSH_TTY").is_some();
    interactive && !is_ssh
}

pub fn state_file_path() -> Result<PathBuf, String> {
    let root = env::var_os("XDG_CONFIG_HOME")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .or_else(|| {
            env::var_os("HOME")
                .filter(|v| !v.is_empty())
                .map(|p| PathBuf::from(p).join(".config"))
        })
        .or_else(|| {
            env::var_os("APPDATA")
                .filter(|_| cfg!(windows))
                .map(PathBuf::from)
        })
        .filter(|p| {
            p.is_absolute() && !p.components().any(|c| c == std::path::Component::ParentDir)
        })
        .ok_or("Choose an absolute XDG_CONFIG_HOME or HOME directory for AUR settings.")?;
    Ok(root.join("nautical-workbench").join("aur-opt-in"))
}

pub(super) fn display_path(path: &Path) -> String {
    if path.as_os_str().is_empty() {
        return "unavailable".into();
    }
    path.to_string_lossy().escape_default().to_string()
}

pub fn is_opted_in_at(path: &Path) -> bool {
    matches!(storage::read(path, false, 4096), Ok(Some(data)) if known_marker(&data))
}

const OPT_IN_PREFIX: &str = "# Nautical Workbench manual AUR opt-in state\nopted_in=true\nacknowledged_untrusted_code=true\ntimestamp_unix=";

fn known_marker(data: &[u8]) -> bool {
    std::str::from_utf8(data)
        .ok()
        .and_then(|s| s.strip_prefix(OPT_IN_PREFIX))
        .and_then(|s| s.strip_suffix('\n'))
        .is_some_and(|s| s.parse::<u64>().is_ok())
}

pub fn opt_in(ctx: &AurContext) -> Result<String, String> {
    ctx.require_local_user()?;
    if is_opted_in_at(&ctx.state_file) {
        return Ok("AUR review is already enabled for this account.\n".into());
    }
    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let payload = format!("{OPT_IN_PREFIX}{ts}\n");
    storage::publish(&ctx.state_file, false, payload.as_bytes())?;
    Ok(format!(
        "Recorded manual AUR opt-in at {}.\nCommunity PKGBUILDs are untrusted code. Only review and diff fetch text. Neither executes it.\n",
        display_path(&ctx.state_file)
    ))
}

pub fn opt_out(ctx: &AurContext) -> Result<String, String> {
    if storage::remove_opt_in(&ctx.state_file)? {
        Ok("AUR opt-in removed. Local review baselines remain private.\n".into())
    } else {
        Ok("AUR opt-in is already disabled.\n".into())
    }
}

pub fn render_aur_status(ctx: &AurContext, as_json: bool) -> String {
    let opted_in = is_opted_in_at(&ctx.state_file);
    if as_json {
        format!(
            "{{\n  \"opted_in\": {},\n  \"state_file\": {},\n  \"is_root\": {},\n  \"is_local_tty\": {},\n  \"review_allowed_now\": {}\n}}\n",
            opted_in,
            json::escape_str(&ctx.state_file.display().to_string()),
            ctx.is_root,
            ctx.is_local_tty,
            opted_in && !ctx.is_root && ctx.is_local_tty
        )
    } else {
        format!(
            "Nautical Workbench — AUR Review Status\n\
             ======================================\n\
             Opt-in state:   {}\n\
             State file:     {}\n\
             Privilege:      {}\n\
             Local TTY:      {}\n\
             Review allowed: {}\n",
            if opted_in {
                "enabled"
            } else {
                "disabled (default)"
            },
            display_path(&ctx.state_file),
            if ctx.is_root {
                "root (BLOCKED)"
            } else {
                "non-root (ok)"
            },
            if ctx.is_local_tty {
                "yes (ok)"
            } else {
                "no (BLOCKED)"
            },
            if opted_in && !ctx.is_root && ctx.is_local_tty {
                "yes"
            } else {
                "no"
            }
        )
    }
}

/// Strict Arch Linux / AUR package name validation.
/// - 1..=64 ASCII characters
/// - Must start with lowercase ASCII alphanumeric `[a-z0-9]`
/// - Allowed characters: `[a-z0-9@._+-]`
/// - Disallows `..` sequences and any URL/shell metacharacters
pub fn validate_package_name(name: &str) -> Result<(), String> {
    if name.is_empty()
        || name.len() > 64
        || name.contains("..")
        || !(name.as_bytes()[0].is_ascii_lowercase() || name.as_bytes()[0].is_ascii_digit())
        || !name.bytes().all(|b| {
            b.is_ascii_lowercase()
                || b.is_ascii_digit()
                || matches!(b, b'@' | b'.' | b'_' | b'+' | b'-')
        })
    {
        return Err("Invalid AUR name. Use 1–64 lowercase letters, digits or @._+-, start with a letter or digit and avoid consecutive dots.".into());
    }
    Ok(())
}

pub fn build_pkgbuild_url(name: &str) -> Result<String, String> {
    validate_package_name(name)?;
    Ok(format!("{SOURCE}{name}"))
}

/// Builds hardened `curl` arguments:
/// - `--disable` FIRST so user `~/.curlrc` / system config is never read
/// - HTTPS only, TLS 1.2+, zero redirects (`--max-redirs 0`, no `-L`)
/// - Bounded connect timeout, total time, and max filesize
pub fn build_curl_args(url: &str) -> Vec<String> {
    vec![
        "--disable".to_string(),
        "--globoff".to_string(),
        "--noproxy".to_string(),
        "*".to_string(),
        "--proto".to_string(),
        "=https".to_string(),
        "--proto-redir".to_string(),
        "=https".to_string(),
        "--max-redirs".to_string(),
        "0".to_string(),
        "--tlsv1.2".to_string(),
        "--fail".to_string(),
        "--silent".to_string(),
        "--write-out".to_string(),
        "\n%{http_code}".to_string(),
        "--connect-timeout".to_string(),
        CURL_CONNECT_TIMEOUT_SECS.to_string(),
        "--max-time".to_string(),
        CURL_MAX_TIME_SECS.to_string(),
        "--max-filesize".to_string(),
        MAX_PKGBUILD_BYTES.to_string(),
        "--".to_string(),
        url.to_string(),
    ]
}

fn fetch_pkgbuild_with_curl(url: &str) -> Result<Vec<u8>, String> {
    validate_package_name(url.strip_prefix(SOURCE).ok_or("Unknown AUR endpoint.")?)?;
    let mut child = Command::new("/usr/bin/curl")
        .args(build_curl_args(url))
        .env_clear()
        .env("LANG", "C")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "Could not start /usr/bin/curl.")?;

    // Include the 4-byte HTTP status trailer plus one byte to detect excess input.
    let mut buf = Vec::new();
    let result = child
        .stdout
        .take()
        .expect("piped stdout")
        .take((MAX_PKGBUILD_BYTES + 5) as u64)
        .read_to_end(&mut buf);
    if result.is_err() || buf.len() > MAX_PKGBUILD_BYTES + 4 {
        let _ = child.kill();
    }
    let status = child
        .wait()
        .map_err(|_| "Could not wait for the AUR request.")?;
    if result.is_err() || !status.success() {
        return Err(
            "AUR download failed. Check the package base name, connection and 256 KiB limit."
                .into(),
        );
    }
    decode_response(buf)
}

fn decode_response(mut data: Vec<u8>) -> Result<Vec<u8>, String> {
    // curl --fail alone does not reject 3xx response bodies.
    if data.len() > MAX_PKGBUILD_BYTES + 4 || !data.ends_with(b"\n200") {
        return Err(
            "AUR response rejected. Only a direct HTTP 200 response up to 256 KiB is accepted."
                .into(),
        );
    }
    data.truncate(data.len() - 4);
    Ok(data)
}

/// Preserve newline boundaries. Escape even literal backslashes so an actual
/// escape character remains distinguishable from a printed sequence such as \x1b.
pub fn sanitize_for_terminal(raw: &[u8]) -> (String, usize) {
    use std::fmt::Write;
    let text = String::from_utf8_lossy(raw);
    let mut out = String::with_capacity(text.len());
    let mut neutralized = 0;
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' | ' '..='~' => out.push(ch),
            c if c.is_ascii() => {
                let _ = write!(out, "\\x{:02x}", c as u32);
                neutralized += 1;
            }
            c => {
                let _ = write!(out, "\\u{{{:04x}}}", c as u32);
                neutralized += 1;
            }
        }
    }
    (out, neutralized)
}

struct Recipe {
    text: String,
    neutralized: usize,
}

fn retrieve<F>(url: &str, fetcher: F) -> Result<Recipe, String>
where
    F: FnOnce(&str) -> Result<Vec<u8>, String>,
{
    let data = fetcher(url)?;
    if data.len() > MAX_PKGBUILD_BYTES {
        return Err("PKGBUILD exceeds 256 KiB.".into());
    }
    let text = std::str::from_utf8(&data).map_err(|_| "Expected UTF-8 PKGBUILD text.")?;
    if text.trim().is_empty()
        || text.trim_start().starts_with('<')
        || text.contains('\0')
        || text.split_inclusive('\n').count() > MAX_LINES
    {
        return Err("Expected a nonempty text recipe with at most 16,384 lines. HTML and binary responses are refused.".into());
    }
    let (text, neutralized) = sanitize_for_terminal(&data);
    Ok(Recipe { text, neutralized })
}

/// Read-only advisory check for common high-risk shell patterns in PKGBUILDs.
/// Purely informational — never guarantees a PKGBUILD is safe.
pub fn scan_suspicious_indicators(sanitized: &str) -> Vec<String> {
    let mut notes = Vec::new();
    let lower = sanitized.to_ascii_lowercase();

    let patterns: &[(&str, &str)] = &[
        ("| sh", "pipes data directly into `sh`"),
        ("| bash", "pipes data directly into `bash`"),
        ("|sh", "pipes data directly into `sh`"),
        ("|bash", "pipes data directly into `bash`"),
        ("sudo ", "invokes `sudo` inside recipe"),
        ("chmod +s", "sets SUID/SGID permission bit"),
        ("base64 -d", "decodes embedded base64 payload"),
        ("eval ", "uses shell `eval`"),
        (
            "'skip'",
            "contains `SKIP` checksum entry (verify source integrity manually)",
        ),
        (
            "\"skip\"",
            "contains `SKIP` checksum entry (verify source integrity manually)",
        ),
        ("http://", "references plaintext `http://` URL"),
    ];

    for &(needle, desc) in patterns {
        if lower.contains(needle) {
            notes.push(desc.to_string());
        }
    }
    notes
}

pub fn review_pkg(ctx: &AurContext, pkg: &str, opt_in_flag: bool) -> Result<String, String> {
    review_with_fetcher(ctx, pkg, opt_in_flag, fetch_pkgbuild_with_curl)
}

pub fn review_with_fetcher<F>(
    ctx: &AurContext,
    pkg: &str,
    opt_in_flag: bool,
    fetcher: F,
) -> Result<String, String>
where
    F: FnOnce(&str) -> Result<Vec<u8>, String>,
{
    let url = ctx.request_url(pkg, opt_in_flag)?;
    let recipe = retrieve(&url, fetcher)?;
    Ok(render_review(pkg, &url, &recipe))
}

fn heading(pkg: &str, url: &str, recipe: &Recipe) -> String {
    let mut out = format!(
        "UNTRUSTED CODE WARNING — AUR PKGBUILD\nPackage  {pkg}\nSource   {url}\n\
         Community code can change your files. Workbench never executes or installs it.\n\
         Backslashes are doubled. Control and non-ASCII characters appear as escapes.\n"
    );
    if recipe.neutralized > 0 {
        out.push_str(&format!(
            "Neutralized {} control or non-ASCII characters in the fetched text.\n",
            recipe.neutralized
        ));
    }
    let notes = scan_suspicious_indicators(&recipe.text);
    if !notes.is_empty() {
        out.push_str("\nADVISORY PATTERNS DETECTED\n");
        for note in notes {
            out.push_str(&format!("  - {note}\n"));
        }
    }
    out
}

fn render_review(pkg: &str, url: &str, recipe: &Recipe) -> String {
    let mut out = heading(pkg, url, recipe);
    out.push_str("\n--- BEGIN SANITIZED PKGBUILD ---\n");
    for (idx, line) in recipe.text.lines().enumerate() {
        out.push_str(&format!("{:>5} | {line}\n", idx + 1));
    }
    if !recipe.text.ends_with('\n') {
        out.push_str("      | [No final newline]\n");
    }
    out.push_str("--- END SANITIZED PKGBUILD ---\n\n\
        Review repository history (git log -p -n 5), patches, install hooks and upstream signatures.\n\
        Even makepkg -s executes recipe code. This display cannot establish trust.\n");
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_package_names_strictly() {
        assert!(validate_package_name("yay-bin").is_ok());
        assert!(validate_package_name("python-foo_bar+1.0@test").is_ok());

        for bad in [
            "",
            "-leading-dash",
            ".hidden",
            "UpperCase",
            "pkg/traversal",
            "pkg..name",
            "pkg;rm -rf /",
            "pkg&other=1",
            "pkg name",
            "pkg\nnewline",
        ] {
            assert!(
                validate_package_name(bad).is_err(),
                "expected invalid package name to fail: {bad:?}"
            );
        }
    }

    #[test]
    fn curl_args_disable_user_config_and_redirects() {
        let url = build_pkgbuild_url("ripgrep-git").unwrap();
        assert_eq!(
            url,
            "https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=ripgrep-git"
        );
        let args = build_curl_args(&url);
        assert_eq!(args[0], "--disable");
        assert!(args.windows(2).any(|w| w == ["--proto", "=https"]));
        assert!(args.windows(2).any(|w| w == ["--max-redirs", "0"]));
        assert!(!args.iter().any(|a| a == "-L" || a == "--location"));
        assert!(args.windows(2).any(|w| w == ["--noproxy", "*"]));
        assert!(args
            .windows(2)
            .any(|w| w == ["--write-out", "\n%{http_code}"]));
        assert_eq!(
            decode_response(b"recipe\n\n200".to_vec()).unwrap(),
            b"recipe\n"
        );
        for response in [
            b"body\n302".to_vec(),
            b"body\n404".to_vec(),
            b"missing".to_vec(),
            vec![b'a'; MAX_PKGBUILD_BYTES + 5],
        ] {
            assert!(decode_response(response).is_err());
        }
    }

    #[test]
    fn sanitizes_ansi_cr_and_bidi_controls() {
        let malicious =
            "pkgname=evil\r# harmless\n\x1b[31mred\x1b[0m\u{202E}txt.exe\x07\n".as_bytes();
        let (clean, count) = sanitize_for_terminal(malicious);
        assert!(count >= 5);
        assert!(!clean.contains('\x1b'));
        assert!(!clean.contains('\r'));
        assert!(!clean.contains('\x07'));
        assert!(!clean.contains('\u{202E}'));
        assert!(clean.contains("\\x1b[31m"));
        assert!(clean.contains("\\x0d"));
        assert!(clean.contains("\\u{202e}"));
    }

    #[test]
    fn enforces_root_tty_and_opt_in_guards() {
        let base_state = PathBuf::new();

        let root_ctx = AurContext {
            is_root: true,
            is_local_tty: true,
            state_file: base_state.clone(),
        };
        assert!(review_with_fetcher(&root_ctx, "hello", true, |_| Ok(vec![])).is_err());

        let non_tty_ctx = AurContext {
            is_root: false,
            is_local_tty: false,
            state_file: base_state.clone(),
        };
        assert!(review_with_fetcher(&non_tty_ctx, "hello", true, |_| Ok(vec![])).is_err());

        let no_opt_in_ctx = AurContext {
            is_root: false,
            is_local_tty: true,
            state_file: base_state,
        };
        assert!(review_with_fetcher(&no_opt_in_ctx, "hello", false, |_| Ok(vec![])).is_err());

        let ok = review_with_fetcher(&no_opt_in_ctx, "hello", true, |_| {
            Ok(b"pkgname=hello\npkgver=1.0\n".to_vec())
        })
        .unwrap();
        assert!(ok.contains("UNTRUSTED CODE WARNING"));
        assert!(ok.contains("makepkg -s"));
        assert!(ok.contains("pkgname=hello"));
    }
}
