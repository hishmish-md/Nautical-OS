use anyhow::{Context, Result, bail, ensure};
use regex::Regex;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::Read,
    path::{Path, PathBuf},
    sync::LazyLock,
    time::{SystemTime, UNIX_EPOCH},
};
use url::Url;

pub const GLOBAL: &str = "_global:";
pub const MACHINE: &str = "_machine:";
pub const POLICY: &str = "/etc/nautical/assistant-policy.toml";

pub fn epoch() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64
}
pub fn digest(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}
pub fn random_token() -> Result<String> {
    let mut entropy = [0u8; 16];
    getrandom::fill(&mut entropy)
        .map_err(|_| anyhow::anyhow!("Operating system random source unavailable"))?;
    Ok(entropy.iter().map(|b| format!("{b:02x}")).collect())
}

pub fn slug(name: &str) -> Result<String> {
    ensure!(
        !name.is_empty()
            && name.len() <= 64
            && !matches!(name, "." | "..")
            && name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b)),
        "A project name must contain 1–64 letters, digits, dots, underscores or hyphens"
    );
    Ok(name.to_owned())
}

pub fn limit(s: &str, count: usize) -> String {
    match s.char_indices().nth(count) {
        Some((index, _)) => format!("{} … [truncated]", &s[..index]),
        None => s.to_owned(),
    }
}
static SECRET: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
    r#"(?ix)
        (?:password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key|token|authorization|cookie|credentials)\s*["']?\s*[:=]\s*\S+
        | \bbearer\s+\S+
        | (?:https?|postgres(?:ql)?|mysql|redis)://[^\s/]+@
        | \b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})
        | \beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+
        | -----\s*(?:BEGIN|END)\s+[A-Z0-9 ]*PRIVATE\s+KEY
        | \b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b"#
).expect("secret pattern")
});
static PERSONAL: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"/(?:home|run/user)/[^/\s]+").unwrap());

pub fn has_secret(s: &str) -> bool {
    SECRET.is_match(s)
        || s.lines()
            .any(|line| line.contains("-----BEGIN") && line.contains("PRIVATE KEY"))
}
pub fn plain(s: &str) -> String {
    s.chars()
        .filter(|c| {
            (!c.is_control() || *c == '\n' || *c == '\t')
                && !matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
        })
        .collect()
}
pub fn sanitize(s: &str) -> String {
    let mut protected = false;
    let mut safe = Vec::new();
    for line in s.lines() {
        let line = plain(line);
        if line.contains("-----BEGIN") && line.contains("PRIVATE KEY") {
            protected = true;
        }
        if protected {
            if line.contains("-----END") {
                protected = false;
            }
            continue;
        }
        safe.push(if has_secret(&line) {
            "[sensitive line removed]".to_owned()
        } else {
            PERSONAL.replace_all(&line, "/private").into_owned()
        });
    }
    safe.join("\n")
}
pub fn model_safe(s: &str) -> String {
    sanitize(s).replace("<|", "< |").replace("|>", "| >")
}

pub fn read_limited(path: &Path, max: usize) -> Result<String> {
    let f = fs::File::open(path).with_context(|| format!("Cannot open {}", path.display()))?;
    ensure!(f.metadata()?.is_file(), "A regular file is required");
    let mut s = String::new();
    f.take(max as u64 + 1).read_to_string(&mut s)?;
    ensure!(s.len() <= max, "File exceeds the {max} byte limit");
    Ok(s)
}
fn read_optional(path: &Path, max: usize) -> Result<Option<String>> {
    if !path.try_exists()? {
        Ok(None)
    } else {
        read_limited(path, max).map(Some)
    }
}

