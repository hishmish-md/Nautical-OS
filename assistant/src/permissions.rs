//! Each change needs a separate human command carrying an opaque, single-use
//! identifier. The language model has no route to approve, apply or cancel.
use crate::{
    collect::inspect,
    config::{Policy, Prefs, digest, epoch, limit, random_token, sanitize},
    host::Host,
    protocol::{Arg, Args, Op, for_op, pkg_name},
    store::Store,
};
use anyhow::{Context, Result, bail, ensure};
use rusqlite::{OptionalExtension, params};
use serde::Serialize;
use serde_json::{Value, json};
use std::{io::IsTerminal, process::Command};

const RESTART: &str = "service_restart_after_config_fix";
const UPGRADE: &str = "package_full_upgrade_plan";
const INSTALL: &str = "package_install";
const REMOVE: &str = "package_remove";
const TTL: i64 = 300;
#[derive(Serialize, Debug)]
pub struct Preview {
    pub id: String,
    pub action: String,
    pub target: String,
    pub description: String,
    pub executable: bool,
    pub expires_at: i64,
}
impl Preview {
    pub fn display(&self) -> String {
        if self.executable {
            format!(
                "Preview · no change yet\n{}\n\nConfirmation code {} expires in five minutes. Review the proposed change before approving.",
                self.description, self.id
            )
        } else {
            format!("Preview only · no change made\n{}", self.description)
        }
    }
}
pub struct Guard<'a> {
    pub host: &'a dyn Host,
    pub prefs: &'a Prefs,
    pub policy: &'a Policy,
    pub store: &'a Store,
    pub project: &'a str,
}

