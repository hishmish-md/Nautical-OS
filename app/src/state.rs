//! Persistent user interface state. A project's transcripts are private and separate
//! from the assistant's explicit memory database. We never replay approval IDs.
use serde::{Deserialize, Serialize};
use std::{
    env, fs,
    io::{self, Write},
    os::unix::fs::DirBuilderExt,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};
use tempfile::NamedTempFile;
use toml_edit::{DocumentMut, value};

pub const STYLE_NAMES: [&str; 5] = [
    "professional",
    "conversational",
    "concise",
    "educational",
    "custom",
];
const MAX_PAIRS: usize = 40;
const MAX_BYTES: usize = 16 * 1024;
const DEFAULT_MASTER: &str = "You are a local Linux administrator and technical assistant. Explain conclusions in English using observed evidence. Ask for missing details. Be concise unless teaching. Distinguish historical notes from current facts. Never claim that you ran a change. Only the separate confirmation service can apply a permitted action.";

pub const DEFAULT_ENDPOINT: &str = "http://127.0.0.1:8787/v1";
pub const DEFAULT_MODEL_ALIAS: &str = "nautical";

#[derive(Clone)]
pub struct Paths {
    pub ui: PathBuf,
    pub assistant: PathBuf,
    pub state: PathBuf,
}

#[derive(Serialize, Deserialize, Clone)]
#[serde(default)]
pub struct Settings {
    pub dark: bool,
    pub opaque: bool,
    pub reduced_motion: bool,
    pub keep_history: bool,
    pub project: String,
    pub assistant_name: String,
    pub personality: String,
    pub memory: bool,
    pub chat_only: bool,
    pub retrieval: bool,
    pub wake_enabled: bool,
    pub welcome_seen: bool,
    pub endpoint: String,
    pub model_alias: String,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            dark: false,
            opaque: false,
            reduced_motion: false,
            keep_history: false,
            project: "default".into(),
            assistant_name: "Nautical".into(),
            personality: "professional".into(),
            memory: true,
            chat_only: false,
            retrieval: true,
            wake_enabled: false,
            welcome_seen: false,
            endpoint: DEFAULT_ENDPOINT.into(),
            model_alias: DEFAULT_MODEL_ALIAS.into(),
        }
    }
}

#[derive(Clone, Serialize, Deserialize, Debug, PartialEq)]
pub struct Exchange {
    pub question: String,
    pub answer: String,
    pub when: u64,
}

#[derive(Serialize, Deserialize, Default)]
struct UiStore {
    #[serde(default)]
    projects: Vec<String>,
    #[serde(flatten)]
    settings: Settings,
}

pub fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

pub fn is_project(s: &str) -> bool {
    (1..=64).contains(&s.len())
        && !matches!(s, "." | "..")
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
}

pub fn validate_loopback_endpoint(raw: &str) -> Result<String, &'static str> {
    let trimmed = raw.trim();
    let rest = trimmed
        .strip_prefix("http://")
        .ok_or("Use an http:// loopback address (127.0.0.1, localhost, or [::1]).")?;
    if rest.is_empty()
        || rest
            .chars()
            .any(|c| c.is_control() || c.is_whitespace() || matches!(c, '?' | '#' | '@'))
    {
        return Err("Remove credentials, spaces, queries, or fragments from the endpoint URL.");
    }
    let (authority, raw_path) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, ""),
    };
    let (host, port_str) = if let Some(after_bracket) = authority.strip_prefix('[') {
        let end = after_bracket
            .find(']')
            .ok_or("Invalid IPv6 bracket notation; use [::1]:port.")?;
        let inner = &after_bracket[..end];
        if inner != "::1" {
            return Err("Only local loopback addresses (127.0.0.1, localhost, [::1]) are allowed.");
        }
        let port = after_bracket[end + 1..]
            .strip_prefix(':')
            .ok_or("Specify an explicit TCP port, such as [::1]:8787.")?;
        ("[::1]", port)
    } else {
        let (h, p) = authority
            .split_once(':')
            .ok_or("Specify an explicit TCP port, such as http://127.0.0.1:8787/v1.")?;
        let normalized = match h {
            "127.0.0.1" | "localhost" => "127.0.0.1",
            _ => {
                return Err(
                    "Only local loopback addresses (127.0.0.1, localhost, [::1]) are allowed.",
                );
            }
        };
        (normalized, p)
    };
    let port: u16 = port_str
        .parse()
        .ok()
        .filter(|&p| p > 0)
        .ok_or("Specify a valid port from 1 to 65535.")?;
    let path = raw_path.trim_end_matches('/');
    let suffix = if path.is_empty() { "/v1" } else { path };
    Ok(format!("http://{host}:{port}{suffix}"))
}

