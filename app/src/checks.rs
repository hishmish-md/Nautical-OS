//! On-demand checks are read-only. Treat each report as a single observation,
//! separate from installation, runtime control and permission decisions.
mod process;
pub(crate) mod update;

use serde::Deserialize;
use serde_json::{Map, Value};
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Model,
    Hardware,
}

#[derive(Debug, PartialEq)]
pub struct Report {
    pub headline: &'static str,
    pub caution: bool,
    pub summary: String,
    pub observations: Vec<(&'static str, String)>,
    pub details: Vec<String>,
    pub limits: &'static str,
    pub review_chat: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Issue {
    Unavailable,
    Cancelled,
    Timeout,
    Failed,
    Invalid,
}

impl Kind {
    pub fn program(self) -> &'static str {
        match self {
            Self::Model => "/usr/bin/nautical-model",
            Self::Hardware => "/usr/bin/nautical-hardware-check",
        }
    }

    pub const SECONDS: u64 = 105;

    pub fn error(self, issue: Issue) -> &'static str {
        match (self, issue) {
            (_, Issue::Cancelled) => "Check cancelled. No result was kept.",
            (_, Issue::Timeout) => {
                "The check timed out. No result was verified. Try again when the system is less busy."
            }
            (Self::Model, Issue::Unavailable) => {
                "The model manager is unavailable. Check the nautical-model package."
            }
            (Self::Hardware, Issue::Unavailable) => {
                "The optional hardware checker is unavailable. Check the nautical-hardware-check package."
            }
            (Self::Model, Issue::Invalid) => {
                "Unrecognized model report. Check that nautical-model supports check --json and matches this app."
            }
            (Self::Hardware, Issue::Invalid) => {
                "Unrecognized hardware report. Check that nautical-hardware-check matches this app."
            }
            (Self::Model, Issue::Failed) => {
                "The model check did not finish. Refresh server status and check that the model manager supports this test."
            }
            (Self::Hardware, Issue::Failed) => {
                "The hardware check did not finish. Retry from a regular Nautical desktop session."
            }
        }
    }

    fn decode(self, exit: i32, bytes: &[u8]) -> Result<Report, Issue> {
        std::str::from_utf8(bytes).map_err(|_| Issue::Invalid)?;
        match self {
            Self::Model => serde_json::from_slice::<Model>(bytes)
                .map_err(|_| Issue::Invalid)?
                .report(exit),
            Self::Hardware => serde_json::from_slice::<Hardware>(bytes)
                .map_err(|_| Issue::Invalid)?
                .report(exit),
        }
    }
}

#[derive(Deserialize, Debug, PartialEq)]
#[serde(rename_all = "snake_case")]
enum Recommendation {
    Offline,
    Incompatible,
    ChatOnly,
    Candidate,
}

#[derive(Deserialize)]
struct Model {
    schema: u32,
    ready: bool,
    chat: bool,
    structured: bool,
    tools: bool,
    elapsed_ms: u64,
    recommendation: Recommendation,
    results: Vec<serde::de::IgnoredAny>,
}

impl Model {
    fn report(self, exit: i32) -> Result<Report, Issue> {
        use Recommendation::*;
        if self.schema != 1
            || self.results.len() > 16
            || self.elapsed_ms > Kind::SECONDS * 1000
            || (self.tools && !self.structured)
            || (!self.ready && (self.chat || self.structured || self.tools))
        {
            return Err(Issue::Invalid);
        }
        let expected = if !self.ready && self.recommendation == Offline {
            Offline
        } else if !self.chat {
            Incompatible
        } else if self.structured && self.tools {
            Candidate
        } else {
            ChatOnly
        };
        if self.recommendation != expected {
            return Err(Issue::Invalid);
        }
        if exit != 0 && !matches!(expected, Offline | Incompatible) {
            return Err(Issue::Failed);
        }
        let (headline, summary) = match expected {
            Offline => (
                "Model not ready",
                "The server may still be loading or busy. Start the model if it is stopped, wait for Running and try the check again.",
            ),
            Incompatible if !self.ready => (
                "Incompatible local endpoint",
                "Could not confirm the nautical model alias. Review the local server and provider before retrying.",
            ),
            Incompatible => (
                "Chat sample unsuccessful",
                "The local model alias was found, but the chat sample failed. Review the model and provider before retrying.",
            ),
            ChatOnly => (
                "Chat only recommended",
                "The model answered a chat request. To disable model-requested operations, turn on Chat only and choose Save settings.",
            ),
            Candidate => (
                "All three samples passed",
                "This model is a candidate for the assistant. Continue to review each proposed operation.",
            ),
        };
        let mark = |passed| if passed { "Passed" } else { "Unconfirmed" };
        let mut observations = Vec::new();
        if self.ready {
            observations.push(("Chat", mark(self.chat).into()));
            observations.push(("Structured reply", mark(self.structured).into()));
            observations.push(("Tool decisions", mark(self.tools).into()));
        }
        observations.push((
            "Elapsed",
            format!("{:.1} s", self.elapsed_ms as f64 / 1000.0),
        ));
        Ok(Report {
            headline,
            caution: matches!(expected, Incompatible | Offline),
            summary: summary.into(),
            observations,
            details: Vec::new(),
            limits: "A short sample cannot establish accuracy or safety. No tool ran and no settings or permissions changed.",
            review_chat: matches!(expected, ChatOnly | Candidate),
        })
    }
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "lowercase")]
enum Status {
    Fail,
    Warn,
    Skip,
    Pass,
}

