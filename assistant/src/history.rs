//! An explicitly opted-in bridge to app/src/state.rs. Only these files are
//! shared. A desktop-supplied history is never read again or appended here.
use crate::{
    cli::HistoryAction,
    config::{Paths, epoch, has_secret, model_safe, plain, read_limited, slug},
    engine::{Message, Reply},
    store::private_dir,
};
use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};

const READ_LIMIT: usize = 3 * 1024 * 1024;
const MAX_PAIRS: usize = 40;

#[derive(Serialize, Deserialize, Clone)]
struct Exchange {
    question: String,
    answer: String,
    when: u64,
}

pub fn contains_approval_code(text: &str) -> bool {
    text.split(|c: char| !c.is_ascii_hexdigit())
        .any(|word| word.len() == 32)
}

pub fn safe(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    text.len() <= 16384
        && !has_secret(text)
        && !contains_approval_code(text)
        && plain(text) == text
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
        .any(|p| lower.contains(p))
}
impl Exchange {
    fn shareable(&self) -> bool {
        safe(&self.question) && safe(&self.answer)
    }
}

pub fn retainable(text: &str, data: &Value) -> bool {
    data["preview"].is_null()
        && data["diagnostics"].is_null()
        && data["withheld"].is_null()
        && matches!(data["mode"].as_str(), Some("chat" | "model"))
        && data["evidence"].as_array().is_none_or(Vec::is_empty)
        && data["sources"].as_array().is_none_or(Vec::is_empty)
        && safe(text)
}

fn check_file(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(meta) => {
            ensure!(meta.is_file(), "Expected a regular history file");
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                ensure!(
                    meta.uid() == crate::host::euid() && meta.nlink() == 1,
                    "Unexpected owner or link in desktop history"
                );
            }
            Ok(true)
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e.into()),
    }
}
fn write_json(path: &Path, data: &impl Serialize) -> Result<()> {
    check_file(path)?;
    let dir = path.parent().context("Missing history directory")?;
    private_dir(dir)?;
    let mut tmp = tempfile::NamedTempFile::new_in(dir)?;
    let bytes = serde_json::to_vec(data)?;
    ensure!(
        bytes.len() <= READ_LIMIT,
        "Desktop history file exceeds 3 MiB"
    );
    tmp.write_all(&bytes)?;
    tmp.as_file().sync_all()?;
    tmp.persist(path)?;
    Ok(())
}

pub struct Shared {
    root: PathBuf,
    file: PathBuf,
    settings: PathBuf,
    project: String,
}

