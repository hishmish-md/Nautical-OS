//! Operator-only checks. Live readings and saved reports pass through the
//! same projection. Paths and command output cannot enter this profile.
use super::{IntegrityFinding, inspect, needs_attention, package_database, render};
use crate::{
    config::{Paths, Policy, Prefs, epoch},
    engine::Reply,
    host::Host,
    protocol::{Op, for_op},
};
use serde_json::{Value, json};

mod privacy;
pub use privacy::check_destination;

#[derive(Clone, Copy)]
enum Check {
    Package(&'static str),
    Unit(&'static str),
    Database,
    Settings,
    Data,
    Desktop,
}

use Check::*;
const PROFILE: &[Check] = &[
    Package("pacman"),
    Package("systemd"),
    Package("sudo"),
    Package("archlinux-keyring"),
    Database,
    Unit("nftables.service"),
    Unit("firewalld.service"),
    Unit("ufw.service"),
    Settings,
    Data,
    Desktop,
];
const DISABLED: &str = "Disabled by local policy.";

impl Check {
    fn label(self) -> String {
        match self {
            Package(name) => format!("Integrity · {name}"),
            Unit(name) => name.into(),
            Database => "Package database".into(),
            Settings => "Assistant settings privacy".into(),
            Data => "Assistant data privacy".into(),
            Desktop => "Desktop state privacy".into(),
        }
    }

    fn operation(self) -> Op {
        match self {
            Package(_) | Database => Op::Integrity,
            Unit(_) => Op::Service,
            Settings | Data | Desktop => Op::Info,
        }
    }

    fn unavailable(self) -> &'static str {
        match self {
            Package(_) => "Package absent or integrity summary unavailable.",
            Unit(_) => "Service absent or system unit state unavailable.",
            Database => "Could not check the local package database.",
            _ => "Directory absent, inaccessible or unsupported. No privacy conclusion.",
        }
    }

    fn read(self, host: &dyn Host, paths: &Paths, prefs: &Prefs, policy: &Policy) -> Option<Value> {
        let args = match self {
            Package(name) => json!({"package_name":name}),
            Unit(name) => json!({"unit":name,"scope":"system"}),
            Database => return package_database(host).ok(),
            Settings => return privacy::check(&paths.config, &["preferences.toml", "master.md"]),
            Data => return privacy::check(&paths.data, &["nautical.sqlite3", "diagnostics.json"]),
            Desktop => return privacy::check(&paths.ui_state, &[]),
        };
        inspect(host, prefs, policy, self.operation(), args.as_object()?).ok()
    }

    /// Whitelist every evidence field, including the possible text values.
    fn project(self, raw: &Value) -> Option<Value> {
        match self {
            Unit(name) => {
                let state = raw["active_state"].as_str()?;
                if !matches!(
                    state,
                    "active"
                        | "inactive"
                        | "failed"
                        | "activating"
                        | "deactivating"
                        | "reloading"
                        | "refreshing"
                        | "maintenance"
                ) {
                    return None;
                }
                Some(json!({"unit":name,"scope":"system","active_state":state}))
            }
            Package(name) if raw.get("finding").is_some() => IntegrityFinding::project(name, raw),
            Package(_) | Database => {
                let status = raw["status"].as_str()?;
                let truncated = raw["truncated"].as_bool()?;
                if !(matches!(status, "ok" | "review_needed" | "incomplete")
                    || matches!(self, Package(_)) && status == "missing_files")
                    || truncated != (status == "incomplete")
                {
                    return None;
                }
                let mut item = json!({"status":status,"truncated":truncated});
                if let Package(name) = self {
                    // Older saved reports contain only these three fields.
                    if raw.as_object()?.len() != 3 || raw["package_name"] != name {
                        return None;
                    }
                    item["package_name"] = json!(name);
                } else {
                    let warnings = raw["warnings"].as_u64().filter(|n| *n <= 32768)?;
                    if warnings > 0 && status == "ok" {
                        return None;
                    }
                    item["warnings"] = json!(warnings);
                }
                Some(item)
            }
            Settings | Data | Desktop => {
                let max = if matches!(self, Desktop) { 1 } else { 3 };
                let checked = raw["checked"].as_u64().filter(|n| (1..=max).contains(n))?;
                let broad = raw["group_or_other_bits"]
                    .as_u64()
                    .filter(|n| *n <= checked)?;
                let unexpected = raw["unexpected_owner_or_type"]
                    .as_u64()
                    .filter(|n| *n <= checked)?;
                Some(json!({"checked":checked,"group_or_other_bits":broad,
                    "unexpected_owner_or_type":unexpected,
                    "status":if broad + unexpected == 0 {"ok"} else {"review_needed"}}))
            }
        }
    }

    fn row(self, disabled: bool, raw: Option<&Value>) -> Value {
        let check = self.label();
        if !disabled && let Some(evidence) = raw.and_then(|v| self.project(v)) {
            let status = if needs_attention(&evidence) {
                "attention"
            } else {
                "observed"
            };
            json!({"check":check, "status":status, "evidence":evidence})
        } else {
            let reason = if disabled {
                DISABLED
            } else {
                self.unavailable()
            };
            json!({"check":check, "status":"unavailable", "reason":reason})
        }
    }
}

fn summary(when: i64, checks: Vec<Value>) -> Reply {
    let (mut message, data) = render("security", when, checks, None, None);
    message.push_str("\n\nReview package differences against intentional local edits. Check the intended firewall manager and its rules separately. Unit state alone cannot establish filtering.\nFor privacy flags, review ownership, links and group or other access on the indicated Nautical directory and its private files. Missing checks leave coverage unknown.");
    (message, data)
}

pub fn report(host: &dyn Host, paths: &Paths, prefs: &Prefs, policy: &Policy) -> Reply {
    let checks = PROFILE
        .iter()
        .map(|&item| {
            let disabled = !for_op(item.operation()).enabled(prefs, policy);
            let reading = if disabled {
                None
            } else {
                item.read(host, paths, prefs, policy)
            };
            item.row(disabled, reading.as_ref())
        })
        .collect();
    summary(epoch(), checks)
}

/// Rebuild the display text from canonical checks, ignoring the historical
/// message. Reject unknown labels, extra fields, scope changes and bad counts.
pub fn restore(data: &Value) -> Option<Value> {
    let when = data["timestamp"]
        .as_i64()
        .filter(|t| *t > 0 && *t <= epoch())?;
    let rows = data["checks"].as_array()?;
    if rows.len() != PROFILE.len() {
        return None;
    }
    let checked = PROFILE
        .iter()
        .zip(rows)
        .map(|(&item, row)| item.row(row["reason"] == DISABLED, row.get("evidence")))
        .collect();
    let (message, canonical) = summary(when, checked);
    (canonical == *data).then(|| json!({"message":message,"data":canonical}))
}