#[derive(Clone, Debug)]
pub struct Paths {
    pub config: PathBuf,
    pub data: PathBuf,
    pub ui_state: PathBuf,
}
impl Paths {
    pub fn detect() -> Result<Self> {
        let home = env::var_os("HOME")
            .map(PathBuf::from)
            .context("HOME is missing")?;
        let base = |var: &str, fallback: &str| {
            env::var_os(var)
                .map(PathBuf::from)
                .filter(|p| p.is_absolute())
                .unwrap_or_else(|| home.join(fallback))
                .join("nautical/assistant")
        };
        Ok(Self {
            config: base("XDG_CONFIG_HOME", ".config"),
            data: base("XDG_DATA_HOME", ".local/share"),
            ui_state: base("XDG_STATE_HOME", ".local/state").with_file_name("ui"),
        })
    }
    fn desktop_name(&self) -> Option<String> {
        #[derive(Deserialize)]
        struct Label {
            assistant_name: String,
        }
        let path = self.config.with_file_name("ui.json");
        if !fs::symlink_metadata(&path).ok()?.is_file() {
            return None;
        }
        let name = serde_json::from_str::<Label>(&read_limited(&path, 65536).ok()?)
            .ok()?
            .assistant_name;
        let name = name.trim();
        (!name.is_empty()
            && name.chars().count() <= 24
            && !name.chars().any(char::is_control)
            && !has_secret(name))
        .then(|| model_safe(name))
    }
    pub fn instructions(&self, prefs: &Prefs) -> Result<String> {
        let master = read_optional(&self.config.join("master.md"), 16384)?
            .unwrap_or_else(|| include_str!("../packaging/master.md").to_owned());
        let personality = read_optional(
            &self
                .config
                .join("personalities")
                .join(format!("{}.md", prefs.personality)),
            8192,
        )?
        .unwrap_or_else(|| {
            match prefs.personality.as_str() {
                "concise" => "Use concise technical language.",
                "educational" => "Explain the evidence step by step.",
                "conversational" => "Use a friendly conversational tone.",
                _ => "Use clear, professional English.",
            }
            .to_owned()
        });
        Ok(format!(
            "Assistant display name: {:?}.\n{}\n{}",
            self.desktop_name().as_deref().unwrap_or("Nautical"),
            limit(&model_safe(&master), 1100),
            limit(&model_safe(&personality), 320)
        ))
    }

    // Runtime writes the effective provider-clamped length to model-state.toml.
    // These are hints only. A missing or broken runtime must not disable offline
    // commands. Never include the rest of a runtime file in a prompt or error.
    fn runtime_hint(&self) -> RuntimeHint {
        fn config(file: &Path) -> Option<toml::Value> {
            let meta = fs::metadata(file).ok()?;
            if !meta.is_file() || meta.len() > 65536 {
                return None;
            }
            toml::from_str::<toml::Value>(&read_limited(file, 65536).ok()?).ok()
        }
        fn number(raw: &toml::Value) -> Option<usize> {
            let n = usize::try_from(raw.as_integer()?).ok()?;
            (256..=131072).contains(&n).then_some(n)
        }
        fn preference(file: &Path) -> Option<usize> {
            number(config(file)?.get("preferences")?.get("context_length")?)
        }
        let state = env::var_os("NAUTICAL_STATE_PATH")
            .map(PathBuf::from)
            .or_else(|| {
                env::var_os("XDG_RUNTIME_DIR")
                    .filter(|s| !s.is_empty())
                    .map(|dir| PathBuf::from(dir).join("nautical/model-state.toml"))
            })
            .unwrap_or_else(|| self.ui_state.with_file_name("model-state.toml"));
        let user = env::var_os("NAUTICAL_CONFIG_PATH")
            .map(PathBuf::from)
            .unwrap_or_else(|| self.config.with_file_name("model.toml"));
        let system = env::var_os("NAUTICAL_SYSTEM_CONFIG")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/etc/nautical/model-defaults.toml"));
        let state = config(&state);
        let value = |name: &str| state.as_ref()?.get(name)?.as_str();
        RuntimeHint {
            context: state
                .as_ref()
                .and_then(|s| s.get("desired_context_length"))
                .and_then(number)
                .or_else(|| preference(&user))
                .or_else(|| preference(&system)),
            target: value("desired_target")
                .filter(|s| matches!(*s, "light" | "full" | "none" | "custom"))
                .map(str::to_owned),
            provider: value("active_provider")
                .filter(|s| matches!(*s, "vllm-gpu" | "vllm-cpu" | "llama-server"))
                .map(str::to_owned),
        }
    }
}

#[derive(Debug, Clone, Default, serde::Serialize)]
pub struct RuntimeHint {
    pub context: Option<usize>,
    pub target: Option<String>,
    pub provider: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(default)]
