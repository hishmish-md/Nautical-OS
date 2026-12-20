//! Only typed requests reach the assistant. No process accepts model text as an executable.
use crate::state::{Exchange, context};
use serde::Deserialize;
use serde_json::Value;
use std::{
    io::{Read, Write},
    process::{Child, Command, Stdio},
    sync::{
        Arc,
        atomic::{AtomicU8, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

#[derive(Debug, Clone, Deserialize)]
pub struct Preview {
    pub id: String,
    pub description: String,
    pub action: String,
    pub target: String,
    pub executable: bool,
    pub expires_at: u64,
}
impl Preview {
    pub fn may_approve(&self, now: u64) -> bool {
        self.executable
            && now < self.expires_at
            && self.id.len() <= 128
            && self
                .id
                .as_bytes()
                .first()
                .is_some_and(u8::is_ascii_alphanumeric)
            && self
                .id
                .bytes()
                .all(|x| x.is_ascii_alphanumeric() || b"_-".contains(&x))
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct Reply {
    pub ok: bool,
    pub message: String,
    #[serde(default)]
    pub data: Value,
}

impl Reply {
    pub fn error(message: impl Into<String>) -> Reply {
        Self {
            ok: false,
            message: message.into(),
            data: Value::Null,
        }
    }
    // Errors may legitimately carry data:null. Never infer actions from the
    // model's words, URLs or text that looks like a structured response.
    pub fn recovery(&self) -> Option<Recovery> {
        if !self.ok || self.data["mode"] == "offline" {
            Some(Recovery::LocalTools)
        } else if self.data["mode"] == "observation" && self.data["reason"] == "manual_unavailable"
        {
            Some(Recovery::Manuals)
        } else {
            None
        }
    }
    pub fn guide_id(&self) -> Option<&str> {
        if !self.ok
            || !matches!(self.data["mode"].as_str(), Some("observation" | "offline"))
            || self.data["reason"] != "quick_reference"
            || self.data["decision"] != "answer"
            || self.data["applied"] != false
            || !self.data["preview"].is_null()
        {
            return None;
        }
        self.data["guide_id"]
            .as_str()
            .filter(|id| crate::reference::valid_id(id))
    }
    pub fn retainable(&self) -> bool {
        self.ok
            && self.data["preview"].is_null()
            && self.data["diagnostics"].is_null()
            && self.data["withheld"].is_null()
            && matches!(self.data["mode"].as_str(), Some("chat" | "model"))
            && ["evidence", "sources"].iter().all(|key| {
                let field = &self.data[*key];
                field.is_null() || field.as_array().is_some_and(Vec::is_empty)
            })
            && !self
                .message
                .to_ascii_lowercase()
                .contains("confirmation code")
    }
    pub fn preview(&self) -> Option<Preview> {
        if !self.ok {
            return None;
        }
        serde_json::from_value(self.data.get("preview")?.clone()).ok()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Recovery {
    LocalTools,
    Manuals,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Scope {
    Project(String),
    Shared,
    Machine,
}
impl Scope {
    pub fn name(&self) -> &str {
        match self {
            Self::Project(name) => name,
            Self::Shared => "global",
            Self::Machine => "machine",
        }
    }
}

#[derive(Clone, Copy)]
pub enum Diagnostic {
    Run { save: bool, explain: bool },
    Compare,
}

#[derive(Clone, Copy)]
pub enum Memory<'a> {
    List,
    Add(&'a str),
    Edit(u64, &'a str),
    Delete(u64),
    Clear,
    Export,
}

pub const MANUAL_PAGE: usize = 8;
pub const MANUAL_LIMIT: usize = 12_000;

// Inputs can include private prompts, notes or folder paths. Do not log jobs.
pub struct Job {
    program: &'static str,
    args: Vec<String>,
    input: Option<Vec<u8>>,
    parse_json: bool,
    timeout: Duration,
}

#[derive(Default, Clone)]
pub struct Stop(Arc<AtomicU8>);

impl Stop {
    pub fn cancel(&self) {
        self.0.fetch_max(1, Ordering::Relaxed);
    }
    pub fn abort(&self) {
        self.0.store(2, Ordering::Relaxed);
    }
    pub fn cancelled(&self) -> bool {
        self.0.load(Ordering::Relaxed) != 0
    }
    pub fn aborted(&self) -> bool {
        self.0.load(Ordering::Relaxed) == 2
    }
}

impl Job {
    fn plain(program: &'static str, args: &[&str]) -> Self {
        Self {
            program,
            args: args.iter().map(|s| s.to_string()).collect(),
            input: None,
            parse_json: false,
            timeout: Duration::from_secs(90),
        }
    }

    fn service(args: &[&str]) -> Self {
        let mut job = Self::plain("nautical", args);
        job.args.insert(0, "--json".into());
        job.parse_json = true;
        job.timeout = Duration::from_secs(600);
        job
    }

    pub fn ask(project: &str, query: &str, history: &[Exchange]) -> Self {
        let mut j = Self::service(&["ask"]);
        j.scope(Some(project));
        j.args.push("--request-stdin".into());
        j.input = Some(
            serde_json::json!({"query":query,"history":context(history)})
                .to_string()
                .into_bytes(),
        );
        j
    }

    pub fn decide(project: &str, id: &str, approve: bool) -> Self {
        let mut j = Self::service(&[if approve { "approve" } else { "cancel" }]);
        j.scope(Some(project));
        if approve {
            j.args.push("--confirm".into());
        }
        j.args.extend(["--".into(), id.into()]);
        j
    }
    fn scope(&mut self, project: Option<&str>) {
        match project {
            Some(name) if name.starts_with('-') => self.args.push(format!("--project={name}")),
            Some(name) => self.args.extend(["--project".into(), name.into()]),
            None => self.args.push("--global".into()),
        }
    }

    pub fn memory(project: &Scope, action: Memory<'_>) -> Self {
        let name = match action {
            Memory::List => "list",
            Memory::Add(_) => "add",
            Memory::Edit(_, _) => "edit",
            Memory::Delete(_) => "delete",
            Memory::Clear => "clear",
            Memory::Export => "export",
        };
        let mut j = Self::service(&["memory", name]);
        match project {
            Scope::Project(name) => j.scope(Some(name)),
            Scope::Shared => j.scope(None),
            Scope::Machine => j.args.push("--machine".into()),
        }
        if let Memory::Edit(id, _) | Memory::Delete(id) = action {
            j.args.extend(["--id".into(), id.to_string()]);
        }
        if let Memory::Add(text) | Memory::Edit(_, text) = action {
            j.args.push("--stdin".into());
            j.input = Some(text.as_bytes().to_vec());
        }
        j
    }

    pub fn diagnose(
        flag: &str,
        action: Diagnostic,
        project: &str,
        service: &str,
    ) -> Result<Self, &'static str> {
        if !matches!(
            flag,
            "--quick"
                | "--full"
                | "--gpu"
                | "--storage"
                | "--docker"
                | "--desktop"
                | "--boot"
                | "--security"
                | "--last"
        ) {
            return Err("Select a diagnostic mode.");
        }
        let mut j = Self::service(&["diagnose", flag]);
        if !project.is_empty() || !service.is_empty() {
            if !matches!(flag, "--full" | "--docker") {
                return Err("Compose filters only apply to Docker and Full reports.");
            }
            if project.is_empty() {
                return Err("Enter a Compose project to filter by service.");
            }
            if !crate::state::is_project(project)
                || project.starts_with('-')
                || project.contains('.')
                || project.bytes().any(|b| b.is_ascii_uppercase())
            {
                return Err(
                    "Use up to 64 lowercase letters, digits, underscores or dashes for the Compose project. A leading dash is invalid.",
                );
            }
            j.args.extend(["--project".into(), project.into()]);
            if !service.is_empty() {
                if !crate::state::is_project(service) || service.starts_with('-') {
                    return Err(
                        "Use up to 64 letters, digits, dots, underscores or dashes for the service. A leading dash is invalid.",
                    );
                }
                j.args.extend(["--service".into(), service.into()]);
            }
        }
        match action {
            Diagnostic::Compare if flag == "--last" => {
                return Err("Select a live check to compare with the saved report.");
            }
            Diagnostic::Compare => j.args.push("--compare".into()),
            Diagnostic::Run { save, explain } => {
                if save && flag != "--last" {
                    j.args.push("--save".into());
                }
                if explain {
                    j.args.push("--explain".into());
                }
            }
        }
        Ok(j)
    }
    pub fn status() -> Self {
        Self::service(&["status"])
    }
    pub fn operations() -> Self {
        Self::service(&["operations"])
    }
    pub fn audit(project: &str) -> Self {
        let mut j = Self::service(&["audit"]);
        j.scope(Some(project));
        j
    }
    pub fn guide() -> Self {
        // The complete built-in guide is returned in a single read. The desktop
        // filter and selected topic never become assistant arguments.
        let mut job = Self::service(&["guide"]);
        job.timeout = Duration::from_secs(10);
        job
    }
    pub fn docs_discover(query: &str, offset: usize) -> Result<Self, &'static str> {
        if query.len() > 256
            || query.chars().any(char::is_control)
            || query.split_whitespace().count() > 16
        {
            return Err("Use one line with up to 16 words and 256 bytes.");
        }
        if offset > MANUAL_LIMIT || !offset.is_multiple_of(MANUAL_PAGE) {
            return Err("Choose Find to start a new list.");
        }
        let mut job = Self::service(&[
            "docs",
            "discover",
            "--stdin",
            "--limit",
            &MANUAL_PAGE.to_string(),
            "--offset",
            &offset.to_string(),
        ]);
        // Even an empty query is an explicit stdin request to browse by name.
        job.input = Some(query.as_bytes().to_vec());
        job.timeout = Duration::from_secs(45);
        Ok(job)
    }
    pub fn docs_search(query: &str) -> Self {
        let mut j = Self::service(&["docs", "search", "--stdin"]);
        j.input = Some(query.as_bytes().to_vec());
        j
    }
    pub fn docs_sources() -> Self {
        Self::service(&["docs", "sources"])
    }
    pub fn docs_read(id: &str) -> Self {
        Self::service(&["docs", "read", "--", id])
    }
    pub fn docs_forget(id: &str) -> Self {
        Self::service(&["docs", "forget", "--", id])
    }
    pub fn docs_validate(path: &str) -> Self {
        Self::service(&["docs", "validate", "--", path])
    }
    pub fn docs_index(tool: &str) -> Self {
        Self::service(&["docs", "index", "--", tool])
    }
    pub fn docs_import(path: &str) -> Self {
        Self::service(&["docs", "import", "--", path])
    }
    pub fn docs_fetch(tool: &str, version: &str, url: &str) -> Self {
        Self::service(&[
            "docs",
            "fetch",
            "--tool",
            tool,
            "--version",
            version,
            "--",
            url,
        ])
    }
    pub fn project_inventory(
        project: &str,
        folder: &std::path::Path,
        expected: Option<&str>,
    ) -> Option<Self> {
        let input = folder.as_os_str().as_encoded_bytes();
        if !crate::state::is_project(project)
            || !folder.is_absolute()
            || folder.parent().is_none()
            || folder
                .components()
                .any(|c| c == std::path::Component::ParentDir)
            || input.len() > 4095
            || input.iter().any(u8::is_ascii_control)
        {
            return None;
        }
        let mut job = Self::service(&["memory", "scan"]);
        job.program = "/usr/bin/nautical";
        job.scope(Some(project));
        job.args.push("--path-stdin".into());
        job.input = Some(input.to_vec());
        // A preview is read-only. Saving always binds this second request to
        // the reviewed directory identity, project and marker set.
        if let Some(hash) = expected {
            if hash.len() != 64
                || !hash
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
            {
                return None;
            }
            job.args.extend([
                "--save".into(),
                "--ttl-days".into(),
                "7".into(),
                "--expect".into(),
                hash.into(),
            ]);
        }
        job.timeout = Duration::from_secs(20);
        Some(job)
    }

    pub fn snapshot() -> Self {
        Self::service(&["memory", "snapshot", "--machine"])
    }
    pub fn overview() -> Self {
        Self::service(&["memory", "overview"])
    }
    pub fn project_map() -> Self {
        Self::service(&["memory", "map"])
    }
    pub fn expire(mut self, days: u32) -> Self {
        if days > 0 {
            self.args.extend(["--ttl-days".into(), days.to_string()]);
        }
        self
    }
    pub fn model(args: &[&str]) -> Self {
        let mut j = Self::plain("nautical-model", args);
        j.timeout = Duration::from_secs(match args.first().copied() {
            Some("pull") => 3600,
            Some("start" | "import") => 1200,
            _ => 30,
        });
        j
    }

    pub fn model_pull(args: &[&str], token: Option<&str>) -> Self {
        let mut owned: Vec<String> = args.iter().map(|s| (*s).to_owned()).collect();
        let token_trimmed = token.map(str::trim).filter(|s| !s.is_empty());
        if token_trimmed.is_some() {
            owned.push("--token-stdin".into());
        }
        Self {
            program: "nautical-model",
            args: owned,
            input: token_trimmed.map(|t| format!("{t}\n").into_bytes()),
            parse_json: false,
            timeout: Duration::from_secs(3600),
        }
    }
    pub fn theme(night: bool) -> Self {
        Self::plain(
            "nautical-theme",
            &[if night { "twilight" } else { "light" }],
        )
    }
    pub fn timer(enable: Option<bool>) -> Self {
        let mut args = vec!["--user"];
        match enable {
            Some(true) => args.extend(["enable", "--now"]),
            Some(false) => args.extend(["disable", "--now"]),
            None => args.push("is-enabled"),
        }
        args.push("nautical-diagnostics.timer");
        Self::plain("systemctl", &args)
    }
    pub fn speak(answer: &str) -> Self {
        let mut j = Self::plain("espeak-ng", &["-v", "en", "--stdin"]);
        j.input = Some(answer.chars().take(2500).collect::<String>().into_bytes());
        j.timeout = Duration::from_secs(300);
        j
    }

    pub fn voice(mode: &str) -> Self {
        let mut j = Self::plain("nautical-voice", &[mode]);
        j.timeout = Duration::from_secs(if mode == "wake" { 1800 } else { 90 });
        j
    }

    fn decode(&self, success: bool, stdout: &str, stderr: &str) -> Reply {
        if self.parse_json
            && let Ok(mut reply) = serde_json::from_str::<Reply>(stdout)
        {
            reply.ok &= success;
            if reply.message.is_empty() && !reply.ok {
                reply.message = "The request failed.".into();
            }
            return reply;
        }
        let text = if !success && !stderr.trim().is_empty() {
            stderr.trim()
        } else {
            stdout.trim()
        };
        if !success {
            let text = if self.program == "nautical-model"
                && self.args.first().is_some_and(|a| a == "pull")
            {
                text.strip_prefix("error: service error: ").unwrap_or(text)
            } else {
                text
            };
            return Reply::error(if text.is_empty() {
                format!("{} exited without completing the request.", self.program)
            } else {
                text.into()
            });
        }
        if self.parse_json {
            return Reply::error(
                "The installed assistant returned an incompatible response. Update the assistant package.",
            );
        }
        Reply {
            ok: true,
            message: text.into(),
            data: Value::Null,
        }
    }

    pub fn run(self, stop: Stop) -> Reply {
        if stop.cancelled() {
            return Reply::error("Cancelled.");
        }
        let mut command = Command::new(self.program);
        let voice = self.program == "nautical-voice";
        command
            .args(&self.args)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .stdin(if self.input.is_some() || voice {
                Stdio::piped()
            } else {
                Stdio::null()
            });
        let mut child = match command.spawn() {
            Ok(v) => v,
            Err(e) => {
                return Reply::error(if e.kind() == std::io::ErrorKind::NotFound {
                    match self.program {
                        "nautical" | "/usr/bin/nautical" => "The Nautical assistant is not installed. Install the assistant package to use this feature.",
                        "nautical-model" => "The local model manager is not installed.",
                        "nautical-voice" => "The Nautical voice helper is unavailable.",
                        "espeak-ng" => "Install eSpeak NG for offline speech.",
                        "nautical-theme" => "The app theme changed. The desktop theme helper is unavailable.",
                        _ => "This component is not installed.",
                    }
                    .to_string()
                } else {
                    format!("Could not start {}. {e}", self.program)
                });
            }
        };
        let out = reader(child.stdout.take().unwrap());
        let err = reader(child.stderr.take().unwrap());
        if let Some(input) = self.input.as_ref() {
            let Some(mut pipe) = child.stdin.take() else {
                return kill(&mut child, "Input pipe unavailable.");
            };
            if pipe.write_all(input).is_err() {
                return kill(&mut child, "Service closed the input pipe.");
            }
        }
        let start = Instant::now();
        let mut finish = None;
        let success = loop {
            match child.try_wait() {
                Ok(Some(v)) => break v.success(),
                Ok(None) => {}
                Err(_) => return kill(&mut child, "Cannot determine the process status."),
            }
            if start.elapsed() > self.timeout {
                return kill(
                    &mut child,
                    "The request timed out. Check its status before retrying.",
                );
            }
            if stop.cancelled() {
                if !voice {
                    return kill(
                        &mut child,
                        "Request stopped. Check the current state before retrying.",
                    );
                }
                if stop.aborted() {
                    return kill(&mut child, "Recording discarded.");
                }
                if finish.is_none() {
                    if let Some(mut pipe) = child.stdin.take() {
                        let _ = pipe.write_all(b"stop\n");
                    }
                    finish = Some(Instant::now());
                }
                if finish.is_some_and(|t| t.elapsed() > Duration::from_secs(45)) {
                    return kill(&mut child, "Voice capture stopped.");
                }
            }
            thread::sleep(Duration::from_millis(35));
        };
        let stdout = out.recv_timeout(Duration::from_secs(2)).unwrap_or_default();
        let stderr = err.recv_timeout(Duration::from_secs(2)).unwrap_or_default();
        self.decode(success, &stdout, &stderr)
    }
}

fn kill(child: &mut Child, msg: &str) -> Reply {
    let _ = child.kill();
    let _ = child.wait();
    Reply::error(msg)
}

fn reader(mut source: impl Read + Send + 'static) -> std::sync::mpsc::Receiver<String> {
    let (send, recv) = std::sync::mpsc::channel();
    thread::spawn(move || {
        let mut buf = Vec::new();
        let _ = (&mut source).take(2 * 1024 * 1024).read_to_end(&mut buf);
        let _ = send.send(String::from_utf8_lossy(&buf).replace('\0', ""));
        let _ = std::io::copy(&mut source, &mut std::io::sink());
    });
    recv
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn download_errors_display_the_recovery_advice_without_nested_prefixes() {
        let pull = Job::model_pull(&["pull", "light-3b"], None);
        let message = "error: service error: Check your connection.";
        assert_eq!(
            pull.decode(false, "", message).message,
            "Check your connection."
        );
        assert_eq!(
            Job::model(&["start"]).decode(false, "", message).message,
            message
        );
    }

    #[test]
    fn diagnostic_comparison_is_an_independent_read_only_operation() {
        for mode in [
            "--quick",
            "--full",
            "--gpu",
            "--storage",
            "--docker",
            "--desktop",
            "--boot",
            "--security",
        ] {
            let job = Job::diagnose(mode, Diagnostic::Compare, "", "").unwrap();
            assert_eq!(job.args, ["--json", "diagnose", mode, "--compare"]);
            assert!(job.input.is_none());
        }
        assert!(Job::diagnose("--last", Diagnostic::Compare, "", "").is_err());
        assert!(Job::diagnose("--save", Diagnostic::Compare, "", "").is_err());
        let last = Job::diagnose(
            "--last",
            Diagnostic::Run {
                save: true,
                explain: true,
            },
            "",
            "",
        )
        .unwrap();
        assert_eq!(last.args, ["--json", "diagnose", "--last", "--explain"]);
    }

    #[test]
    fn compose_filters_must_match_between_diagnostic_runs() {
        let run = Diagnostic::Run {
            save: true,
            explain: true,
        };
        for mode in ["--full", "--docker"] {
            let saved = Job::diagnose(mode, run, "harbor_2", "web.1").unwrap();
            let compared = Job::diagnose(mode, Diagnostic::Compare, "harbor_2", "web.1").unwrap();
            assert_eq!(
                compared.args,
                [
                    "--json",
                    "diagnose",
                    mode,
                    "--project",
                    "harbor_2",
                    "--service",
                    "web.1",
                    "--compare"
                ]
            );
            assert_eq!(compared.args[..7], saved.args[..7]);
            assert_eq!(saved.args[7..], ["--save", "--explain"]);
        }
        for (project, service) in [
            ("", "db"),
            ("Harbor", ""),
            ("project.name", ""),
            ("--save", ""),
            ("ok", "--explain"),
            ("ok", "two words"),
        ] {
            assert!(Job::diagnose("--docker", Diagnostic::Compare, project, service).is_err());
        }
        assert!(Job::diagnose("--boot", run, "web", "db").is_err());
        assert!(Job::diagnose("--security", run, "web", "db").is_err());
    }
    #[test]
    fn privacy() {
        let job = Job::ask("demo", "test private query", &[]);
        assert!(!job.args.join(" ").contains("private"));
        assert_eq!(
            serde_json::from_slice::<Value>(&job.input.unwrap()).unwrap()["query"],
            "test private query"
        );
        let j = Job::memory(&Scope::Shared, Memory::Edit(42, "a private preference"));
        assert_eq!(
            j.args,
            [
                "--json", "memory", "edit", "--global", "--id", "42", "--stdin"
            ]
        );
        assert!(j.input.is_some());
    }
    #[test]
    fn ask_errors_keep_the_cli_message_and_never_become_approvals() {
        let ask = Job::ask("demo", "test", &[]);
        let error = ask.decode(false, r#"{"ok":false,"message":"Could not parse the reply.\nReview the local model.","data":null}"#, "ignored");
        assert!(!error.ok && !error.retainable() && error.preview().is_none());
        assert_eq!(
            error.message,
            "Could not parse the reply.\nReview the local model."
        );
        assert_eq!(error.recovery(), Some(Recovery::LocalTools));

        let failure = ask.decode(false, r#"{"ok":true,"message":"Failed","data":{"preview":{"id":"abc","description":"x","action":"x","target":"x","executable":true,"expires_at":555}}}"#, "");
        assert!(failure.preview().is_none());
        assert_eq!(failure.recovery(), Some(Recovery::LocalTools));
        let mut reply = Reply {
            ok: true,
            message: "manual_unavailable".into(),
            data: serde_json::json!({"mode":"chat"}),
        };
        assert_eq!(reply.recovery(), None);
        reply.data = serde_json::json!({"mode":"offline"});
        assert_eq!(reply.recovery(), Some(Recovery::LocalTools));
        reply.data = serde_json::json!({"mode":"observation","reason":"manual_unavailable"});
        assert_eq!(reply.recovery(), Some(Recovery::Manuals));
        reply.data = serde_json::json!({"mode":"observation","decision":"clarify"});
        assert_eq!(reply.recovery(), None);
    }
    #[test]
    fn reference_navigation_requires_structured_topic_metadata() {
        let mut reply = Reply {
            ok: true,
            message: "Nautical quick reference · Example · other-topic".into(),
            data: serde_json::json!({"mode":"observation", "reason":"quick_reference",
                "decision":"answer","applied":false,"preview":null,"guide_id":"cargo-lockfile"}),
        };
        assert_eq!(reply.guide_id(), Some("cargo-lockfile"));
        assert!(!reply.retainable());
        for (key, value) in [
            ("mode", serde_json::json!("model")),
            ("reason", serde_json::json!("manual_excerpt")),
            ("decision", serde_json::json!("clarify")),
            ("applied", serde_json::json!(true)),
            ("preview", serde_json::json!({})),
            ("guide_id", serde_json::json!("foo --voice")),
        ] {
            let mut other = reply.clone();
            other.data[key] = value;
            assert!(other.guide_id().is_none());
        }
        reply.ok = false;
        assert!(reply.guide_id().is_none());
    }
    #[test]
    fn sensitive_results_never_retained() {
        let mut msg = Reply {
            ok: true,
            message: "Hello".into(),
            data: serde_json::json!({"mode":"model"}),
        };
        assert!(msg.retainable());
        for data in [
            serde_json::json!({"mode":"offline"}),
            serde_json::json!({"mode":"model","preview":{"id":"abc"}}),
            serde_json::json!({"mode":"model","diagnostics":{}}),
            serde_json::json!({"mode":"model","evidence":[{"result":"current observation"}]}),
            serde_json::json!({"mode":"model","sources":["doc-sample"]}),
            serde_json::json!({"mode":"model","withheld":"unsupported_action_claim"}),
        ] {
            msg.data = data;
            assert!(!msg.retainable());
        }
        msg.data = serde_json::json!({"mode":"chat"});
        msg.message = "Confirmation code sample".into();
        assert!(!msg.retainable());
    }
    #[test]
    fn quick_reference_has_no_user_input_or_topic_arguments() {
        let job = Job::guide();
        assert_eq!(job.program, "nautical");
        assert_eq!(job.args, ["--json", "guide"]);
        assert!(job.input.is_none() && job.parse_json);
        assert_eq!(job.timeout, Duration::from_secs(10));
    }
    #[test]
    fn manual_finder_keeps_queries_off_the_command_line() {
        let job = Job::docs_discover("--private search", 16).unwrap();
        assert_eq!(job.program, "nautical");
        assert_eq!(
            job.args,
            [
                "--json", "docs", "discover", "--stdin", "--limit", "8", "--offset", "16"
            ]
        );
        assert_eq!(job.input.unwrap(), b"--private search");
        let browse = Job::docs_discover("", 0).unwrap();
        assert_eq!(browse.input, Some(Vec::new()));
        assert_eq!(browse.timeout, Duration::from_secs(45));
        for bad in [
            "x".repeat(257),
            "a ".repeat(17),
            "a\nb".into(),
            "a\0b".into(),
        ] {
            assert!(Job::docs_discover(&bad, 0).is_err());
        }
        assert!(Job::docs_discover("ok", 9).is_err());
        assert!(Job::docs_discover("ok", MANUAL_LIMIT + MANUAL_PAGE).is_err());
    }

    #[test]
    fn scoped_notes() {
        let job = Job::memory(&Scope::Machine, Memory::List);
        assert_eq!(job.args, ["--json", "memory", "list", "--machine"]);
        let j = Job::memory(&Scope::Project("-example".into()), Memory::Add("note")).expire(7);
        assert_eq!(
            j.args,
            [
                "--json",
                "memory",
                "add",
                "--project=-example",
                "--stdin",
                "--ttl-days",
                "7"
            ]
        );
        let job = Job::docs_search("search term");
        assert_eq!(job.input.unwrap(), b"search term");
        assert!(!job.args.join(" ").contains("search term"));
        let stop = Stop::default();
        stop.abort();
        stop.cancel();
        assert!(stop.aborted());
    }
    #[test]
    fn project_folder_uses_stdin_and_requires_a_preview_to_save() {
        use std::path::Path;
        let path = Path::new("/fixture/private folder");
        let preview = Job::project_inventory("-demo", path, None).unwrap();
        assert_eq!(preview.program, "/usr/bin/nautical");
        assert_eq!(
            preview.args,
            [
                "--json",
                "memory",
                "scan",
                "--project=-demo",
                "--path-stdin"
            ]
        );
        assert_eq!(preview.input.unwrap(), b"/fixture/private folder");
        let hash = "a".repeat(64);
        let saved = Job::project_inventory("paper", path, Some(&hash)).unwrap();
        assert_eq!(
            saved.args,
            [
                "--json",
                "memory",
                "scan",
                "--project",
                "paper",
                "--path-stdin",
                "--save",
                "--ttl-days",
                "7",
                "--expect",
                hash.as_str()
            ]
        );
        assert!(!saved.args.join(" ").contains("private"));
        for bad in ["", "relative", "/", "/tmp/../etc", "/folder\n"] {
            assert!(Job::project_inventory("paper", Path::new(bad), None).is_none());
        }
        assert!(Job::project_inventory("paper", path, Some("--force")).is_none());
    }

    #[test]
    fn approval() {
        let j = Job::ask("demo", "ask", &[]);
        let good = serde_json::json!({"ok":true,"message":"Preview only.","data":{"preview":{"id":"23","action":"preview","target":"demo","description":"Example","executable":true,"expires_at":120}}}).to_string();
        assert!(
            j.decode(true, &good, "")
                .preview()
                .unwrap()
                .may_approve(119)
        );
        assert!(
            !j.decode(true, &good, "")
                .preview()
                .unwrap()
                .may_approve(121)
        );
        assert!(j.decode(false, &good, "").preview().is_none());
        assert!(j.decode(true, "yes", "").preview().is_none());
        let forged = good.replace("\"23\"", "\"--help\"");
        assert!(
            !j.decode(true, &forged, "")
                .preview()
                .unwrap()
                .may_approve(110)
        );
        assert_eq!(
            Job::decide("demo", "--help", true).args,
            [
                "--json",
                "approve",
                "--project",
                "demo",
                "--confirm",
                "--",
                "--help"
            ]
        );
    }
}
