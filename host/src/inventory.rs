//! Convert local metadata to closed sets of states. None of the collectors
//! forward arbitrary text, software paths, unit descriptions or container names.
use crate::commands::{self, Check, Missing, Scope};
use serde_json::Value;
use std::collections::BTreeMap;

pub type Specs = &'static [(&'static str, &'static str)];
pub const HOSTING: Specs = &[
    ("docker.service", "Docker"),
    ("podman.socket", "Podman socket"),
    ("nginx.service", "Nginx"),
    ("httpd.service", "Apache HTTP Server"),
    ("caddy.service", "Caddy"),
    ("postgresql.service", "PostgreSQL"),
    ("mariadb.service", "MariaDB"),
    ("redis.service", "Redis"),
    ("sshd.service", "OpenSSH"),
    ("NetworkManager.service", "NetworkManager"),
    ("systemd-resolved.service", "DNS resolution"),
    ("systemd-timesyncd.service", "Network time"),
];
pub const PERSONAL: Specs = &[
    ("docker.service", "Rootless Docker"),
    ("podman.socket", "Podman socket"),
    ("nautical-model.service", "Local inference"),
    ("nautical-diagnostics.timer", "Scheduled diagnostics"),
];
pub const FIREWALL: Specs = &[
    ("nftables.service", "nftables"),
    ("ufw.service", "UFW"),
    ("firewalld.service", "firewalld"),
    ("iptables.service", "iptables"),
    ("ip6tables.service", "ip6tables"),
];
pub const RECOVERY: Specs = &[
    ("snapper-timeline.timer", "Timeline snapshots"),
    ("snapper-cleanup.timer", "Snapshot cleanup"),
];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Activity {
    Active,
    Inactive,
    Failed,
    Missing,
    Changing,
    Unknown,
}
impl Activity {
    pub fn text(self) -> &'static str {
        match self {
            Self::Active => "Active",
            Self::Inactive => "Stopped",
            Self::Failed => "Failed",
            Self::Missing => "Not installed",
            Self::Changing => "Changing",
            Self::Unknown => "Unavailable",
        }
    }
}
#[derive(Clone, Copy, Debug)]
pub struct Service {
    pub activity: Activity,
    pub enabled: Option<bool>,
}
impl Service {
    fn unknown() -> Self {
        Self {
            activity: Activity::Unknown,
            enabled: None,
        }
    }
    pub fn boot(self) -> &'static str {
        match self.enabled {
            Some(true) => "Enabled",
            Some(false) => "Disabled",
            None => "—",
        }
    }
}

