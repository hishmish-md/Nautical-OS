//! Nautical wire protocol. The registry defines the only model-callable surface.
//! Command lines, arbitrary programs and write operations are deliberately absent.
use crate::config::{Policy, Prefs};
use anyhow::{Context, Result, bail, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::path::Path;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    Info,
    Resources,
    Package,
    Owner,
    Integrity,
    Service,
    Failed,
    Logs,
    Space,
    Inodes,
    Gpu,
    Desktop,
    Containers,
    Container,
    Docs,
    ReadDoc,
    Memory,
    Preview,
    Verify,
}
use Op::*;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Spec {
    pub op: Op,
    pub name: &'static str,
    pub args: &'static str,
    pub scope: &'static str,
    pub decisions: &'static [&'static str],
}
macro_rules! spec {
    ($op:ident,$name:literal,$args:literal,$scope:literal,$($decision:literal),+) => {
        Spec{op:$op,name:$name,args:$args,scope:$scope,decisions:&[$($decision),+]}
    }
}
pub const REGISTRY: &[Spec] = &[
    spec!(
        Info,
        "system.information",
        "fields?:[os|kernel|arch|boot_mode|inference_runtime]",
        "read:system",
        "inspect"
    ),
    spec!(
        Resources,
        "system.resources",
        "include_vram?:bool",
        "read:system",
        "inspect"
    ),
    spec!(
        Package,
        "packages.query",
        "package_name:str, include_sync_diff?:bool",
        "read:packages",
        "inspect"
    ),
    spec!(
        Owner,
        "packages.ownership",
        "file_path:str",
        "read:packages",
        "inspect"
    ),
    spec!(
        Integrity,
        "packages.integrity",
        "package_name:str",
        "read:packages",
        "inspect",
        "verify"
    ),
    spec!(
        Service,
        "services.status",
        "unit:str, scope?:system|user",
        "read:services",
        "inspect",
        "verify"
    ),
    spec!(
        Failed,
        "services.failed",
        "scope?:system|user",
        "read:services",
        "inspect"
    ),
    spec!(
        Logs,
        "logs.read_filtered",
        "unit:str, lines?:1-50, severity?:emerg..info",
        "read:logs",
        "inspect"
    ),
    spec!(
        Space,
        "storage.usage",
        "mount_id:root|home|var|srv|work|boot",
        "read:storage",
        "inspect",
        "verify"
    ),
    spec!(
        Inodes,
        "storage.inodes",
        "mount_id:root|home|var|srv|work|boot",
        "read:storage",
        "inspect",
        "verify"
    ),
    spec!(
        Gpu,
        "hardware.gpu",
        "detail_level?:summary|driver_and_drm",
        "read:hardware",
        "inspect"
    ),
    spec!(
        Desktop,
        "desktop.status",
        "compositor:hyprland",
        "read:desktop",
        "inspect"
    ),
    spec!(
        Containers,
        "containers.status",
        "project?:str",
        "read:containers",
        "inspect"
    ),
    spec!(
        Container,
        "containers.health",
        "container_name:str",
        "read:containers",
        "inspect",
        "verify"
    ),
    spec!(
        Docs,
        "documentation.search",
        "tool_name:str, query:str, installed_version?:str",
        "read:docs",
        "retrieve"
    ),
    spec!(
        ReadDoc,
        "documentation.read",
        "doc_id:str",
        "read:docs",
        "retrieve"
    ),
    spec!(
        Memory,
        "memory.lookup",
        "scope:global|project|all, query:str",
        "read:memory",
        "retrieve"
    ),
    spec!(
        Preview,
        "maintenance.preview",
        "action_type:enum, target:str, reason:str",
        "propose:maintenance",
        "propose"
    ),
    spec!(
        Verify,
        "maintenance.verify",
        "target:str, check_type:enum",
        "verify:maintenance",
        "verify"
    ),
];

