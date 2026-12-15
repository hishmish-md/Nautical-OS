use std::env;
use std::ffi::OsStr;
use std::io::{self, IsTerminal};
use std::time::Duration;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Style {
    pub enabled: bool,
}

impl Style {
    pub fn detect(is_tty: bool, no_color: Option<&OsStr>, term: Option<&OsStr>) -> Self {
        let no_color_set = no_color.is_some_and(|v| !v.is_empty());
        let dumb_term = term == Some(OsStr::new("dumb"));
        Self {
            enabled: is_tty && !no_color_set && !dumb_term,
        }
    }

    pub fn stdout() -> Self {
        Self::detect(
            io::stdout().is_terminal(),
            env::var_os("NO_COLOR").as_deref(),
            env::var_os("TERM").as_deref(),
        )
    }

    pub fn stderr() -> Self {
        Self::detect(
            io::stderr().is_terminal(),
            env::var_os("NO_COLOR").as_deref(),
            env::var_os("TERM").as_deref(),
        )
    }

    pub fn accent(self, text: &str) -> String {
        self.wrap("\x1b[1;36m", text)
    }

    pub fn bold(self, text: &str) -> String {
        self.wrap("\x1b[1m", text)
    }

    pub fn dim(self, text: &str) -> String {
        self.wrap("\x1b[2m", text)
    }

    pub fn ok(self, text: &str) -> String {
        self.wrap("\x1b[32m", text)
    }

    pub fn warn(self, text: &str) -> String {
        self.wrap("\x1b[33m", text)
    }

    pub fn err(self, text: &str) -> String {
        self.wrap("\x1b[31m", text)
    }

    fn wrap(self, code: &str, text: &str) -> String {
        if self.enabled {
            format!("{code}{text}\x1b[0m")
        } else {
            text.to_owned()
        }
    }
}

pub fn truncate_utf8(input: &str, max_bytes: usize) -> &str {
    if input.len() <= max_bytes {
        return input;
    }
    let mut end = max_bytes;
    while end > 0 && !input.is_char_boundary(end) {
        end -= 1;
    }
    &input[..end]
}

/// Drops ANSI/VT100/ECMA-48 escape sequences, C0/C1 controls (except `\n` and `\t`),
/// lone carriage returns, and Unicode bidirectional override/isolate controls.
pub fn sanitize_terminal_text(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;

    while i < bytes.len() {
        let b = bytes[i];
        if b == 0x1b {
            i = skip_escape_sequence(bytes, i);
            continue;
        }
        if b == b'\r' {
            if i + 1 < bytes.len() && bytes[i + 1] == b'\n' {
                out.push('\n');
                i += 2;
            } else {
                i += 1;
            }
            continue;
        }
        if b == b'\n' || b == b'\t' {
            out.push(b as char);
            i += 1;
            continue;
        }
        if b < 0x20 || b == 0x7f {
            i += 1;
            continue;
        }

        let rest = &input[i..];
        let Some(ch) = rest.chars().next() else {
            break;
        };
        let ch_len = ch.len_utf8();

        if ch == '\u{009B}' {
            i = skip_csi_params(bytes, i + ch_len);
            continue;
        }
        if is_blocked_unicode_control(ch) {
            i += ch_len;
            continue;
        }

        out.push(ch);
        i += ch_len;
    }

    out
}

pub fn guard_display_text(input: &str, max_bytes: usize) -> (String, bool) {
    let clean = sanitize_terminal_text(input);
    if clean.len() <= max_bytes {
        return (clean, false);
    }
    let sliced = truncate_utf8(&clean, max_bytes);
    let trimmed = sliced.trim_end();
    (trimmed.to_owned(), true)
}

pub fn format_duration(elapsed: Duration) -> String {
    let millis = elapsed.as_millis();
    if millis < 1000 {
        format!("{millis}ms")
    } else if millis < 60_000 {
        format!("{:.1}s", elapsed.as_secs_f64())
    } else {
        let mins = elapsed.as_secs() / 60;
        let secs = elapsed.as_secs_f64() - (mins as f64 * 60.0);
        format!("{mins}m {secs:.1}s")
    }
}

fn is_blocked_unicode_control(ch: char) -> bool {
    matches!(
        ch,
        '\u{0080}'..='\u{009F}'
            | '\u{061C}'
            | '\u{200E}'
            | '\u{200F}'
            | '\u{202A}'..='\u{202E}'
            | '\u{2066}'..='\u{2069}'
    )
}

fn skip_escape_sequence(bytes: &[u8], start: usize) -> usize {
    let next = start + 1;
    if next >= bytes.len() {
        return bytes.len();
    }
    match bytes[next] {
        // CSI: ESC [ ... final_byte
        b'[' => skip_csi_params(bytes, next + 1),
        // OSC / DCS / SOS / PM / APC: terminated by BEL or ST (ESC \)
        b']' | b'P' | b'X' | b'^' | b'_' => skip_st_terminated(bytes, next + 1),
        // nF escape sequences: intermediate bytes 0x20..=0x2F followed by final 0x30..=0x7E
        0x20..=0x2f => {
            let mut i = next + 1;
            while i < bytes.len() && (0x20..=0x2f).contains(&bytes[i]) {
                i += 1;
            }
            if i < bytes.len() && (0x30..=0x7e).contains(&bytes[i]) {
                i + 1
            } else {
                i
            }
        }
        // Standard 2-byte escape sequence
        0x30..=0x7e => next + 1,
        _ => next,
    }
}

fn skip_csi_params(bytes: &[u8], mut i: usize) -> usize {
    while i < bytes.len() && (0x30..=0x3f).contains(&bytes[i]) {
        i += 1;
    }
    while i < bytes.len() && (0x20..=0x2f).contains(&bytes[i]) {
        i += 1;
    }
    if i < bytes.len() && (0x40..=0x7e).contains(&bytes[i]) {
        i + 1
    } else {
        i
    }
}

fn skip_st_terminated(bytes: &[u8], mut i: usize) -> usize {
    while i < bytes.len() {
        if bytes[i] == 0x07 {
            return i + 1;
        }
        if bytes[i] == 0x1b && i + 1 < bytes.len() && bytes[i + 1] == b'\\' {
            return i + 2;
        }
        i += 1;
    }
    bytes.len()
}
