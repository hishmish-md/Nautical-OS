use std::env;
use std::fs;
use std::io::{self, IsTerminal, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::json;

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
        let state_file = state_file_path().unwrap_or_else(|_| PathBuf::from(".aur-opt-in"));
        Self {
            is_root: detect_is_root(),
            is_local_tty: detect_is_local_tty(),
            state_file,
        }
    }
}

#[cfg(unix)]
fn detect_is_root() -> bool {
    extern "C" {
        fn geteuid() -> u32;
    }
    // SAFETY: `geteuid` is a standard POSIX syscall with no pointer arguments or side effects.
    unsafe { geteuid() == 0 }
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
    if let Some(xdg) = env::var_os("XDG_CONFIG_HOME") {
        if !xdg.is_empty() {
            return Ok(PathBuf::from(xdg)
                .join("nautical-workbench")
                .join("aur-opt-in"));
        }
    }
    if let Some(home) = env::var_os("HOME") {
        if !home.is_empty() {
            return Ok(PathBuf::from(home)
                .join(".config")
                .join("nautical-workbench")
                .join("aur-opt-in"));
        }
    }
    if let Some(appdata) = env::var_os("APPDATA") {
        if !appdata.is_empty() {
            return Ok(PathBuf::from(appdata)
                .join("nautical-workbench")
                .join("aur-opt-in"));
        }
    }
    Err("could not determine per-user config directory (set XDG_CONFIG_HOME or HOME)".to_string())
}

pub fn is_opted_in_at(path: &Path) -> bool {
    match fs::read_to_string(path) {
        Ok(contents) => contents
            .lines()
            .any(|line| line.trim() == "opted_in=true"),
        Err(_) => false,
    }
}

pub fn opt_in(ctx: &AurContext) -> Result<String, String> {
    if ctx.is_root {
        return Err(
            "refusing `aur opt-in` as root: AUR review and makepkg must only be used by a non-root user."
                .to_string(),
        );
    }

    if let Some(parent) = ctx.state_file.parent() {
        fs::create_dir_all(parent)
            .map_err(|e| format!("failed to create config directory '{}': {e}", parent.display()))?;
    }

    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);

    let payload = format!(
        "# Nautical Workbench manual AUR opt-in state\nopted_in=true\nacknowledged_untrusted_code=true\ntimestamp_unix={ts}\n"
    );
    fs::write(&ctx.state_file, payload)
        .map_err(|e| format!("failed to write '{}': {e}", ctx.state_file.display()))?;

    Ok(format!(
        "Recorded manual AUR opt-in at {}.\n\
         WARNING: AUR packages are untrusted, community-maintained build scripts.\n\
         `nautical-workbench aur review <pkg>` ONLY fetches and displays the PKGBUILD\n\
         for manual inspection; it never executes or installs downloaded code.\n",
        ctx.state_file.display()
    ))
}

