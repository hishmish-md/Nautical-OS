use std::fmt;
use std::io;
use std::path::PathBuf;

pub type Result<T> = std::result::Result<T, NauticalError>;

#[derive(Debug)]
pub enum NauticalError {
    InvalidArgs(String),
    PathValidation { path: PathBuf, reason: String },
    ModelValidation { path: PathBuf, reason: String },
    SecurityViolation(String),
    ChecksumMismatch { file: String, expected: String, actual: String },
    ChecksumError(String),
    NotFound(String),
    CapabilityUnsupported(String),
    Config(String),
    Service(String),
    Io { context: String, source: io::Error },
}

impl NauticalError {
    pub fn io(context: impl Into<String>, source: io::Error) -> Self {
        Self::Io {
            context: context.into(),
            source,
        }
    }

    pub fn exit_code(&self) -> i32 {
        match self {
            Self::InvalidArgs(_) => 2,
            Self::NotFound(_) => 3,
            Self::PathValidation { .. } | Self::ModelValidation { .. } => 4,
            Self::SecurityViolation(_) => 5,
            Self::ChecksumMismatch { .. } | Self::ChecksumError(_) => 6,
            Self::CapabilityUnsupported(_) => 7,
            Self::Config(_) => 8,
            Self::Service(_) => 9,
            Self::Io { .. } => 10,
        }
    }
}

impl fmt::Display for NauticalError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidArgs(msg) => write!(f, "invalid arguments: {msg}"),
            Self::PathValidation { path, reason } => {
                write!(f, "invalid path '{}': {reason}", path.display())
            }
            Self::ModelValidation { path, reason } => {
                write!(f, "invalid model at '{}': {reason}", path.display())
            }
            Self::SecurityViolation(msg) => write!(f, "security policy violation: {msg}"),
            Self::ChecksumMismatch {
                file,
                expected,
                actual,
            } => write!(
                f,
                "checksum mismatch for '{file}': expected {expected}, got {actual}"
            ),
            Self::ChecksumError(msg) => write!(f, "checksum error: {msg}"),
            Self::NotFound(msg) => write!(f, "not found: {msg}"),
            Self::CapabilityUnsupported(msg) => write!(f, "capability unsupported: {msg}"),
            Self::Config(msg) => write!(f, "configuration error: {msg}"),
            Self::Service(msg) => write!(f, "service error: {msg}"),
            Self::Io { context, source } => write!(f, "{context}: {source}"),
        }
    }
}

impl std::error::Error for NauticalError {}