pub fn validate_model_alias(raw: &str) -> Result<String, &'static str> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 160 || trimmed.chars().any(char::is_control) {
        return Err("Enter a single-line model alias (1–160 characters).");
    }
    Ok(trimmed.to_owned())
}

fn invalid(s: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, s)
}

fn private_dir(p: &Path) -> io::Result<()> {
    fs::DirBuilder::new().recursive(true).mode(0o700).create(p)
}

pub fn write_private(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let dir = path
        .parent()
        .ok_or_else(|| invalid("Choose a file in a directory."))?;
    private_dir(dir)?;
    let mut tmp = NamedTempFile::new_in(dir)?;
    tmp.write_all(bytes)?;
    tmp.as_file().sync_all()?;
    tmp.persist(path).map_err(|e| e.error)?;
    Ok(())
}

fn read_or_empty(p: &Path) -> io::Result<String> {
    match fs::metadata(p) {
        Ok(meta) if meta.len() > 3 * 1024 * 1024 => {
            Err(invalid("This file is too large to open in Nautical."))
        }
        Ok(_) => fs::read_to_string(p),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(String::new()),
        Err(e) => Err(e),
    }
}

impl Paths {
    pub fn from_env() -> io::Result<Self> {
        fn xdg(key: &str, fallback: &str) -> io::Result<PathBuf> {
            if let Some(dir) = env::var_os(key)
                .map(PathBuf::from)
                .filter(|v| v.is_absolute())
            {
                return Ok(dir);
            }
            env::var_os("HOME")
                .map(PathBuf::from)
                .filter(|v| v.is_absolute())
                .map(|home| home.join(fallback))
                .ok_or_else(|| invalid("Nautical could not locate the home directory."))
        }
        let cfg = xdg("XDG_CONFIG_HOME", ".config")?.join("nautical");
        Ok(Self {
            ui: cfg.join("ui.json"),
            assistant: cfg.join("assistant"),
            state: xdg("XDG_STATE_HOME", ".local/state")?.join("nautical/ui"),
        })
    }

    fn load(&self) -> io::Result<UiStore> {
        let s = read_or_empty(&self.ui)?;
        let mut store = if s.is_empty() {
            UiStore::default()
        } else {
            serde_json::from_str(&s)
                .map_err(|_| invalid("Nautical UI settings are invalid. Check ui.json."))?
        };
        if !is_project(&store.settings.project) {
            store.settings.project = "default".into();
        }
        store.projects.retain(|p| is_project(p));
        store.projects.push("default".into());
        store.projects.push(store.settings.project.clone());
        store.projects.sort();
        store.projects.dedup();
        Ok(store)
    }

    fn assistant_prefs(&self) -> io::Result<DocumentMut> {
        read_or_empty(&self.assistant.join("preferences.toml"))?
            .parse()
            .map_err(|_| {
                invalid("The assistant preferences.toml file needs repair before saving changes.")
            })
    }