impl Spec {
    pub fn signature(&self) -> String {
        let decisions = if self.op == Preview {
            "propose, preview only".into()
        } else {
            self.decisions.join(",")
        };
        format!("{}({}) [{}]", self.name, self.args, decisions)
    }
    pub fn enabled(&self, prefs: &Prefs, policy: &Policy) -> bool {
        policy.permits(self.name)
            && match self.op {
                Docs | ReadDoc => prefs.retrieval,
                Memory => prefs.memory,
                Verify => true,
                _ => true,
            }
    }
    pub fn validate(&self, decision: &str, args: &Args) -> Result<()> {
        ensure!(
            self.decisions.contains(&decision),
            "Decision cannot use {}",
            self.name
        );
        let mut allowed = Vec::new();
        for arg in self.args.split(", ").filter(|s| !s.is_empty()) {
            let (key, ty) = arg.split_once(':').context("Invalid internal type")?;
            let param = key.trim_end_matches('?');
            allowed.push(param);
            let Some(value) = args.get(param) else {
                ensure!(key.ends_with('?'), "Missing required argument {param}");
                continue;
            };
            let valid = match ty {
                "bool" => value.is_boolean(),
                "1-50" => value.as_u64().is_some_and(|n| (1..=50).contains(&n)),
                x if x.starts_with('[') => value.as_array().is_some_and(|arr| {
                    arr.len() <= 5
                        && arr.iter().enumerate().all(|(i, v)| {
                            v.as_str().is_some_and(|s| {
                                ["os", "kernel", "arch", "boot_mode", "inference_runtime"]
                                    .contains(&s)
                                    && !arr[..i].contains(v)
                            })
                        })
                }),
                _ => value.as_str().is_some_and(|s| {
                    if s.chars().any(char::is_control) || s.trim().is_empty() || s.contains("<|") {
                        return false;
                    }
                    match param {
                        "package_name" => pkg_name(s),
                        "file_path" => {
                            s.len() <= 1024
                                && Path::new(s).is_absolute()
                                && !s.split('/').any(|p| matches!(p, ".." | "."))
                                && id(s, 1024, b"._/@+-", false)
                        }
                        "unit" | "target" => id(s, 128, b"@._:-", false),
                        "project" => id(s, 64, b"_-", true),
                        "container_name" => id(s, 64, b"_.-", false),
                        "tool_name" => tool_name(s),
                        "installed_version" => id(s, 32, b"._+-", false),
                        "doc_id" => s.len() >= 2 && id(s, 80, b"._-", true),
                        "query" => {
                            if self.op == Memory {
                                s.chars().count() <= 100
                            } else {
                                (2..=120).contains(&s.chars().count())
                            }
                        }
                        "reason" => (5..=160).contains(&s.chars().count()),
                        "severity" => {
                            ["emerg", "alert", "crit", "err", "warning", "notice", "info"]
                                .contains(&s)
                        }
                        "check_type" => [
                            "service_active",
                            "inodes_recovered",
                            "container_healthy",
                            "package_verified",
                        ]
                        .contains(&s),
                        "action_type" => [
                            "service_restart_after_config_fix",
                            "cleanup_stale_files",
                            "package_full_upgrade_plan",
                            "container_recreate_plan",
                            "config_update_preview",
                        ]
                        .contains(&s),
                        _ => ty.split('|').any(|allowed| s == allowed),
                    }
                }),
            };
            ensure!(valid, "Invalid {param} for {}", self.name)
        }
        ensure!(
            args.keys().all(|k| allowed.contains(&k.as_str())),
            "Unexpected argument for {}",
            self.name
        );
        Ok(())
    }
}

pub fn find(name: &str) -> Result<&'static Spec> {
    REGISTRY
        .iter()
        .find(|s| s.name == name)
        .context("Unrecognized operation. No action was taken")
}
pub fn for_op(op: Op) -> &'static Spec {
    REGISTRY
        .iter()
        .find(|s| s.op == op)
        .expect("registered operation")
}
fn id(s: &str, max: usize, punctuation: &[u8], lower: bool) -> bool {
    !s.is_empty()
        && s.len() <= max
        && !s.starts_with('-')
        && !matches!(s, "." | "..")
        && s.bytes().all(|c| {
            (!lower && c.is_ascii_uppercase())
                || c.is_ascii_lowercase()
                || c.is_ascii_digit()
                || punctuation.contains(&c)
        })
}
pub fn pkg_name(s: &str) -> bool {
    id(s, 64, b"@._+-", true) && !s.starts_with('.')
}
pub fn tool_name(s: &str) -> bool {
    id(s, 64, b"._-", true)
}
pub fn version(s: &str) -> bool {
    id(s, 80, b"._+-:", false)
}