impl Shared {
    pub fn new(paths: &Paths, project: &str) -> Result<Self> {
        let project = slug(project)?;
        Ok(Self {
            file: paths.ui_state.join(format!("chat-{project}.json")),
            root: paths.ui_state.clone(),
            settings: paths.config.with_file_name("ui.json"),
            project,
        })
    }
    fn locked<T>(&self, operation: impl FnOnce() -> Result<T>) -> Result<T> {
        private_dir(&self.root)?;
        let lock_path = self.root.join("ui.lock");
        check_file(&lock_path)?;
        let mut options = fs::OpenOptions::new();
        options.create(true).write(true).truncate(false);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600).custom_flags(libc::O_NOFOLLOW);
        }
        let guard = options.open(lock_path)?;
        guard.lock()?;
        operation()
    }
    fn current(&self) -> Result<Value> {
        if !check_file(&self.settings)? {
            return Ok(json!({}));
        }
        let text = read_limited(&self.settings, READ_LIMIT)?;
        if text.is_empty() {
            return Ok(json!({}));
        }
        let data: Value = serde_json::from_str(&text).context("Invalid desktop settings")?;
        ensure!(data.is_object(), "Invalid desktop settings");
        Ok(data)
    }
    fn enabled(data: &Value) -> bool {
        data["keep_history"] == true
    }
    fn register(&self, settings: &mut Value) -> Result<bool> {
        if settings.get("projects").is_none() {
            settings["projects"] = json!([])
        }
        let projects = settings["projects"]
            .as_array_mut()
            .context("Invalid desktop project list")?;
        if projects.iter().any(|s| s == &self.project) {
            return Ok(false);
        }
        projects.push(json!(self.project));
        Ok(true)
    }
    fn rows(&self) -> Result<Vec<Exchange>> {
        if !check_file(&self.file)? {
            return Ok(vec![]);
        }
        let text = read_limited(&self.file, READ_LIMIT)?;
        if text.is_empty() {
            return Ok(vec![]);
        }
        let mut rows: Vec<Exchange> =
            serde_json::from_str(&text).context("Cannot open this project's history")?;
        if rows.len() > MAX_PAIRS {
            rows.drain(..rows.len() - MAX_PAIRS);
        }
        Ok(rows)
    }
    pub fn context(&self) -> Result<Vec<Message>> {
        self.locked(|| {
            ensure!(
                Self::enabled(&self.current()?),
                "History is off. Turn it on in desktop settings or run nautical history enable"
            );
            let mut messages = Vec::new();
            let mut size = 0;
            for pair in self
                .rows()?
                .into_iter()
                .rev()
                .filter(Exchange::shareable)
                .take(5)
            {
                let user = Message {
                    role: "user".into(),
                    content: model_safe(&pair.question),
                };
                let reply = Message {
                    role: "assistant".into(),
                    content: model_safe(&pair.answer),
                };
                size += serde_json::to_vec(&user)?.len() + serde_json::to_vec(&reply)?.len() + 2;
                if size > 8192 {
                    break;
                }
                messages.extend([reply, user]);
            }
            messages.reverse();
            Ok(messages)
        })
    }
    pub fn append(&self, query: &str, text: &str, data: &Value) -> Result<bool> {
        if !retainable(text, data) || !safe(query) {
            return Ok(false);
        }
        let pair = Exchange {
            question: query.trim().to_owned(),
            answer: text.into(),
            when: epoch() as u64,
        };
        self.locked(|| {
            // User may have revoked retention while the model was running.
            let mut config = self.current()?;
            if !Self::enabled(&config) {
                return Ok(false);
            }
            let mut rows = self.rows()?;
            rows.push(pair);
            if rows.len() > MAX_PAIRS {
                rows.drain(..rows.len() - MAX_PAIRS);
            }
            if self.register(&mut config)? {
                write_json(&self.settings, &config)?
            }
            write_json(&self.file, &rows)?;
            Ok(true)
        })
    }
    pub fn action(&self, action: HistoryAction) -> Result<Reply> {
        self.locked(|| self.action_locked(action))
    }

    fn action_locked(&self, action: HistoryAction) -> Result<Reply> {
        use HistoryAction::*;
        let mut config = self.current()?;
        if matches!(action, Enable | Disable) {
            config["keep_history"] = json!(action == Enable);
            if action == Enable {
                self.register(&mut config)?;
            }
            write_json(&self.settings, &config)?;
        }
        let enabled = Self::enabled(&config);
        let mut data = json!({
            "project": self.project,
            "enabled": enabled,
            "desktop_project": config["project"].as_str().unwrap_or("default")
        });
        let message = match action {
            Status => format!(
                "Desktop history is {}. Use --shared-history to include this project's saved conversation.",
                if enabled { "on" } else { "off" }
            ),
            Enable => "Desktop history enabled for all projects. CLI conversations still require --shared-history.".into(),
            Disable => "Desktop history disabled for all projects. Existing histories remain until cleared.".into(),
            Clear => {
                if check_file(&self.file)? {
                    fs::remove_file(&self.file)?;
                }
                format!("Cleared the saved conversation for {}.", self.project)
            }
            List => {
                let rows = self.rows()?.into_iter().filter(Exchange::shareable).collect::<Vec<_>>();
                data["entries"] = json!(rows);
                if rows.is_empty() {
                    format!("No saved conversation for {}.", self.project)
                } else {
                    rows.iter()
                        .map(|row| format!("You · {}\nAssistant · {}", row.question, row.answer))
                        .collect::<Vec<_>>()
                        .join("\n\n")
                }
            }
        };
        Ok((message, data))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rechecks_consent_and_omits_private_turns() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let paths = Paths {
            config: tmp.path().join("config/assistant"),
            data: tmp.path().join("data"),
            ui_state: tmp.path().join("state/ui"),
        };
        let shared = Shared::new(&paths, "red")?;
        shared.action(HistoryAction::Enable)?;
        let reply = json!({"mode":"model","evidence":[],"sources":[]});
        for blocked in [
            json!({"mode":"model","preview":{"id":"one"}}),
            json!({"mode":"model","sources":["doc-01"]}),
            json!({"mode":"model","evidence":[{"historical":true}]}),
            json!({"mode":"observation"}),
            json!({"mode":"offline"}),
        ] {
            assert!(!shared.append("hello", "world", &blocked)?)
        }
        for n in 0..42 {
            assert!(shared.append("hello", &format!("response {n}"), &reply)?);
        }
        assert_eq!(shared.rows()?.len(), 40);
        let context = shared.context()?;
        assert_eq!(context.len(), 10);
        assert_eq!(context[1].content, "response 37");
        assert_eq!(context[9].content, "response 41");
        shared.action(HistoryAction::Disable)?;
        assert!(!shared.append("hello", "after revocation", &reply)?);
        assert!(shared.context().is_err());
        assert_eq!(shared.rows()?.last().unwrap().answer, "response 41");
        #[cfg(unix)]
        {
            let protected = paths.data;
            fs::write(&protected, b"original")?;
            shared.action(HistoryAction::Clear)?;
            std::os::unix::fs::symlink(&protected, &shared.file)?;
            assert!(shared.action(HistoryAction::Clear).is_err());
            assert_eq!(fs::read(&protected)?, b"original");
        }
        Ok(())
    }
}