#[derive(Deserialize)]
struct Counts {
    pass: usize,
    warn: usize,
    fail: usize,
    skip: usize,
}

#[derive(Deserialize)]
struct Evidence {
    status: Status,
    message: String,
    evidence: Map<String, Value>,
}

#[derive(Deserialize)]
struct Hardware {
    schema: String,
    mode: String,
    result: String,
    counts: Counts,
    checks: BTreeMap<String, Evidence>,
    #[serde(rename = "packages")]
    _packages: BTreeMap<String, Option<String>>,
    #[serde(rename = "manual")]
    _manual: BTreeMap<String, String>,
}

#[derive(Deserialize)]
struct Gpu {
    model: String,
    total_mib: u64,
    free_mib: u64,
    after_desktop_reserve_mib: u64,
    light_memory_gate: bool,
    full_memory_gate: bool,
}

fn gib(mib: u64) -> String {
    format!("{:.1} GiB", mib as f64 / 1024.0)
}

impl Gpu {
    fn summary(self, driver_ok: bool) -> Result<String, Issue> {
        let remaining = self.free_mib.saturating_sub(1024);
        if !(1..=9_999_999).contains(&self.total_mib) || self.free_mib > self.total_mib {
            return Err(Issue::Invalid);
        }
        // Mirror the default runtime budget, including existing use and transient allocations.
        let limit = remaining.min(self.total_mib * 85 / 100);
        let committed = self.total_mib - self.free_mib + 256;
        let light = limit.min(4352).min(8192_u64.saturating_sub(committed));
        let full = limit.min(8192).min(12288_u64.saturating_sub(committed));
        if self.after_desktop_reserve_mib != remaining
            || self.light_memory_gate != (light >= 3840)
            || self.full_memory_gate != (full >= 7168)
        {
            return Err(Issue::Invalid);
        }
        let name = if !self.model.is_empty()
            && self.model.len() <= 40
            && self
                .model
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b' ')
        {
            self.model.as_str()
        } else {
            "NVIDIA"
        };
        let estimate = if !driver_ok {
            "Review the driver before considering GPU inference."
        } else {
            match (self.light_memory_gate, self.full_memory_gate) {
                (true, true) => "Light and Full fit their default GPU budgets.",
                (true, false) => "Only Light fits its default GPU budget.",
                (false, true) => "Only Full fits. Light has a smaller GPU budget.",
                (false, false) => "Neither profile fits its default GPU budget.",
            }
        };
        Ok(format!(
            "{name}  ·  {} free of {}. {} after a 1 GiB desktop reserve. {estimate}",
            gib(self.free_mib),
            gib(self.total_mib),
            gib(remaining)
        ))
    }
}

impl Hardware {
    fn get(&self, check: &str, key: &str) -> Option<&Value> {
        self.checks.get(check)?.evidence.get(key)
    }

    fn passed(&self, key: &str) -> bool {
        self.checks
            .get(key)
            .is_some_and(|v| v.status == Status::Pass)
    }

