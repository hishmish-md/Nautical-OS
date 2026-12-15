use crate::display::{sanitize_terminal_text, truncate_utf8};

pub const NAUTICAL_BIN: &str = "/lab/nautical";
pub const MODEL_BIN: &str = "/lab/nautical-model";

pub const MAX_QUERY_BYTES: usize = 16_384;
pub const MAX_REQUEST_JSON_BYTES: usize = 65_536;
pub const MAX_HISTORY_TURNS: usize = 4;
pub const MAX_HISTORY_ENTRY_BYTES: usize = 512;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AllowedCommand {
    Ask,
    QuickDiagnose,
    ModelCheck,
    ModelStatus,
}

impl AllowedCommand {
    #[cfg(test)]
    pub const ALL: [Self; 4] = [
        Self::Ask,
        Self::QuickDiagnose,
        Self::ModelCheck,
        Self::ModelStatus,
    ];

    pub fn spec(self) -> (&'static str, &'static [&'static str]) {
        match self {
            Self::Ask => (NAUTICAL_BIN, &["ask", "--request-stdin"]),
            Self::QuickDiagnose => (NAUTICAL_BIN, &["diagnose", "--quick"]),
            Self::ModelCheck => (MODEL_BIN, &["check"]),
            Self::ModelStatus => (MODEL_BIN, &["status"]),
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Ask => "Assistant",
            Self::QuickDiagnose => "Quick diagnostics",
            Self::ModelCheck => "Model check",
            Self::ModelStatus => "Model status",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SlashCommand {
    Help,
    Clear,
    Quit,
    Check,
    Status,
    Quick,
    Examples,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum InputAction {
    Empty,
    Slash(SlashCommand),
    SlashArgsRejected { command: String },
    UnsupportedSlash { command: String },
    Question(String),
}

pub fn parse_input(raw: &str) -> InputAction {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return InputAction::Empty;
    }
    if trimmed.starts_with('/') {
        let mut parts = trimmed.split_whitespace();
        let head = parts.next().unwrap_or("");
        let has_extra = parts.next().is_some();
        let cmd = match head {
            "/help" => Some(SlashCommand::Help),
            "/clear" => Some(SlashCommand::Clear),
            "/quit" | "/exit" => Some(SlashCommand::Quit),
            "/check" => Some(SlashCommand::Check),
            "/status" => Some(SlashCommand::Status),
            "/quick" => Some(SlashCommand::Quick),
            "/examples" => Some(SlashCommand::Examples),
            _ => None,
        };
        return match cmd {
            Some(valid) if !has_extra => InputAction::Slash(valid),
            Some(_) => InputAction::SlashArgsRejected {
                command: head.to_owned(),
            },
            None => InputAction::UnsupportedSlash {
                command: head.to_owned(),
            },
        };
    }
    InputAction::Question(trimmed.to_owned())
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    User,
    Assistant,
}

impl Role {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::User => "user",
            Self::Assistant => "assistant",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Message {
    pub role: Role,
    pub content: String,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SessionHistory {
    messages: Vec<Message>,
}

impl SessionHistory {
    pub fn new() -> Self {
        Self {
            messages: Vec::new(),
        }
    }

    pub fn push_turn(&mut self, query: &str, answer: &str) {
        let q = bound_history_text(query);
        let a = bound_history_text(answer);
        if q.is_empty() || a.is_empty() {
            return;
        }
        self.messages.push(Message {
            role: Role::User,
            content: q,
        });
        self.messages.push(Message {
            role: Role::Assistant,
            content: a,
        });
        let max_messages = MAX_HISTORY_TURNS * 2;
        if self.messages.len() > max_messages {
            let excess = self.messages.len() - max_messages;
            self.messages.drain(..excess);
        }
    }

    pub fn clear(&mut self) {
        self.messages.clear();
    }

    pub fn turns(&self) -> usize {
        self.messages.len() / 2
    }

    pub fn as_slice(&self) -> &[Message] {
        &self.messages
    }
}

fn bound_history_text(text: &str) -> String {
    let clean = sanitize_terminal_text(text);
    let trimmed = clean.trim();
    truncate_utf8(trimmed, MAX_HISTORY_ENTRY_BYTES)
        .trim_end()
        .to_owned()
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RequestError {
    EmptyQuery,
    QueryTooLarge { actual: usize, max: usize },
    PayloadTooLarge { max: usize },
}

impl RequestError {
    pub fn message(&self) -> String {
        match self {
            Self::EmptyQuery => "Enter a question before sending.".to_owned(),
            Self::QueryTooLarge { actual, max } => {
                format!("Question is {actual} bytes and exceeds the {max} byte limit.")
            }
            Self::PayloadTooLarge { max } => {
                format!("Encoded request exceeds the {max} byte limit. Try a shorter question.")
            }
        }
    }
}

/// Encodes `{"query":"...","history":[{"role":"...","content":"..."}]}` matching
/// `assistant/src/engine.rs` (`Question` and `Message` with `deny_unknown_fields`).
/// Drops the oldest history pairs if needed to stay within `MAX_REQUEST_JSON_BYTES`.
pub fn encode_ask_request(query: &str, history: &[Message]) -> Result<String, RequestError> {
    encode_ask_request_with_limit(query, history, MAX_REQUEST_JSON_BYTES)
}

pub fn encode_ask_request_with_limit(
    query: &str,
    history: &[Message],
    max_json_bytes: usize,
) -> Result<String, RequestError> {
    if query.trim().is_empty() {
        return Err(RequestError::EmptyQuery);
    }
    if query.len() > MAX_QUERY_BYTES {
        return Err(RequestError::QueryTooLarge {
            actual: query.len(),
            max: MAX_QUERY_BYTES,
        });
    }

    let mut start = 0usize;
    loop {
        let encoded = encode_raw_request(query, &history[start..]);
        if encoded.len() <= max_json_bytes {
            return Ok(encoded);
        }
        if start >= history.len() {
            return Err(RequestError::PayloadTooLarge {
                max: max_json_bytes,
            });
        }
        start = (start + 2).min(history.len());
    }
}

fn encode_raw_request(query: &str, history: &[Message]) -> String {
    let mut out = String::with_capacity(query.len() + 64);
    out.push_str("{\"query\":");
    push_json_string(&mut out, query);
    out.push_str(",\"history\":[");
    for (idx, msg) in history.iter().enumerate() {
        if idx > 0 {
            out.push(',');
        }
        out.push_str("{\"role\":");
        push_json_string(&mut out, msg.role.as_str());
        out.push_str(",\"content\":");
        push_json_string(&mut out, &msg.content);
        out.push('}');
    }
    out.push_str("]}");
    out
}

pub fn push_json_string(out: &mut String, s: &str) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0C}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                use std::fmt::Write as _;
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
}