    pub fn settings(&self) -> io::Result<Settings> {
        let mut s = self.load()?.settings;
        if let Some(theme) = self.theme() {
            s.dark = theme;
        }
        let pref = self.assistant_prefs()?;
        s.chat_only = pref
            .get("chat_only")
            .and_then(|v| v.as_bool())
            .unwrap_or(s.chat_only);
        s.memory = pref
            .get("memory")
            .and_then(|v| v.as_bool())
            .unwrap_or(s.memory);
        s.retrieval = pref
            .get("retrieval")
            .and_then(|v| v.as_bool())
            .unwrap_or(s.retrieval);
        if let Some(v) = pref
            .get("personality")
            .and_then(|v| v.as_str())
            .filter(|v| is_project(v))
        {
            s.personality = v.into();
        }
        if let Some(v) = pref
            .get("endpoint")
            .and_then(|v| v.as_str())
            .and_then(|raw| validate_loopback_endpoint(raw).ok())
        {
            s.endpoint = v;
        }
        if let Some(v) = pref
            .get("model")
            .and_then(|v| v.as_str())
            .and_then(|raw| validate_model_alias(raw).ok())
        {
            s.model_alias = v;
        }
        Ok(s)
    }

    pub fn theme(&self) -> Option<bool> {
        let path = self.ui.with_file_name("theme.toml");
        let txt = read_or_empty(&path).ok()?;
        let doc: DocumentMut = txt.parse().ok()?;
        match doc.get("active")?.as_str()? {
            "light" => Some(false),
            "twilight" => Some(true),
            _ => None,
        }
    }

    pub fn projects(&self) -> io::Result<Vec<String>> {
        Ok(self.load()?.projects)
    }

    pub fn master(&self) -> io::Result<String> {
        let path = self.assistant.join("master.md");
        if !path.exists() {
            return Ok(DEFAULT_MASTER.into());
        }
        read_or_empty(&path)
    }

    pub fn custom_style(&self) -> io::Result<String> {
        read_or_empty(&self.assistant.join("personalities/custom.md"))
    }

    pub fn save_ui(&self, s: &Settings) -> io::Result<()> {
        self.patch_ui(|settings| *settings = s.clone())
    }
    pub fn patch_ui(&self, change: impl FnOnce(&mut Settings)) -> io::Result<()> {
        self.locked(|| {
            let mut current = self.load()?;
            let s = &mut current.settings;
            change(s);
            if !is_project(&s.project) {
                return Err(invalid(
                    "Enter 1–64 letters, numbers, dots, underscores or dashes.",
                ));
            }
            if !current.projects.contains(&s.project) {
                current.projects.push(s.project.clone());
            }
            write_private(&self.ui, &serde_json::to_vec_pretty(&current)?)
        })
    }

    pub fn save_preferences(&self, s: &Settings, master: &str, custom: &str) -> io::Result<()> {
        if master.len() > MAX_BYTES {
            return Err(invalid("The master prompt is longer than 16 KiB."));
        }
        if custom.len() > 8192 {
            return Err(invalid("The custom personality is longer than 8 KiB."));
        }
        let mut pref = self.assistant_prefs()?;
        pref["chat_only"] = value(s.chat_only);
        pref["memory"] = value(s.memory);
        pref["retrieval"] = value(s.retrieval);
        pref["personality"] = value(&s.personality);
        if !custom.is_empty() || self.assistant.join("personalities/custom.md").exists() {
            write_private(
                &self.assistant.join("personalities/custom.md"),
                custom.as_bytes(),
            )?;
        }
        write_private(&self.assistant.join("master.md"), master.as_bytes())?;
        self.save_ui(s)?;
        write_private(
            &self.assistant.join("preferences.toml"),
            pref.to_string().as_bytes(),
        )
    }

    pub fn save_engine(&self, endpoint: &str, model_alias: &str) -> io::Result<(String, String)> {
        let clean_endpoint = validate_loopback_endpoint(endpoint).map_err(invalid)?;
        let clean_model = validate_model_alias(model_alias).map_err(invalid)?;
        let mut pref = self.assistant_prefs()?;
        pref["endpoint"] = value(&clean_endpoint);
        pref["model"] = value(&clean_model);
        write_private(
            &self.assistant.join("preferences.toml"),
            pref.to_string().as_bytes(),
        )?;
        self.patch_ui(|s| {
            s.endpoint = clean_endpoint.clone();
            s.model_alias = clean_model.clone();
        })?;
        Ok((clean_endpoint, clean_model))
    }