pub fn opt_out(ctx: &AurContext) -> Result<String, String> {
    if ctx.state_file.exists() {
        fs::remove_file(&ctx.state_file)
            .map_err(|e| format!("failed to remove '{}': {e}", ctx.state_file.display()))?;
        Ok(format!(
            "Removed AUR opt-in state at {}. AUR review is now disabled.\n",
            ctx.state_file.display()
        ))
    } else {
        Ok("AUR opt-in is already disabled.\n".to_string())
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
            if opted_in { "enabled" } else { "disabled (default)" },
            ctx.state_file.display(),
            if ctx.is_root { "root (BLOCKED)" } else { "non-root (ok)" },
            if ctx.is_local_tty { "yes (ok)" } else { "no (BLOCKED)" },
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
    if name.is_empty() {
        return Err("invalid AUR package name: must not be empty".to_string());
    }
    if name.len() > 64 {
        return Err(format!(
            "invalid AUR package name '{name}': exceeds 64 characters"
        ));
    }
    if name.contains("..") {
        return Err(format!(
            "invalid AUR package name '{name}': '..' is not allowed"
        ));
    }
    let bytes = name.as_bytes();
    let first = bytes[0];
    if !(first.is_ascii_lowercase() || first.is_ascii_digit()) {
        return Err(format!(
            "invalid AUR package name '{name}': must start with a lowercase letter or digit [a-z0-9]"
        ));
    }
    for &b in bytes {
        let valid = b.is_ascii_lowercase()
            || b.is_ascii_digit()
            || matches!(b, b'@' | b'.' | b'_' | b'+' | b'-');
        if !valid {
            return Err(format!(
                "invalid AUR package name '{name}': contains disallowed character '{}' (allowed: [a-z0-9@._+-])",
                char::from(b).escape_default()
            ));
        }
    }
    Ok(())
}

pub fn build_pkgbuild_url(name: &str) -> Result<String, String> {
    validate_package_name(name)?;
    Ok(format!(
        "https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h={name}"
    ))
}

/// Builds hardened `curl` arguments:
/// - `--disable` FIRST so user `~/.curlrc` / system config is never read
/// - HTTPS only, TLS 1.2+, zero redirects (`--max-redirs 0`, no `-L`)
/// - Bounded connect timeout, total time, and max filesize
pub fn build_curl_args(url: &str) -> Vec<String> {
    vec![
        "--disable".to_string(),
        "--proto".to_string(),
        "=https".to_string(),
        "--proto-redir".to_string(),
        "=https".to_string(),
        "--max-redirs".to_string(),
        "0".to_string(),
        "--tlsv1.2".to_string(),
        "--fail".to_string(),
        "--silent".to_string(),
        "--show-error".to_string(),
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

pub fn fetch_pkgbuild_with_curl(url: &str) -> Result<Vec<u8>, String> {
    let args = build_curl_args(url);
    let mut child = Command::new("curl")
        .args(&args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("failed to launch `curl`: {e}"))?;

    let mut buf = Vec::new();
    let mut truncated = false;
    if let Some(stdout) = child.stdout.take() {
        let mut limited = stdout.take((MAX_PKGBUILD_BYTES + 1) as u64);
        limited
            .read_to_end(&mut buf)
            .map_err(|e| format!("failed reading PKGBUILD from curl: {e}"))?;
        if buf.len() > MAX_PKGBUILD_BYTES {
            truncated = true;
            let _ = child.kill();
        }
    }

    let mut err_buf = String::new();
    if let Some(mut stderr) = child.stderr.take() {
        let _ = stderr.read_to_string(&mut err_buf);
    }

    let status = child
        .wait()
        .map_err(|e| format!("failed waiting for `curl`: {e}"))?;

    if truncated {
        return Err(format!(
            "refused PKGBUILD: response exceeded maximum allowed size of {} bytes",
            MAX_PKGBUILD_BYTES
        ));
    }

    if !status.success() {
        let detail = err_buf.trim();
        return Err(format!(
            "curl failed to fetch PKGBUILD from {url}: {}",
            if detail.is_empty() {
                format!("exit status {status}")
            } else {
                detail.to_string()
            }
        ));
    }

    Ok(buf)
}

/// Renders all ASCII/Unicode control characters and BiDi overrides harmlessly
/// so untrusted PKGBUILDs cannot inject terminal escape sequences or spoof lines.
pub fn sanitize_for_terminal(raw: &[u8]) -> (String, usize) {
    let text = String::from_utf8_lossy(raw);
    let mut out = String::with_capacity(text.len());
    let mut neutralized = 0usize;

    for ch in text.chars() {
        match ch {
            '\n' | '\t' => out.push(ch),
            c if (c as u32) < 0x20 || c == '\x7f' => {
                use std::fmt::Write;
                let _ = write!(out, "\\x{:02x}", c as u32);
                neutralized += 1;
            }
            c if ('\u{0080}'..='\u{009f}').contains(&c) || is_bidi_control(c) => {
                use std::fmt::Write;
                let _ = write!(out, "\\u{{{:04x}}}", c as u32);
                neutralized += 1;
            }
            c => out.push(c),
        }
    }

    (out, neutralized)
}

fn is_bidi_control(c: char) -> bool {
    matches!(
        c,
        '\u{061C}'
            | '\u{200E}'
            | '\u{200F}'
            | '\u{202A}'..='\u{202E}'
            | '\u{2066}'..='\u{2069}'
    )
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
        ("'skip'", "contains `SKIP` checksum entry (verify source integrity manually)"),
        ("\"skip\"", "contains `SKIP` checksum entry (verify source integrity manually)"),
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
    if ctx.is_root {
        return Err(
            "BLOCKED: `aur review` is refused for root (UID 0). Run as a normal non-root user."
                .to_string(),
        );
    }

    if !ctx.is_local_tty {
        return Err(
            "BLOCKED: `aur review` is only allowed in an interactive local TTY (not pipes, daemons, or SSH sessions). Open a local terminal (e.g., kitty or xterm) and run the command directly."
                .to_string(),
        );
    }

    let opted_in = opt_in_flag || is_opted_in_at(&ctx.state_file);
    if !opted_in {
        return Err(format!(
            "BLOCKED: AUR support is opt-in only.\n\
             Enable per-user opt-in with `nautical-workbench aur opt-in` (writes {}) or pass `--opt-in` explicitly.",
            ctx.state_file.display()
        ));
    }

    let url = build_pkgbuild_url(pkg)?;
    let raw = fetcher(&url)?;
    if raw.len() > MAX_PKGBUILD_BYTES {
        return Err(format!(
            "refused PKGBUILD: response exceeded maximum allowed size of {} bytes",
            MAX_PKGBUILD_BYTES
        ));
    }

    let (sanitized, neutralized_count) = sanitize_for_terminal(&raw);
    let advisories = scan_suspicious_indicators(&sanitized);

    let mut out = String::new();
    out.push_str("========================================================================\n");
    out.push_str("UNTRUSTED CODE WARNING — AUR PKGBUILD READ-ONLY REVIEW\n");
    out.push_str("========================================================================\n");
    out.push_str(&format!("Package: {pkg}\n"));
    out.push_str(&format!("Source:  {url}\n"));
    out.push_str("Action:  READ-ONLY inspection (nothing was executed or installed)\n");
    out.push_str(
        "Risk:    AUR PKGBUILDs are arbitrary bash scripts submitted by third parties.\n\
         Running `makepkg` executes `prepare()`, `build()`, `check()`, and `package()`\n\
         with your user privileges. Malicious recipes can steal credentials or tamper\n\
         with your files. Always verify before building.\n",
    );

    if neutralized_count > 0 {
        out.push_str(&format!(
            "\n[!] SECURITY NOTICE: Neutralized {neutralized_count} control/escape/BiDi character(s) for safe terminal display.\n"
        ));
    }

    if !advisories.is_empty() {
        out.push_str("\n[!] ADVISORY PATTERNS DETECTED (manual verification required):\n");
        for note in &advisories {
            out.push_str(&format!("    - {note}\n"));
        }
    }

    out.push_str("\n--- BEGIN SANITIZED PKGBUILD ---\n");
    for (idx, line) in sanitized.lines().enumerate() {
        out.push_str(&format!("{:>4} | {line}\n", idx + 1));
    }
    out.push_str("--- END SANITIZED PKGBUILD ---\n\n");

    out.push_str("Manual Verification & Safe Build Checklist (non-root only):\n");
    out.push_str(&format!(
        "  1. Clone the AUR git repository into a clean working directory:\n\
         \x20    git clone https://aur.archlinux.org/{pkg}.git && cd {pkg}\n"
    ));
    out.push_str(
        "  2. Inspect full git history, maintainers, and recent diffs:\n\
         \x20    git log -p -n 5\n\
         \x20    diff -u PKGBUILD <(git show HEAD~1:PKGBUILD)  # compare against prior revision\n",
    );
    out.push_str(
        "  3. Inspect ALL files in the repo (including *.install scripts, patches, and .SRCINFO):\n\
         \x20    ls -la && cat .SRCINFO\n",
    );
    out.push_str(
        "  4. Verify upstream `url=`, `source=()`, `sha256sums=`/`b2sums=`, and `validpgpkeys=`\n\
         \x20    against the official upstream project release.\n",
    );
    out.push_str(
        "  5. Only after you trust the recipe and upstream sources, build as a NON-ROOT user:\n\
         \x20    makepkg -s\n\
         \x20    tar -tf *.pkg.tar.*   # inspect packaged files before installing\n\
         \x20    sudo pacman -U <reviewed-package>.pkg.tar.zst\n",
    );

    Ok(out)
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
    }

    #[test]
    fn sanitizes_ansi_cr_and_bidi_controls() {
        let malicious = "pkgname=evil\r# harmless\n\x1b[31mred\x1b[0m\u{202E}txt.exe\x07\n".as_bytes();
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
        let base_state = env::temp_dir().join("nautical_workbench_nonexistent_optin_test");
        let _ = fs::remove_file(&base_state);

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