pub struct Prefs {
    pub endpoint: String,
    pub model: String,
    pub personality: String,
    pub memory: bool,
    pub retrieval: bool,
    pub timeout_seconds: u64,
    pub chat_only: bool,
    pub max_tools: usize,
    pub context_length: usize,
    #[serde(skip)]
    pub runtime: RuntimeHint,
}
impl Default for Prefs {
    fn default() -> Self {
        Self {
            endpoint: "http://127.0.0.1:8787/v1".into(),
            model: "nautical".into(),
            personality: "professional".into(),
            memory: true,
            retrieval: true,
            timeout_seconds: 60,
            chat_only: false,
            max_tools: 5,
            context_length: 4096,
            runtime: RuntimeHint::default(),
        }
    }
}
impl Prefs {
    pub fn load(paths: &Paths) -> Result<Self> {
        let file = paths.config.join("preferences.toml");
        let values: toml::Table = toml::from_str(&read_optional(&file, 65536)?.unwrap_or_default())
            .map_err(|_| anyhow::anyhow!("Invalid preferences in {}", file.display()))?;
        let explicit_length = values.contains_key("context_length");
        let mut pref: Self = values
            .try_into()
            .map_err(|_| anyhow::anyhow!("Invalid preferences in {}", file.display()))?;
        ensure!(
            (256..=131072).contains(&pref.context_length),
            "context_length must be between 256 and 131072"
        );
        pref.runtime = paths.runtime_hint();
        if let Some(runtime) = pref.runtime.context {
            pref.context_length = if explicit_length {
                runtime.min(pref.context_length)
            } else {
                runtime
            };
        }
        if let Ok(v) = env::var("NAUTICAL_ENDPOINT") {
            pref.endpoint = v
        } else if pref.endpoint == Self::default().endpoint
            && let Some(port) = env::var("NAUTICAL_PORT")
                .ok()
                .and_then(|v| v.parse::<u16>().ok())
                .filter(|p| *p > 0)
        {
            pref.endpoint = format!("http://127.0.0.1:{port}/v1");
        }
        if let Ok(v) = env::var("NAUTICAL_MODEL") {
            pref.model = v
        }
        slug(&pref.personality)?;
        ensure!(
            (1..=600).contains(&pref.timeout_seconds),
            "timeout_seconds must be between 1 and 600"
        );
        ensure!(
            (1..=8).contains(&pref.max_tools),
            "max_tools must be between 1 and 8"
        );
        ensure!(
            !pref.model.trim().is_empty()
                && pref.model.len() <= 160
                && !pref.model.chars().any(char::is_control),
            "Invalid model alias"
        );
        Ok(pref)
    }
    pub fn local_url(&self, path: &str) -> Result<String> {
        let mut url = Url::parse(&self.endpoint).context("Invalid inference URL")?;
        ensure!(
            url.scheme() == "http"
                && url.username().is_empty()
                && url.password().is_none()
                && url.query().is_none()
                && url.fragment().is_none(),
            "Use a loopback HTTP endpoint without credentials"
        );
        match url.host_str() {
            Some("localhost") => url.set_host(Some("127.0.0.1"))?,
            Some("127.0.0.1" | "[::1]") => {}
            _ => bail!("Only local inference via 127.0.0.1 or ::1 is allowed"),
        }
        Ok(format!("{}/{}", url.as_str().trim_end_matches('/'), path))
    }
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Policy {
    pub disabled_operations: Vec<String>,
    pub restart_services: Vec<String>,
    pub package_actions: bool,
    pub allow_online_manuals: Option<bool>,
}
impl Policy {
    pub fn load() -> Result<Self> {
        let path = Path::new(POLICY);
        let Some(s) = read_optional(path, 32768)? else {
            return Ok(Self::default());
        };
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            let m = fs::symlink_metadata(path)?;
            ensure!(
                m.is_file() && m.uid() == 0 && m.mode() & 0o022 == 0,
                "Assistant policy must be a regular, root-owned file without group or other write access"
            );
        }
        toml::from_str(&s).context("Invalid Nautical assistant policy")
    }
    pub fn permits(&self, name: &str) -> bool {
        !self.disabled_operations.iter().any(|s| s == name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn endpoint_is_loopback_only() {
        for endpoint in [
            "http://root@localhost",
            "http://127.0.0.1.evil.org",
            "https://example.com",
            "http://localhost?token=oops",
            "http://169.254.1.2",
        ] {
            assert!(
                Prefs {
                    endpoint: endpoint.into(),
                    ..Default::default()
                }
                .local_url("chat/completions")
                .is_err()
            )
        }
        assert_eq!(
            Prefs::default().local_url("models").unwrap(),
            "http://127.0.0.1:8787/v1/models"
        );
    }
    #[test]
    fn private_lines() {
        let t = sanitize(
            "healthy\nBearer very-sensitive\npassword=oops\n-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----\n/home/user/file",
        );
        assert!(
            !t.contains("user")
                && !t.contains("SECRET")
                && !t.contains("oops")
                && !t.contains("very-sensitive")
        );
        assert!(t.contains("healthy"))
    }
}