    fn history_path(&self, project: &str) -> io::Result<PathBuf> {
        if !is_project(project) {
            return Err(invalid("Invalid project name."));
        }
        Ok(self.state.join(format!("chat-{project}.json")))
    }
    pub fn history(&self, project: &str) -> io::Result<Vec<Exchange>> {
        let s = read_or_empty(&self.history_path(project)?)?;
        if s.is_empty() {
            return Ok(Vec::new());
        }
        let mut rows: Vec<Exchange> = serde_json::from_str(&s)
            .map_err(|_| invalid("Cannot open this project's chat history."))?;
        // Apply the same display limit to imported and older history files.
        if rows.len() > MAX_PAIRS {
            rows.drain(..rows.len() - MAX_PAIRS);
        }
        Ok(rows)
    }
    fn locked<T>(&self, action: impl FnOnce() -> io::Result<T>) -> io::Result<T> {
        private_dir(&self.state)?;
        let lock = fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(self.state.join("ui.lock"))?;
        lock.lock()?;
        action()
    }
    pub fn append(&self, project: &str, item: &Exchange) -> io::Result<bool> {
        if !shareable(item) {
            return Ok(false);
        }
        self.locked(|| {
            if !self.load()?.settings.keep_history {
                return Ok(false);
            }
            let mut rows = self.history(project)?;
            rows.push(item.clone());
            if rows.len() > MAX_PAIRS {
                rows.drain(..rows.len() - MAX_PAIRS);
            }
            write_private(&self.history_path(project)?, &serde_json::to_vec(&rows)?)?;
            Ok(true)
        })
    }
    pub fn clear(&self, project: &str) -> io::Result<()> {
        self.locked(|| match fs::remove_file(self.history_path(project)?) {
            Ok(()) => Ok(()),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
            Err(e) => Err(e),
        })
    }
}

// Conservative extra filter. Retention is opt-in and only covers the chat surface.
// Host diagnostics, voice buffers, documents and approvals never enter this code.
pub fn shareable(row: &Exchange) -> bool {
    [&row.question, &row.answer].into_iter().all(|s| {
        let lower = s.to_ascii_lowercase();
        s.len() <= MAX_BYTES
            && ![
                "password",
                "private key",
                "api_key",
                "api key",
                "apikey",
                "secret",
                "bearer ",
                "token=",
                "token:",
                "authorization:",
                "ghp_",
                "sk-",
                "-----begin",
                "access key",
                "passwd",
                "cookie:",
                "sessionid",
                "credential",
                "confirmation code",
                "ssh-rsa ",
                "xoxb-",
            ]
            .iter()
            .any(|x| lower.contains(x))
    })
}