impl Guard<'_> {
    fn observation(&self, op: Op, args: Value) -> Result<Value> {
        inspect(
            self.host,
            self.prefs,
            self.policy,
            op,
            args.as_object().unwrap(),
        )
    }
    fn service(&self, unit: &str) -> Result<Value> {
        self.observation(Op::Service, json!({"unit":unit,"scope":"system"}))
    }
    fn package(&self, pkg: &str) -> Result<Value> {
        self.observation(Op::Package, json!({"package_name":pkg}))
    }
    fn transaction_preview(&self, action: &str, target: &str) -> Result<(String, String)> {
        let format = "%n %v";
        let args = match action {
            INSTALL => vec!["-Sup", "--print-format", format, "--", target],
            REMOVE => vec!["-Rp", "--print-format", format, "--", target],
            UPGRADE => vec!["-Sup", "--print-format", format],
            _ => bail!("Invalid package change"),
        };
        let preview = self
            .host
            .run("pacman", &args, 15, 2 * 1024 * 1024)?
            .success()
            .context("Unable to prepare a preview from local pacman databases")?;
        let rows = preview
            .lines()
            .filter(|line| !line.trim().is_empty() && !line.starts_with("::"))
            .collect::<Vec<_>>();
        ensure!(
            action == UPGRADE || !rows.is_empty(),
            "Pacman returned an empty transaction"
        );
        let text = if rows.is_empty() {
            "No pending changes in the cached databases. The live refresh may find new upgrades."
                .into()
        } else {
            let first = rows
                .iter()
                .take(20)
                .map(|line| limit(&sanitize(line), 120))
                .collect::<Vec<_>>()
                .join("\n");
            let more = if rows.len() > 20 {
                format!(
                    "\n… {} more entries. Check the complete list at pacman's prompt.",
                    rows.len() - 20
                )
            } else {
                String::new()
            };
            format!("Cached transaction, {} entries\n{first}{more}", rows.len())
        };
        Ok((digest(preview.as_bytes()), text))
    }
    fn precondition(&self, action: &str, target: &str) -> Result<(String, Value)> {
        ensure!(
            self.host.uid() != 0,
            "Approval requires an unprivileged session"
        );
        ensure!(
            self.policy.permits("maintenance.preview") && self.policy.permits("maintenance.verify"),
            "Change requests are disabled"
        );
        let state = match action {
            RESTART => {
                ensure!(
                    target.ends_with(".service")
                        && self
                            .policy
                            .restart_services
                            .iter()
                            .any(|unit| unit == target),
                    "The service is outside the administrator's restart allowlist"
                );
                let s = self.service(target)?;
                ensure!(
                    s["active_state"] == "active" && s["load_state"] == "loaded",
                    "Only a currently running, loaded service can be restarted"
                );
                ensure!(
                    active_since(&s).is_some(),
                    "Missing service activation time"
                );
                s
            }
            INSTALL | REMOVE | UPGRADE => {
                ensure!(
                    self.policy.package_actions,
                    "Package transactions are disabled by policy"
                );
                ensure!(pkg_name(target), "Invalid package target");
                let p = self.package(target)?;
                if action == INSTALL {
                    ensure!(p["installed"] == false, "Package already installed")
                }
                if action == REMOVE {
                    ensure!(p["installed"] == true, "Package is not installed")
                }
                let packages = self
                    .host
                    .run("pacman", &["-Q"], 8, 4 * 1024 * 1024)?
                    .success()?;
                let (transaction_sha256, summary) = self.transaction_preview(action, target)?;
                json!({"target":p,"installed_sha256":digest(packages.as_bytes()),"transaction_sha256":transaction_sha256,"summary":summary})
            }
            _ => bail!("This operation is advisory only"),
        };
        Ok((
            digest(&serde_json::to_vec(&json!([action, target, state]))?),
            state,
        ))
    }
    pub fn plan(&self, kind: &str, target: &str) -> Result<Preview> {
        let action = match kind {
            "install" => INSTALL,
            "remove" => REMOVE,
            "restart" => RESTART,
            "update" => UPGRADE,
            _ => bail!("Unsupported maintenance kind"),
        };
        if action == RESTART {
            for_op(Op::Service).validate("inspect", json!({"unit":target}).as_object().unwrap())?;
            ensure!(
                target.ends_with(".service"),
                "Supply the exact systemd service name including .service"
            );
        } else {
            ensure!(pkg_name(target), "Invalid package target");
        }
        self.preview(action, target, true)
    }
    pub fn model_preview(&self, args: &Args) -> Result<Preview> {
        for_op(Op::Preview).validate("propose", args)?;
        self.preview(args.string("action_type")?, args.string("target")?, false)
    }
    fn preview(&self, action: &str, target: &str, operator: bool) -> Result<Preview> {
        ensure!(
            self.policy.permits("maintenance.preview"),
            "Previews disabled"
        );
        let mut description = match action {
            RESTART => format!(
                "Restart the active system service {target}. Connections may be interrupted. The previous process cannot be restored. Verify the service is active and its activation time changed."
            ),
            INSTALL => format!(
                "Install {target} from the configured repositories with a full upgrade. Review pacman's dependency and version list at its own prompt before confirming. Keep a tested backup. Package changes have no automatic rollback."
            ),
            REMOVE => format!(
                "Remove {target}. Programs using it could stop working. Review the transaction at the pacman prompt. Keep a backup of its data and configuration."
            ),
            UPGRADE => format!(
                "Refresh databases and upgrade the entire system, including {target} if installed and updated. Review packages in pacman first. A reboot may be needed. Keep a tested backup."
            ),
            "container_recreate_plan" => format!(
                "Review volumes, network settings and downtime before recreating {target}. Container recreation requires manual configuration review."
            ),
            "cleanup_stale_files" => format!(
                "Inspect ownership, retention and backups for {target}. No files will be removed by the assistant."
            ),
            "config_update_preview" => format!(
                "Review the configuration for {target}. Prepare a diff and a backup before any manual edits."
            ),
            _ => bail!("Unsupported maintenance action"),
        };
        let gate = if action == UPGRADE && !operator {
            Err(anyhow::anyhow!(
                "A system-wide upgrade must be initiated in a terminal with nautical plan update"
            ))
        } else if matches!(action, UPGRADE | INSTALL | REMOVE) && !std::io::stdin().is_terminal() {
            Err(anyhow::anyhow!("Pacman requires an interactive terminal"))
        } else {
            self.precondition(action, target)
        };
        let (fingerprint, state) = match gate {
            Ok(f) => f,
            Err(e) => {
                return Ok(Preview {
                    id: String::new(),
                    action: action.into(),
                    target: target.into(),
                    description: format!("{description}\nReason unavailable: {e}."),
                    executable: false,
                    expires_at: 0,
                });
            }
        };
        if let Some(summary) = state["summary"].as_str() {
            description.push_str(&format!("\n\n{summary}"));
            if action != REMOVE {
                description.push_str("\nThe live refresh may change the list. Decline pacman's confirmation if anything differs from your intent.");
            }
        }
        let token = random_token()?;
        let expires_at = epoch() + TTL;
        self.store.db.execute("INSERT INTO pending(id,project,action,target,fingerprint,expires_at) VALUES(?1,?2,?3,?4,?5,?6)",
            params![digest(token.as_bytes()),self.project,action,target,fingerprint,expires_at])?;
        self.store
            .audit(self.project, action, target, "previewed")?;
        Ok(Preview {
            id: token,
            action: action.into(),
            target: target.into(),
            description,
            executable: true,
            expires_at,
        })
    }
    fn consume(&self, id: &str) -> Result<(String, String, String, i64)> {
        ensure!(
            id.len() == 32 && id.bytes().all(|c| c.is_ascii_hexdigit()),
            "Invalid confirmation code"
        );
        self.store.db.query_row("DELETE FROM pending WHERE id=?1 AND project=?2 RETURNING action,target,fingerprint,expires_at",
            params![digest(id.as_bytes()),self.project],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?)))
            .optional()?.context("No pending proposal for this project and code. It may have expired or already been used")
    }
    pub fn cancel(&self, id: &str) -> Result<()> {
        let (action, target, _, _) = self.consume(id)?;
        self.store
            .audit(self.project, &action, &target, "cancelled")
    }
    pub fn approve(&self, id: &str, confirm: bool, interactive: bool) -> Result<Value> {
        ensure!(
            confirm,
            "Explicit --confirm is required. Nothing was changed"
        );
        let (action, target, expected, expiry) = self.consume(id)?;
        self.store
            .audit(self.project, &action, &target, "confirmation received")?;
        let result = self.execute(&action, &target, &expected, expiry, interactive);
        let status = match &result {
            Ok(v) if v["verified"] == true => "verified",
            Ok(_) => "verification inconclusive",
            Err(_) => "failed or rejected",
        };
        self.store.audit(self.project, &action, &target, status)?;
        result
    }
    fn execute(
        &self,
        action: &str,
        target: &str,
        expected: &str,
        expiry: i64,
        interactive: bool,
    ) -> Result<Value> {
        ensure!(
            expiry > epoch() && expiry <= epoch() + TTL,
            "Confirmation expired. Request a new preview"
        );
        let (actual, before) = self.precondition(action, target)?;
        ensure!(
            actual == expected && epoch() < expiry,
            "State changed. Request a new preview"
        );
        if action == RESTART {
            let result = self.host.run(
                "systemctl",
                &["--system", "try-restart", "--", target],
                60,
                4096,
            )?;
            result.success().context(
                "Restart did not complete. Check service status and polkit authorization",
            )?;
        } else {
            Self::pacman(action, target, interactive)?;
        }
        // A successful exit status only means the operation returned. No
        // response can claim success without an independent observation.
        self.postcondition(action,target,&before)
            .context("Operation returned, but verification failed. Inspect the current state before trying again")
    }
    fn pacman(action: &str, target: &str, interactive: bool) -> Result<()> {
        ensure!(
            interactive && std::io::stdin().is_terminal() && std::io::stdout().is_terminal(),
            "Use an interactive terminal for the pacman confirmation prompt"
        );
        let mut command = Command::new("/usr/bin/sudo");
        command
            .env_clear()
            .env("PATH", "/usr/bin")
            .env("LC_ALL", "C")
            .args(["--", "/usr/bin/pacman"]);
        match action {
            INSTALL => {
                command.args(["-Syu", "--", target]);
            }
            REMOVE => {
                command.args(["-R", "--", target]);
            }
            UPGRADE => {
                command.arg("-Syu");
            }
            _ => bail!("Unsupported transaction"),
        }
        ensure!(
            command
                .status()
                .context("Unable to invoke sudo for pacman")?
                .success(),
            "Pacman did not finish successfully. Inspect the transaction output"
        );
        Ok(())
    }
    fn postcondition(&self, action: &str, target: &str, before: &Value) -> Result<Value> {
        ensure!(
            self.policy.permits("maintenance.verify"),
            "Verification disabled by policy"
        );
        let (check, verified, observation) = match action {
            RESTART => {
                let after = self.service(target)?;
                let changed = active_since(&after)
                    .zip(active_since(before))
                    .is_some_and(|(new, old)| new > old);
                let ok =
                    after["active_state"] == "active" && after["load_state"] == "loaded" && changed;
                ("service_active_with_new_activation_time", ok, after)
            }
            UPGRADE => {
                let r = self.host.cmd("pacman", &["-Qu"])?;
                let none_pending =
                    r.code == 1 && r.out.is_empty() && r.err.is_empty() && !r.truncated;
                (
                    "no_pending_repository_updates",
                    none_pending,
                    json!({"pending_count":r.out.lines().count(),"truncated":r.truncated,"query_status":r.code}),
                )
            }
            INSTALL | REMOVE => {
                let p = self.package(target)?;
                if action == INSTALL {
                    (
                        "package_installed",
                        p["installed"] == true && p["version"].is_string(),
                        p,
                    )
                } else {
                    ("package_absent", p["installed"] == false, p)
                }
            }
            _ => bail!("Unknown postcondition"),
        };
        Ok(
            json!({"target":target,"action":action,"check":check,"verified":verified,"evidence":observation,"checked_at":epoch()}),
        )
    }
    pub fn verify(&self, args: &Args) -> Result<Value> {
        for_op(Op::Verify).validate("verify", args)?;
        ensure!(
            self.policy.permits("maintenance.verify"),
            "Verification is disabled"
        );
        let target = args.string("target")?;
        let (healthy, observed) = match args.string("check_type")? {
            "service_active" => {
                let v = self.service(target)?;
                (v["active_state"] == "active", v)
            }
            "inodes_recovered" => {
                let v = self.observation(Op::Inodes, json!({"mount_id":target}))?;
                (v["inodes_free"].as_u64().is_some_and(|n| n > 0), v)
            }
            "container_healthy" => {
                let v = self.observation(Op::Container, json!({"container_name":target}))?;
                (v["health"] == "healthy", v)
            }
            "package_verified" => {
                let v = self.observation(Op::Integrity, json!({"package_name":target}))?;
                (v["status"] == "ok", v)
            }
            _ => bail!("Unsupported postcondition"),
        };
        Ok(
            json!({"target":target,"healthy":healthy,"details":observed.to_string(),"observation_only":true}),
        )
    }
}

