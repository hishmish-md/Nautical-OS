//! Explicit operator-only project marker inventory. The model registry has no
//! operation for probing a path. Only fixed labels can leave this module.
use crate::{
    cli::Memory,
    config::{Paths, Policy, Prefs, digest},
    engine::Reply,
    store::Store,
};
use anyhow::{Context, Result, anyhow, ensure};
use serde::Serialize;
use serde_json::json;
use std::{collections::BTreeSet, io::Read, path::PathBuf};

#[cfg(target_os = "linux")]
mod linux;
#[cfg(target_os = "linux")]
mod markers;

type Labels = BTreeSet<&'static str>;
pub(crate) mod map;

const SUMMARY_TITLE: &str =
    "Project markers only. Versions, contents and running state are unverified.";
const PARTIAL: &str = "Partial inventory. Some entries could not be checked.";
#[derive(Default, Debug, Serialize)]
struct Inventory {
    toolchains: Labels,
    manifests: Labels,
    lockfiles: Labels,
    deployment: Labels,
    documentation: Labels,
    tests: Labels,
    ci: Labels,
    workspaces: Labels,
    truncated: bool,
}

impl Inventory {
    fn groups(&self) -> [(&'static str, &Labels); 8] {
        [
            ("Toolchains", &self.toolchains),
            ("Packages", &self.manifests),
            ("Locks", &self.lockfiles),
            ("Deployment", &self.deployment),
            ("Documentation", &self.documentation),
            ("Tests", &self.tests),
            ("CI", &self.ci),
            ("Workspaces", &self.workspaces),
        ]
    }

    fn empty(&self) -> bool {
        self.groups().iter().all(|(_, set)| set.is_empty())
    }

    fn summary(&self) -> String {
        let mut lines = vec![SUMMARY_TITLE.to_string()];
        if self.truncated {
            lines.push(PARTIAL.into());
        }
        if self.empty() {
            lines.push("No recognized markers in the inspected directories.".into());
        }
        for (name, set) in self.groups() {
            if !set.is_empty() {
                let mut labels = String::new();
                for (index, label) in set.iter().enumerate() {
                    if labels.len() + label.len() > 132 {
                        labels.push_str(&format!(" and {} more", set.len() - index));
                        break;
                    }
                    if index > 0 {
                        labels.push_str(", ");
                    }
                    labels.push_str(label);
                }
                lines.push(format!("{name} · {labels}"));
            }
        }
        lines.join("\n")
    }
}

fn chosen_path(cmd: &Memory) -> Result<PathBuf> {
    ensure!(
        cmd.path.is_some() != cmd.path_stdin,
        "Choose one directory with --path or --path-stdin"
    );
    if let Some(path) = &cmd.path {
        return Ok(path.clone());
    }
    let mut raw = Vec::new();
    std::io::stdin()
        .lock()
        .take(4098)
        .read_to_end(&mut raw)
        .map_err(|_| anyhow!("Unable to read a directory path"))?;
    if raw.last() == Some(&b'\n') {
        raw.pop();
        if raw.last() == Some(&b'\r') {
            raw.pop();
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::ffi::OsStringExt;
        Ok(std::ffi::OsString::from_vec(raw).into())
    }
    #[cfg(not(unix))]
    {
        Ok(PathBuf::from(
            String::from_utf8(raw).map_err(|_| anyhow!("Invalid path"))?,
        ))
    }
}

pub fn scan(cmd: &Memory, paths: &Paths) -> Result<Reply> {
    ensure!(
        !cmd.global && !cmd.machine && cmd.id.is_none() && !cmd.stdin && cmd.text.is_empty(),
        "Use a single explicit project and directory for memory scan"
    );
    let project = cmd
        .project
        .as_deref()
        .context("Choose the project explicitly with --project NAME")?;
    ensure!(
        cmd.save || cmd.ttl_days.is_none(),
        "A time limit applies only with --save"
    );
    let days = cmd.ttl_days.unwrap_or(7);
    ensure!(
        (1..=3650).contains(&days),
        "TTL must be between 1 and 3650 days"
    );
    if let Some(expected) = &cmd.expect {
        ensure!(
            cmd.save && expected.len() == 64 && expected.bytes().all(|b| b.is_ascii_hexdigit()),
            "Supply the preview SHA-256 with --save"
        );
    }
    let prefs = Prefs::load(paths).map_err(|_| anyhow!("Cannot read assistant preferences"))?;
    let policy = Policy::load().map_err(|_| anyhow!("Cannot read assistant permissions"))?;
    let memory_enabled = prefs.memory && policy.permits("memory.lookup");
    ensure!(
        !cmd.save || memory_enabled,
        "Memory is disabled. No project inventory was saved"
    );
    let path = chosen_path(cmd)?;
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .context("Home directory unavailable")?;
    let (inventory, identity) = inspect(&path, &home)?;
    let preview = digest(&serde_json::to_vec(&(
        "project-markers-v1",
        project,
        identity,
        &inventory,
    ))?);
    if let Some(expected) = &cmd.expect {
        ensure!(
            preview.eq_ignore_ascii_case(expected),
            "The directory or detected markers changed. Review a new preview before saving"
        );
    }
    let text = inventory.summary();
    let can_save = memory_enabled && !inventory.empty();
    let mut id = None;
    let mut expires_at = None;
    let header = if cmd.save {
        ensure!(
            can_save,
            "No recognized markers. Existing notes are unchanged"
        );
        let (row, expires) = Store::open(&paths.data)
            .and_then(|store| store.project_snapshot(project, &text, days))
            .map_err(|_| anyhow!("Could not save this project inventory"))?;
        id = Some(row);
        expires_at = Some(expires);
        format!("Saved project inventory #{row} for {project} · {days} days")
    } else {
        format!("Project preview · {project} · nothing saved")
    };
    let mut message = format!(
        "{header}\n{text}\n\nChecked selected directory entries only. File contents and links were skipped."
    );
    if !cmd.save && can_save {
        message.push_str(
            "\nSaving replaces this project's previous unedited inventory. Manual notes are kept.",
        );
    } else if !memory_enabled {
        message.push_str("\nSaving is unavailable while memory is disabled.");
    }
    Ok((
        message,
        json!({"scope":project,"scope_type":"project","source":"project inventory",
        "saved":cmd.save,"can_save":can_save,"id":id,"ttl_days":cmd.save.then_some(days),
        "expires_at":expires_at,"preview_sha256":preview,"text":text,"inventory":inventory}),
    ))
}

#[cfg(target_os = "linux")]
use linux::inspect;
#[cfg(not(target_os = "linux"))]
fn inspect(_: &std::path::Path, _: &std::path::Path) -> Result<(Inventory, (u64, u64))> {
    anyhow::bail!("Project inventories require Linux")
}