pub type Args = Map<String, Value>;

pub trait Arg {
    fn string(&self, key: &str) -> Result<&str>;
    fn optional(&self, key: &str) -> Option<&str>;
}
impl Arg for Args {
    fn string(&self, key: &str) -> Result<&str> {
        self.optional(key).with_context(|| format!("Missing {key}"))
    }
    fn optional(&self, key: &str) -> Option<&str> {
        self.get(key)?.as_str()
    }
}

// A required nullable field. Explicit null is necessary to distinguish a valid
// message-only answer from an invalid request with a missing operation.
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    pub decision: String,
    pub operation: Value,
    pub arguments: Args,
    pub summary: String,
}
impl Decision {
    pub fn parse(raw: &str) -> Result<Self> {
        let d: Self = serde_json::from_str(raw.trim()).map_err(|_| {
            anyhow::anyhow!("Malformed answer from the local model. No operation was accepted")
        })?;
        ensure!(
            !d.summary.trim().is_empty() && d.summary.len() <= 8192,
            "Empty or oversized model answer"
        );
        Ok(d)
    }
    pub fn authorize(&self, offered: &[&Spec]) -> Result<Option<Op>> {
        if self.operation.is_null() {
            ensure!(
                matches!(self.decision.as_str(), "answer" | "clarify" | "decline")
                    && self.arguments.is_empty(),
                "Invalid response without an operation"
            );
            return Ok(None);
        }
        let Some(name) = self.operation.as_str() else {
            bail!("Invalid operation type")
        };
        let spec = find(name)?;
        ensure!(
            offered.iter().any(|s| s.name == name),
            "The requested tool was not offered. Nothing was run"
        );
        spec.validate(&self.decision, &self.arguments)?;
        Ok(Some(spec.op))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn strict_contract() {
        let invalid = [
            ("system.resources", json!({"include_vram":"true"})),
            ("services.failed", json!({"scope":"manager"})),
            ("packages.query", json!({"package_name":"--help"})),
            ("services.status", json!({"unit":"app.service;systemctl"})),
            ("services.status", json!({"unit":"--host"})),
            (
                "logs.read_filtered",
                json!({"unit":"demo.service","lines":51}),
            ),
            ("storage.inodes", json!({"mount_id":"/tmp/.."})),
            ("containers.status", json!({"project":"-H"})),
            ("services.failed", json!({"unit":"example"})),
            ("packages.ownership", json!({"file_path":"/usr/bin/../etc"})),
            ("system.information", json!({"fields":["os","os"]})),
            (
                "maintenance.verify",
                json!({"target":"nginx.service","check_type":"active"}),
            ),
            (
                "maintenance.preview",
                json!({"action_type":"gpu_memory_reduction_plan","target":"card0","reason":"VRAM"}),
            ),
        ];
        for (name, val) in invalid {
            let s = find(name).unwrap();
            assert!(
                s.validate(s.decisions[0], val.as_object().unwrap())
                    .is_err(),
                "{name}"
            )
        }
        assert!(find("system.filesystem_permissions").is_err());
        assert!(Decision::parse(r#"{"decision":"answer","arguments":{},"summary":"x"}"#).is_err());
    }
    #[test]
    fn scope_cannot_be_invented() {
        let op=Decision::parse(r#"{"decision":"inspect","operation":"logs.read_filtered","arguments":{"unit":"post.service"},"summary":"Read logs."}"#).unwrap();
        assert!(op.authorize(&[for_op(Failed)]).is_err());
        assert_eq!(op.authorize(&[for_op(Logs)]).unwrap(), Some(Logs));
    }
}