pub fn context(rows: &[Exchange]) -> Vec<serde_json::Value> {
    let mut history = Vec::new();
    let mut len = 0;
    for item in rows.iter().rev().filter(|e| shareable(e)).take(5) {
        let q = serde_json::json!({"role":"user","content":item.question});
        let a = serde_json::json!({"role":"assistant","content":item.answer});
        len += q.to_string().len() + a.to_string().len() + 2;
        if len > 8 * 1024 {
            break;
        }
        history.extend([a, q]);
    }
    history.reverse();
    history
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    fn setup() -> (tempfile::TempDir, Paths) {
        let dir = tempfile::tempdir().unwrap();
        let p = Paths {
            ui: dir.path().join("cfg/ui.json"),
            assistant: dir.path().join("cfg/assistant"),
            state: dir.path().join("state"),
        };
        (dir, p)
    }
    fn exchange(q: &str) -> Exchange {
        Exchange {
            question: q.into(),
            answer: "OK".into(),
            when: now(),
        }
    }
    #[test]
    fn imported_history_displays_the_latest_forty_without_rewriting_it() {
        let (_dir, paths) = setup();
        let rows: Vec<_> = (0..55).map(|n| exchange(&n.to_string())).collect();
        let file = paths.history_path("marina").unwrap();
        let raw = serde_json::to_vec(&rows).unwrap();
        write_private(&file, &raw).unwrap();
        assert_eq!(paths.history("marina").unwrap(), &rows[15..]);
        assert_eq!(fs::read(file).unwrap(), raw);
    }

    #[test]
    fn names() {
        assert!(is_project("Editor-1.0"));
        for s in ["", "/", ".", "..", "a/b", "../bin", "hey there"] {
            assert!(!is_project(s));
        }
    }
    #[test]
    fn safe_preference_update() {
        let (_d, p) = setup();
        let target = p.assistant.join("preferences.toml");
        write_private(
            &target,
            b"timeout_seconds = 21\n# keep\npersonality = 'educational'\n",
        )
        .unwrap();
        let mut s = p.settings().unwrap();
        assert_eq!(s.personality, "educational");
        s.project = "test".into();
        s.memory = false;
        p.save_preferences(&s, "A prompt.", "My style.").unwrap();
        assert_eq!(p.custom_style().unwrap(), "My style.");
        assert!(!p.settings().unwrap().memory);
        let data = fs::read_to_string(&target).unwrap();
        assert!(data.contains("# keep") && data.contains("timeout_seconds = 21"));
        assert_eq!(
            fs::metadata(target).unwrap().permissions().mode() & 0o777,
            0o600
        );
        assert_eq!(p.projects().unwrap(), vec!["default", "test"]);
        assert_eq!(p.master().unwrap(), "A prompt.");
    }
    #[test]
    fn follows_session_theme_without_overwriting_user_config() {
        let (_d, p) = setup();
        p.patch_ui(|s| s.project = "personal".into()).unwrap();
        write_private(&p.ui.with_file_name("theme.toml"), b"active = 'twilight'\n").unwrap();
        assert!(p.settings().unwrap().dark);
        p.patch_ui(|s| s.welcome_seen = true).unwrap();
        assert_eq!(p.settings().unwrap().project, "personal");
        assert!(p.settings().unwrap().welcome_seen);
        let path = p.assistant.join("preferences.toml");
        write_private(&path, b"invalid = [").unwrap();
        assert!(
            p.save_preferences(&Settings::default(), "test", "")
                .is_err()
        );
        assert_eq!(fs::read(&path).unwrap(), b"invalid = [");
    }
    #[test]
    fn history_policy() {
        let (_d, p) = setup();
        assert!(!p.append("x", &exchange("not opted in")).unwrap());
        p.save_ui(&Settings {
            keep_history: true,
            ..Settings::default()
        })
        .unwrap();
        assert!(
            !p.append("x", &exchange("Authorization: Bearer ABC123"))
                .unwrap()
        );
        for i in 0..50 {
            p.append("x", &exchange(&format!("message {i}"))).unwrap();
        }
        let h = p.history("x").unwrap();
        assert_eq!(h.len(), 40);
        let c = context(&h);
        assert_eq!(c.len(), 10);
        assert_eq!(c[0]["content"], "message 45");
        assert_eq!(c[9]["role"], "assistant");
        assert!(p.history("y").unwrap().is_empty());
        p.clear("x").unwrap();
        assert!(p.history("x").unwrap().is_empty());
    }

    #[test]
    fn validates_and_persists_loopback_byoe_engines() {
        assert_eq!(
            validate_loopback_endpoint("http://localhost:11434").unwrap(),
            "http://127.0.0.1:11434/v1"
        );
        assert_eq!(
            validate_loopback_endpoint("http://[::1]:8787/v1/").unwrap(),
            "http://[::1]:8787/v1"
        );
        for bad in [
            "https://127.0.0.1:8787/v1",
            "http://192.168.1.50:8787/v1",
            "http://user@127.0.0.1:8787/v1",
            "http://127.0.0.1:8787/v1?x=1",
            "http://127.0.0.1:0/v1",
        ] {
            assert!(validate_loopback_endpoint(bad).is_err(), "{bad}");
        }

        let (_d, p) = setup();
        let (ep, alias) = p
            .save_engine("http://localhost:11434/v1", "qwen2.5:7b")
            .unwrap();
        assert_eq!(ep, "http://127.0.0.1:11434/v1");
        assert_eq!(alias, "qwen2.5:7b");
        let loaded = p.settings().unwrap();
        assert_eq!(loaded.endpoint, "http://127.0.0.1:11434/v1");
        assert_eq!(loaded.model_alias, "qwen2.5:7b");
    }
}