#[derive(Debug)]
pub struct UnitSet {
    pub failed: Check<u32>,
    states: BTreeMap<&'static str, Service>,
}
impl UnitSet {
    fn parse(raw: &str, allowed: &[&'static str], failed: Check<u32>) -> Self {
        let mut states = BTreeMap::new();
        for record in raw.split("\n\n") {
            let read = |key: &str| {
                record.lines().find_map(|line| {
                    line.split_once('=')
                        .and_then(|(k, v)| (key == k).then_some(v))
                })
            };
            let Some(id) = read("Id") else {
                continue;
            };
            let Some(&known) = allowed.iter().find(|&&unit| unit == id) else {
                continue;
            };
            let activity = match (read("LoadState"), read("ActiveState")) {
                (_, Some("failed")) => Activity::Failed,
                (Some("not-found"), _) => Activity::Missing,
                (Some("loaded" | "masked"), Some("active" | "reloading")) => Activity::Active,
                (Some("loaded" | "masked"), Some("inactive")) => Activity::Inactive,
                (_, Some("activating" | "deactivating")) => Activity::Changing,
                _ => Activity::Unknown,
            };
            let enabled = match read("UnitFileState") {
                Some("enabled") => Some(true),
                Some("disabled" | "masked") => Some(false),
                _ => None,
            };
            states.insert(known, Service { activity, enabled });
        }
        Self { failed, states }
    }
    pub fn read(scope: Scope) -> Self {
        let names: Vec<_> = match scope {
            Scope::System => [HOSTING, FIREWALL, RECOVERY]
                .into_iter()
                .flatten()
                .map(|p| p.0)
                .collect(),
            Scope::User => PERSONAL.iter().map(|p| p.0).collect(),
        };
        let status = commands::units(scope, &names);
        let failed = if matches!(status, Err(Missing::Absent | Missing::Timeout)) {
            Err(Missing::Access)
        } else {
            commands::failed(scope)
        };
        Self::parse(&status.unwrap_or_default(), &names, failed)
    }
    pub fn get(&self, id: &str) -> Service {
        self.states
            .get(id)
            .copied()
            .unwrap_or_else(Service::unknown)
    }
    pub fn failures(&self) -> String {
        match self.failed {
            Ok(0) => "No failed units".into(),
            Ok(1) => "1 failed unit".into(),
            Ok(count) => format!("{count} failed units"),
            Err(_) => "Failed count unavailable".into(),
        }
    }
    pub fn firewall_summary(&self) -> String {
        let items: Vec<_> = FIREWALL.iter().map(|(id, _)| self.get(id)).collect();
        let active = items
            .iter()
            .filter(|u| u.activity == Activity::Active)
            .count();
        let enabled = items.iter().filter(|u| u.enabled == Some(true)).count();
        if items.iter().all(|u| u.activity == Activity::Missing) {
            return "No listed firewall service installed".into();
        }
        if active == 0 && enabled == 0 && items.iter().any(|u| u.activity == Activity::Unknown) {
            return "Firewall service status unavailable".into();
        }
        if enabled == 0
            && items
                .iter()
                .any(|u| u.activity != Activity::Missing && u.enabled.is_none())
        {
            format!("{active} active · boot status uncertain")
        } else {
            format!("{active} active · {enabled} enabled at boot")
        }
    }
}

pub fn health_summary(system: Check<u32>, user: Check<u32>) -> String {
    match (system, user) {
        (Ok(0), Ok(0)) => "No failed units".to_owned(),
        (Ok(a), Ok(b)) => format!("Failed units · {a} system · {b} session"),
        (Ok(n), Err(_)) => format!("{n} failed · system only"),
        (Err(_), Ok(n)) => format!("{n} failed · session only"),
        (Err(_), Err(_)) => "Failed counts unavailable".to_owned(),
    }
}

pub const TOOLS: Specs = &[
    ("rust", "Rust"),
    ("cargo", "Cargo"),
    ("python", "Python"),
    ("uv", "uv"),
    ("go", "Go"),
    ("node", "Node.js"),
    ("git", "Git"),
    ("docker", "Docker CLI"),
    ("compose", "Compose"),
    ("nftables", "nftables"),
    ("ufw", "UFW"),
];
pub struct Tool {
    pub title: &'static str,
    pub installed: Option<bool>,
    pub version: Option<String>,
}
pub struct Workbench {
    pub tools: Vec<Tool>,
}
fn numeric_version(raw: &str) -> Option<String> {
    raw.split_ascii_whitespace()
        .filter_map(|token| {
            let s = token
                .strip_prefix("go")
                .unwrap_or(token)
                .trim_start_matches('v')
                .trim_end_matches(',');
            if s.len() > 24
                || !s.contains('.')
                || !s.bytes().all(|b| b.is_ascii_digit() || b == b'.')
            {
                return None;
            }
            let parts: Vec<_> = s.split('.').collect();
            ((2..=4).contains(&parts.len()) && parts.iter().all(|p| !p.is_empty() && p.len() <= 6))
                .then(|| s.to_string())
        })
        .next()
}
impl Workbench {
    pub fn read() -> Check<Self> {
        Self::parse(&commands::workbench()?)
    }
    fn parse(raw: &str) -> Check<Self> {
        let data: Value = serde_json::from_str(raw).map_err(|_| Missing::Invalid)?;
        if data["offline"] != true {
            return Err(Missing::Invalid);
        }
        let list = data["tools"].as_array().ok_or(Missing::Invalid)?;
        let tools = TOOLS
            .iter()
            .map(|&(name, title)| {
                let row = list.iter().find(|item| item["name"] == name);
                let installed = match row.and_then(|v| v["state"].as_str()) {
                    Some("installed") => Some(true),
                    Some("missing") => Some(false),
                    _ => None,
                };
                let version = if installed == Some(true) {
                    row.and_then(|v| v["version"].as_str())
                        .and_then(numeric_version)
                } else {
                    None
                };
                Tool {
                    title,
                    installed,
                    version,
                }
            })
            .collect::<Vec<_>>();
        if !tools.iter().any(|v| v.installed.is_some()) {
            return Err(Missing::Invalid);
        }
        Ok(Self { tools })
    }
    pub fn summary(&self) -> String {
        let available = self
            .tools
            .iter()
            .filter(|t| t.installed == Some(true))
            .count();
        let checked = self.tools.iter().filter(|t| t.installed.is_some()).count();
        format!("{available} of {checked} tools available")
    }
}

#[derive(Default, Debug)]
pub struct Containers {
    pub total: u32,
    pub running: u32,
    pub stopped: u32,
    pub paused: u32,
    pub restarting: u32,
    pub healthy: u32,
    pub unhealthy: u32,
    pub other: u32,
}
impl Containers {
    pub fn access(scope: Scope, activity: Activity) -> Check<()> {
        if !commands::installed(commands::DOCKER_PATH) || activity == Activity::Missing {
            return Err(Missing::Absent);
        }
        if activity == Activity::Unknown {
            return Err(Missing::Access);
        }
        if activity != Activity::Active {
            return Err(Missing::NotRunning);
        }
        scope.socket_available()
    }
    pub fn read(scope: Scope) -> Check<Self> {
        // Avoid activating an idle socket unit. Ensure the service is already
        // active immediately before the user's one-shot request.
        let raw = commands::units(scope, &["docker.service"])?;
        let state = UnitSet::parse(&raw, &["docker.service"], Err(Missing::Invalid));
        Self::access(scope, state.get("docker.service").activity)?;
        Self::parse(&commands::docker(scope)?)
    }
    fn parse(raw: &str) -> Check<Self> {
        let mut counts = Self::default();
        for line in raw.lines().filter(|s| !s.trim().is_empty()) {
            let (state, health) = line.split_once('\t').ok_or(Missing::Invalid)?;
            counts.total += 1;
            match state {
                "running" => {
                    counts.running += 1;
                    if health.contains("(unhealthy)") {
                        counts.unhealthy += 1;
                    } else if health.contains("(healthy)") {
                        counts.healthy += 1;
                    }
                }
                "created" | "exited" | "dead" => counts.stopped += 1,
                "paused" => counts.paused += 1,
                "restarting" => counts.restarting += 1,
                "removing" => counts.other += 1,
                _ => return Err(Missing::Invalid),
            }
        }
        Ok(counts)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn known_unit_properties_only() {
        let s = UnitSet::parse(
            "Id=ufw.service\nLoadState=loaded\nUnitFileState=disabled\nActiveState=active\n\nId=unknown.service\nLoadState=loaded\nActiveState=failed",
            &["ufw.service"],
            Ok(1),
        );
        let ufw = s.get("ufw.service");
        assert_eq!(ufw.enabled, Some(false));
        assert_eq!(ufw.activity, Activity::Active);
        assert_eq!(s.get("unknown.service").activity, Activity::Unknown);
        assert_eq!(s.failures(), "1 failed unit");
        assert!(s.firewall_summary().contains("uncertain"));
        let missing = UnitSet::parse("", &[], Err(Missing::Invalid));
        assert!(missing.firewall_summary().contains("unavailable"));
    }
    #[test]
    fn missing_failure_counts_are_not_zeroes() {
        assert_eq!(health_summary(Ok(0), Ok(0)), "No failed units");
        assert!(health_summary(Ok(0), Ok(2)).contains("2 session"));
        assert!(health_summary(Ok(0), Err(Missing::Access)).contains("system only"));
        assert!(
            health_summary(Err(Missing::Invalid), Err(Missing::Access)).contains("unavailable")
        );
    }
    #[test]
    fn counts_discard_text() {
        let raw = "running\tUp 4 days (healthy)\nrunning\tUp 4 days (unhealthy)\nexited\tExited (1)\npaused\tUp (Paused)\nrestarting\tRestarting\n";
        let c = Containers::parse(raw).unwrap();
        assert_eq!(
            (
                c.total,
                c.running,
                c.healthy,
                c.unhealthy,
                c.stopped,
                c.restarting,
                c.paused
            ),
            (5, 2, 1, 1, 1, 1, 1)
        );
        assert!(Containers::parse("unexpected raw output").is_err());
        assert_eq!(Containers::parse("").unwrap().total, 0);
    }
    #[test]
    fn filter_workbench_values() {
        let data = r#"{"offline":true,"tools":[{"name":"git","state":"installed","path":"hidden","version":"git version 2.43.0 <b>hidden</b>"},{"name":"rust","state":"missing","version":"3.4"},{"name":"unknown","state":"installed"}]}"#;
        let wb = Workbench::parse(data).unwrap();
        assert_eq!(wb.summary(), "1 of 2 tools available");
        assert_eq!(
            wb.tools
                .iter()
                .find(|t| t.title == "Git")
                .unwrap()
                .version
                .as_deref(),
            Some("2.43.0")
        );
        assert_eq!(wb.tools[0].version, None);
        assert!(Workbench::parse("{}").is_err());
        assert!(numeric_version("password=api-token").is_none());
        assert_eq!(
            numeric_version("go version go1.24.0 linux/amd64").as_deref(),
            Some("1.24.0")
        );
    }
}