fn active_since(state: &Value) -> Option<u64> {
    state["active_since_monotonic"].as_str()?.parse().ok()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::host::fixture::Fake;
    #[test]
    fn preview_is_one_use_and_cannot_cross_projects() -> Result<()> {
        let host = Fake::default().with(
            "systemctl",
            "ActiveState=active\nLoadState=loaded\nActiveEnterTimestampMonotonic=12",
        );
        let db = Store::temp();
        let prefs = Prefs::default();
        let mut policy = Policy::default();
        let guard = Guard {
            host: &host,
            prefs: &prefs,
            policy: &policy,
            store: &db,
            project: "a",
        };
        assert!(!guard.plan("restart", "demo.service")?.executable);
        policy.restart_services.push("demo.service".into());
        let guard = Guard {
            host: &host,
            prefs: &prefs,
            policy: &policy,
            store: &db,
            project: "a",
        };
        let p = guard.plan("restart", "demo.service")?;
        assert!(p.executable);
        assert!(guard.approve(&p.id, false, false).is_err());
        assert!(
            Guard {
                project: "b",
                ..guard
            }
            .approve(&p.id, true, false)
            .is_err()
        );
        guard.cancel(&p.id)?;
        assert!(guard.approve(&p.id, true, false).is_err());
        let p = guard.plan("restart", "demo.service")?;
        db.db.execute("UPDATE pending SET expires_at=0", [])?;
        assert!(guard.approve(&p.id, true, false).is_err());
        let p = guard.plan("restart", "demo.service")?;
        db.db.execute("UPDATE pending SET fingerprint='old'", [])?;
        assert!(guard.approve(&p.id, true, false).is_err());
        assert!(
            !host
                .calls
                .borrow()
                .iter()
                .any(|s| s.contains("try-restart"))
        );
        let p = guard.plan("restart", "demo.service")?;
        assert_eq!(guard.approve(&p.id, true, false)?["verified"], false);
        assert!(guard.approve(&p.id, true, false).is_err());
        assert_eq!(
            host.calls
                .borrow()
                .iter()
                .filter(|s| s.contains("try-restart"))
                .count(),
            1
        );
        Ok(())
    }
    #[test]
    fn confirmation_always_reads_back_a_new_activation_time() -> Result<()> {
        use crate::host::Output;
        use std::cell::Cell;
        #[derive(Default)]
        struct Restart {
            restarts: Cell<u8>,
            status_reads: Cell<u8>,
        }
        impl Host for Restart {
            fn run(&self, exe: &str, args: &[&str], _: u32, _: usize) -> Result<Output> {
                assert_eq!(exe, "systemctl");
                let out = if args.contains(&"try-restart") {
                    self.restarts.set(self.restarts.get() + 1);
                    String::new()
                } else {
                    assert!(args.contains(&"show"));
                    self.status_reads.set(self.status_reads.get() + 1);
                    format!(
                        "LoadState=loaded\nActiveState=active\nActiveEnterTimestampMonotonic={}",
                        12 + self.restarts.get()
                    )
                };
                Ok(Output {
                    code: 0,
                    out,
                    err: String::new(),
                    truncated: false,
                })
            }
            fn file(&self, _: &str) -> Result<String> {
                bail!("No fixture")
            }
            fn uid(&self) -> u32 {
                1000
            }
            fn rootless_socket(&self) -> Result<String> {
                bail!("No socket")
            }
        }
        let h = Restart::default();
        let db = Store::temp();
        let prefs = Prefs::default();
        let policy = Policy {
            restart_services: vec!["demo.service".into()],
            ..Default::default()
        };
        let guard = Guard {
            host: &h,
            prefs: &prefs,
            policy: &policy,
            store: &db,
            project: "work",
        };
        let preview = guard.plan("restart", "demo.service")?;
        assert_eq!(h.status_reads.get(), 1);
        assert_eq!(h.restarts.get(), 0);
        let after = guard.approve(&preview.id, true, false)?;
        assert_eq!(after["verified"], true);
        assert_eq!(after["check"], "service_active_with_new_activation_time");
        assert_eq!(h.status_reads.get(), 3);
        assert_eq!(h.restarts.get(), 1);
        assert_eq!(db.audit_log("work")?[0]["outcome"], "verified");
        Ok(())
    }
    #[test]
    fn package_postconditions_reject_incomplete_evidence() -> Result<()> {
        let db = Store::temp();
        let prefs = Prefs::default();
        let policy = Policy::default();
        let mut h = Fake::default()
            .with("pacman -Q -- demo", "demo 4.2-7")
            .with("pacman -Qu", "pending-pkg 1 -> 2")
            .with(
                "pacman -Sup --print-format %n %v -- demo",
                "demo 4.2-7\nfixture 1.0-1",
            );
        let check = |host: &Fake, action: &str| -> Result<Value> {
            Guard {
                host,
                prefs: &prefs,
                policy: &policy,
                store: &db,
                project: "project",
            }
            .postcondition(action, "demo", &Value::Null)
        };
        let guard = Guard {
            host: &h,
            prefs: &prefs,
            policy: &policy,
            store: &db,
            project: "project",
        };
        let (_, preview) = guard.transaction_preview(INSTALL, "demo")?;
        assert!(preview.contains("demo 4.2-7") && preview.contains("fixture 1.0-1"));
        assert_eq!(check(&h, INSTALL)?["verified"], true);
        assert_eq!(check(&h, REMOVE)?["verified"], false);
        assert_eq!(check(&h, UPGRADE)?["verified"], false);
        h.outputs.insert(
            "pacman -Q -- demo".into(),
            (
                1,
                String::new(),
                "error: package 'demo' was not found".into(),
            ),
        );
        assert_eq!(check(&h, INSTALL)?["verified"], false);
        assert_eq!(check(&h, REMOVE)?["verified"], true);
        h.outputs.insert(
            "pacman -Q -- demo".into(),
            (1, String::new(), "error: database not found".into()),
        );
        assert!(check(&h, REMOVE).is_err());
        h.outputs
            .insert("pacman -Qu".into(), (1, String::new(), String::new()));
        assert_eq!(check(&h, UPGRADE)?["verified"], true);
        h.outputs.insert(
            "pacman -Qu".into(),
            (1, String::new(), "warning: unreadable sync database".into()),
        );
        assert_eq!(check(&h, UPGRADE)?["verified"], false);
        assert!(check(&h, "invented action").is_err());
        Ok(())
    }
}