    fn report(self, exit: i32) -> Result<Report, Issue> {
        use Status::*;
        if self.schema != "nautical-hardware-v1"
            || self.checks.len() > 96
            || self.get("system", "mode").and_then(Value::as_str) != Some(self.mode.as_str())
        {
            return Err(Issue::Invalid);
        }
        let counts = &self.counts;
        for (status, reported) in [
            (Fail, counts.fail),
            (Warn, counts.warn),
            (Pass, counts.pass),
            (Skip, counts.skip),
        ] {
            if reported != self.checks.values().filter(|v| v.status == status).count() {
                return Err(Issue::Invalid);
            }
        }
        let (result, headline) = if counts.fail > 0 {
            ("fail", "Hardware issues found")
        } else if counts.warn > 0 {
            ("warn", "Review these indicators")
        } else if counts.skip > 0 {
            ("partial", "Some checks skipped")
        } else {
            ("pass", "Automated checks passed")
        };
        if self.result != result || exit != i32::from(counts.fail > 0) {
            return Err(Issue::Invalid);
        }
        let mode = match self.mode.as_str() {
            "installed" if self.passed("system") => "Installed system",
            "live" if self.passed("system") => "Live media",
            "unknown" if self.checks["system"].status == Fail => "Outside Nautical",
            _ => return Err(Issue::Invalid),
        };
        let warnings = if counts.warn == 1 {
            "warning"
        } else {
            "warnings"
        };
        let summary = format!(
            "{mode}  ·  {} passed  ·  {} {warnings}  ·  {} failed  ·  {} skipped",
            counts.pass, counts.warn, counts.fail, counts.skip
        );
        let mut observations = Vec::new();
        if self.mode != "unknown" {
            if [
                "system.reference",
                "nvidia.driver",
                "nvidia.telemetry",
                "kernel.linux",
                "kernel.linux-lts",
                "desktop.session",
                "desktop.audio",
                "desktop.portals",
            ]
            .into_iter()
            .any(|key| !self.checks.contains_key(key))
            {
                return Err(Issue::Invalid);
            }
            let memory = self
                .get("system.reference", "usable_memory_mib")
                .and_then(Value::as_u64)
                .filter(|m| *m > 0)
                .map(|m| format!("{} usable", gib(m)))
                .unwrap_or_else(|| "Unavailable".into());
            observations.push(("System RAM", memory));
            let gpu_ok = self.passed("nvidia.driver")
                && self.passed("nvidia.telemetry")
                && !["kernel.linux.nvidia", "kernel.linux-lts.nvidia"]
                    .into_iter()
                    .any(|key| self.checks.get(key).is_some_and(|e| e.status == Fail));
            if let Some(data) = self.get("nvidia.telemetry", "gpus") {
                let devices: Vec<Gpu> =
                    serde_json::from_value(data.clone()).map_err(|_| Issue::Invalid)?;
                if devices.is_empty() || devices.len() > 16 {
                    return Err(Issue::Invalid);
                }
                for device in devices {
                    observations.push(("Video memory", device.summary(gpu_ok)?));
                }
            } else if self.passed("nvidia.telemetry") {
                return Err(Issue::Invalid);
            } else {
                observations.push((
                    "Video memory",
                    "No NVIDIA memory reading. GPU capacity is unknown.".into(),
                ));
            }
            let indicator = |key: &str| match self.checks.get(key).map(|e| e.status) {
                Some(Pass) => "passed",
                Some(Warn) => "review",
                Some(Fail) => "failed",
                _ => "unchecked",
            };
            observations.push((
                "Kernel files",
                format!(
                    "Linux {}  ·  LTS {}",
                    indicator("kernel.linux"),
                    indicator("kernel.linux-lts")
                ),
            ));
            observations.push((
                "Desktop",
                format!(
                    "Session {}  ·  Audio {}  ·  Portals {}",
                    indicator("desktop.session"),
                    indicator("desktop.audio"),
                    indicator("desktop.portals")
                ),
            ));
        }
        let mut items: Vec<_> = self
            .checks
            .iter()
            .filter(|(_, v)| v.status != Pass)
            .collect();
        items.sort_by_key(|(_, v)| v.status);
        let mut details = Vec::new();
        for (key, item) in items {
            let priority = match item.status {
                Fail => "Failed",
                Warn => "Review",
                _ => "Skipped",
            };
            let explanation = match key.as_str() {
                "system.reference" if item.status == Warn => {
                    "Your CPU differs from the reference Ryzen 5 9600X. Other CPUs may work."
                }
                "desktop.audio" if item.status == Fail => {
                    "An audio service failed. Check PipeWire and WirePlumber in Diagnostics, then test playback."
                }
                "kernel.linux.nvidia" | "kernel.linux-lts.nvidia" if item.status == Fail => {
                    "The NVIDIA modules are missing or mismatched. Review the kernel and driver versions before using GPU inference."
                }
                "desktop.portals" if item.status == Warn => {
                    "Some portals start only when used. Try the file picker, then check again."
                }
                "models.install" if item.status == Fail => {
                    "Check the selected files and provider in Models. You can download or import a GGUF there."
                }
                "system" if item.status == Fail => "Run the checker on Nautical or its live image.",
                _ => &item.message,
            };
            let key = match key.as_str() {
                "system" => "Nautical environment",
                "system.reference" => "Reference hardware",
                "packages" => "Installed packages",
                "boot.uefi" => "UEFI firmware",
                "boot.secure_boot" => "Secure Boot",
                "boot.flags" => "Boot options",
                "boot.menu" => "Startup menu",
                "graphics.adapters" => "Display adapters",
                "graphics.outputs" => "Display outputs",
                "nvidia.driver" => "NVIDIA driver",
                "nvidia.telemetry" => "NVIDIA memory",
                "kernel.linux" => "Linux boot files",
                "kernel.linux-lts" => "Linux LTS boot files",
                "kernel.linux.nvidia" => "NVIDIA modules for Linux",
                "kernel.linux-lts.nvidia" => "NVIDIA modules for Linux LTS",
                "kernel.running" => "Running kernel",
                "desktop.session" => "Desktop session",
                "desktop.portals" => "Desktop portals",
                "desktop.audio" => "Audio services",
                "power.suspend" => "Suspend support",
                "power.nvidia" => "NVIDIA power management",
                "models.install" => "Bundled model",
                "models.light" => "Light model",
                "models.full" => "Full model",
                "models.service" => "Local model service",
                _ => "Other check",
            };
            let message: String = explanation
                .chars()
                .filter(|c| !c.is_control() && c.is_ascii())
                .take(180)
                .collect();
            details.push(format!("{priority}  ·  {key}\n{message}"));
        }
        let limits = match self.mode.as_str() {
            "live" => {
                "This is the live environment. Repeat after installation under Linux and LTS. Test acceleration, audio, resume and inference separately."
            }
            "installed" => {
                "Free VRAM is a snapshot. Check launch in Models, then test an actual response. Boot, acceleration, audio and resume need manual verification."
            }
            _ => "This environment cannot establish Nautical hardware readiness.",
        };
        Ok(Report {
            headline,
            caution: counts.fail > 0 || counts.warn > 0,
            summary,
            observations,
            details,
            limits,
            review_chat: false,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn model(name: &str, [ready, chat, structured, tools]: [bool; 4]) -> Value {
        json!({"schema":1,"ready":ready,"chat":chat,"structured":structured,"tools":tools,
            "elapsed_ms":2500,"recommendation":name,"results":[{"id":"untrusted text","pass":true}]})
    }

    fn parse(kind: Kind, exit: i32, value: &Value) -> Result<Report, Issue> {
        kind.decode(exit, &serde_json::to_vec(value).unwrap())
    }

    #[test]
    fn model_guidance_only_describes_the_sample() {
        for (name, flags, headline) in [
            ("offline", [false; 4], "Model not ready"),
            ("incompatible", [false; 4], "Incompatible local endpoint"),
            (
                "incompatible",
                [true, false, false, false],
                "Chat sample unsuccessful",
            ),
            (
                "chat_only",
                [true, true, false, false],
                "Chat only recommended",
            ),
            (
                "chat_only",
                [true, true, true, false],
                "Chat only recommended",
            ),
            ("candidate", [true; 4], "All three samples passed"),
        ] {
            let value = model(name, flags);
            let reply = parse(Kind::Model, 0, &value).unwrap();
            assert_eq!(reply.headline, headline);
            assert!(!format!("{reply:?}").contains("untrusted text"));
            assert_eq!(reply.review_chat, flags[1]);
            assert_eq!(parse(Kind::Model, 1, &value).is_ok(), !flags[1]);
        }
    }

    #[test]
    fn unsupported_and_contradictory_summaries_are_rejected() {
        let good = model("candidate", [true; 4]);
        for (key, alteration) in [
            ("schema", json!(2)),
            ("chat", json!("true")),
            ("ready", json!(false)),
            ("structured", json!(false)),
            ("tools", json!(false)),
            ("recommendation", json!("approved")),
            ("elapsed_ms", json!(-3)),
            ("elapsed_ms", json!(105_001)),
            ("results", json!({})),
            ("results", json!(vec![false; 17])),
        ] {
            let mut value = good.clone();
            value[key] = alteration;
            assert_eq!(parse(Kind::Model, 0, &value), Err(Issue::Invalid));
        }
        for raw in [b"".as_slice(), b"null", b"{", b"\xff", b"{}\0"] {
            assert_eq!(Kind::Model.decode(0, raw), Err(Issue::Invalid));
            assert_eq!(Kind::Hardware.decode(0, raw), Err(Issue::Invalid));
        }
    }

    fn hardware() -> Value {
        let mut checks = json!({});
        for id in [
            "system",
            "system.reference",
            "nvidia.driver",
            "nvidia.telemetry",
            "kernel.linux",
            "kernel.linux-lts",
            "desktop.session",
            "desktop.portals",
            "desktop.audio",
        ] {
            checks[id] = json!({"status":"pass","message":"fixture","evidence":{}});
        }
        checks["system"]["evidence"]["mode"] = json!("installed");
        checks["system.reference"]["evidence"]["usable_memory_mib"] = json!(31744);
        checks["nvidia.telemetry"]["evidence"]["gpus"] = json!([{
            "model":"RTX 5060 Ti", "total_mib":8192, "free_mib":4864,
            "after_desktop_reserve_mib":3840,"light_memory_gate":true,"full_memory_gate":false
        }]);
        json!({"schema":"nautical-hardware-v1","mode":"installed","result":"pass",
              "counts":{"fail":0,"warn":0,"skip":0,"pass":9},"checks":checks,"packages":{},"manual":{}})
    }

    #[test]
    fn validated_gpu_estimates_and_exit_one_findings() {
        let mut data = hardware();
        let good = parse(Kind::Hardware, 0, &data).unwrap();
        assert!(good.observations[1].1.contains("Only Light"));
        assert!(good.limits.contains("manual"));
        assert!(parse(Kind::Hardware, 1, &data).is_err());
        data["checks"]["desktop.audio"]["status"] = json!("fail");
        data["counts"] = json!({"pass":8,"fail":1,"skip":0,"warn":0});
        data["result"] = json!("fail");
        let bad = parse(Kind::Hardware, 1, &data).unwrap();
        assert!(bad.caution && bad.details[0].contains("Audio services"));
        assert!(parse(Kind::Hardware, 0, &data).is_err());
        data["checks"]["nvidia.telemetry"]["evidence"]["gpus"][0]["full_memory_gate"] = json!(true);
        assert!(parse(Kind::Hardware, 1, &data).is_err());
    }

    #[test]
    fn automatic_vram_gates_are_independent_and_include_desktop_load() {
        for (total, free, light, full, expected) in [
            (8192_u64, 8192_u64, true, false, "Only Light"),
            (12288, 8192, true, true, "Light and Full"),
            (16384, 12288, true, true, "Light and Full"),
            (16384, 12287, false, true, "Only Full"),
            (16384, 11520, false, true, "Only Full"),
            (16384, 11519, false, false, "Neither profile"),
            (16384, 10240, false, false, "Neither profile"),
            (16384, 0, false, false, "Neither profile"),
        ] {
            let mut data = hardware();
            let gpu = &mut data["checks"]["nvidia.telemetry"]["evidence"]["gpus"][0];
            gpu["total_mib"] = json!(total);
            gpu["free_mib"] = json!(free);
            gpu["after_desktop_reserve_mib"] = json!(free.saturating_sub(1024));
            gpu["light_memory_gate"] = json!(light);
            gpu["full_memory_gate"] = json!(full);
            let report = parse(Kind::Hardware, 0, &data).unwrap();
            assert!(report.observations[1].1.contains(expected));
            data["checks"]["nvidia.telemetry"]["evidence"]["gpus"][0]["light_memory_gate"] =
                json!(!light);
            assert!(parse(Kind::Hardware, 0, &data).is_err());
        }
    }

    #[test]
    fn skipped_checks_never_imply_gpu_readiness() {
        let mut data = hardware();
        data["checks"]["nvidia.telemetry"]["status"] = json!("skip");
        data["checks"]["nvidia.telemetry"]["evidence"] = json!({});
        data["result"] = json!("partial");
        data["counts"] = json!({"pass":8,"fail":0,"skip":1,"warn":0});
        let report = parse(Kind::Hardware, 0, &data).unwrap();
        assert!(report.observations[1].1.contains("unknown"));
        assert!(report.details[0].contains("Skipped"));
        data["schema"] = json!("nautical-hardware-v2");
        assert!(parse(Kind::Hardware, 0, &data).is_err());
    }
}
