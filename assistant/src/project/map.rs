//! Explicit owner view, never a model tool. Derive only known marker labels
//! from still-linked inventories. No secondary cache can outlive the notes.
use super::{PARTIAL, SUMMARY_TITLE};
use crate::{
    config::{epoch, slug},
    engine::Reply,
    store::Store,
};
use anyhow::Result;
use serde::Serialize;
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

const MAX_PROJECTS: usize = 64;
// The vocabulary is a separate output boundary. A future scanner can add
// labels to single-project previews without silently sharing new categories.
const TOOLS: &[&str] = &[
    ".NET",
    "Arch packaging",
    "C or C++",
    "CMake",
    "Dart",
    "Deno",
    "Elixir",
    "Go",
    "JVM",
    "JavaScript",
    "Just",
    "Make",
    "Meson",
    "Nix",
    "PHP",
    "Python",
    "Ruby",
    "Rust",
    "Shell",
    "Swift",
    "TypeScript",
];
const DEPLOY: &[&str] = &[
    "Ansible",
    "Container build",
    "Deployment directory",
    "Docker Compose",
    "Helm",
    "Helm directory",
    "Infrastructure directory",
    "Kubernetes directory",
    "Kustomize",
    "Terraform",
    "Vagrant",
    "systemd units",
];

#[derive(Serialize, Default)]
struct Summary {
    scope: String,
    verified_at: i64,
    expires_at: i64,
    partial: bool,
    toolchains: BTreeSet<&'static str>,
    deployment: BTreeSet<&'static str>,
}

impl Summary {
    fn read(&mut self, text: &str) {
        let mut lines = text.lines();
        if lines.next() != Some(SUMMARY_TITLE) {
            self.partial = true;
            return;
        }
        for line in lines {
            if line == PARTIAL {
                self.partial = true;
                continue;
            }
            let (labels, allowed) = if line.starts_with("Toolchains · ") {
                (&mut self.toolchains, TOOLS)
            } else if line.starts_with("Deployment · ") {
                (&mut self.deployment, DEPLOY)
            } else {
                continue;
            };
            let content = line.split_once(" · ").unwrap().1;
            for raw in content.split(", ") {
                // The human summary abbreviates long lists with "and N more".
                let item = if let Some((name, _)) = raw.split_once(" and ") {
                    self.partial = true;
                    name
                } else {
                    raw
                };
                if let Some(&known) = allowed.iter().find(|name| **name == item) {
                    labels.insert(known);
                } else {
                    self.partial = true;
                }
            }
        }
    }
}

#[derive(Serialize)]
struct Common<'a> {
    group: &'static str,
    label: &'static str,
    projects: Vec<&'a str>,
}

pub fn compare(store: &Store) -> Result<Reply> {
    let now = epoch();
    // The foreign key links to the exact generated note. Editing, forgetting,
    // clearing or replacing it severs that link inside a single transaction.
    let mut query = store.db.prepare(
        "SELECT m.scope, m.verified_at, m.expires_at, substr(m.text,1,4096)
         FROM project_snapshot p JOIN memories m ON m.id=p.memory_id AND m.scope=p.scope
         WHERE m.expires_at>?1 ORDER BY m.scope LIMIT ?2",
    )?;
    let mut rows = query.query(rusqlite::params![now, MAX_PROJECTS + 1])?;
    let mut projects = Vec::new();
    let mut truncated = false;
    while let Some(row) = rows.next()? {
        if projects.len() == MAX_PROJECTS {
            truncated = true;
            break;
        }
        let name: String = row.get(0)?;
        if slug(&name).is_err() {
            truncated = true;
            continue;
        }
        let mut summary = Summary {
            scope: name,
            verified_at: row.get(1)?,
            expires_at: row.get(2)?,
            ..Summary::default()
        };
        let text: String = row.get(3)?;
        summary.read(&text);
        projects.push(summary);
    }
    let mut by_label = BTreeMap::new();
    for item in &projects {
        for (group, labels) in [
            ("toolchains", &item.toolchains),
            ("deployment", &item.deployment),
        ] {
            for &label in labels {
                by_label
                    .entry((group, label))
                    .or_insert_with(Vec::new)
                    .push(item.scope.as_str());
            }
        }
    }
    let mut common = by_label
        .into_iter()
        .filter(|(_, list)| list.len() > 1)
        .map(|((group, label), projects)| Common {
            group,
            label,
            projects,
        })
        .collect::<Vec<_>>();
    common.sort_by_key(|g| std::cmp::Reverse(g.projects.len()));
    let mut text = vec![format!(
        "Project inventories · {} saved · as of {now}",
        projects.len()
    )];
    if truncated {
        text.push("Partial list. Up to 64 project inventories are shown.".into())
    }
    if projects.is_empty() {
        text.push("No active saved inventories. Preview a folder with nautical memory scan --project NAME --path DIRECTORY and review the markers before saving.".into());
    } else {
        text.push("Only unedited, unexpired scan markers are compared. A shared label does not establish a dependency, installed version or running service.".into());
        if !common.is_empty() {
            text.push("\nShared markers".into());
            for item in &common {
                text.push(format!("{} · {}", item.label, item.projects.join(", ")));
            }
        }
        text.push("\nBy project".into());
        for item in &projects {
            let labels = item
                .toolchains
                .iter()
                .chain(&item.deployment)
                .copied()
                .collect::<Vec<_>>();
            let mark = if item.partial { " · partial" } else { "" };
            let list = if labels.is_empty() {
                "No matching markers".into()
            } else {
                labels.join(", ")
            };
            text.push(format!(
                "{}{} · {list} · expires {}",
                item.scope, mark, item.expires_at
            ));
        }
    }
    Ok((
        text.join("\n"),
        json!({"schema":1,"as_of":now,"projects":projects,"common":common,"truncated":truncated}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::project::Inventory;

    fn sample() -> String {
        let mut inventory = Inventory::default();
        inventory.toolchains.extend(["Rust", "Python"]);
        inventory.deployment.insert("Docker Compose");
        inventory.summary()
    }
    #[test]
    fn compare_only_active_linked_scans_and_drop_edits() -> Result<()> {
        let db = Store::temp();
        db.add_memory("private", "A private manual note", None)?;
        db.snapshot("Machine information stays separate", 5)?;
        db.add_memory("alpha", "A sensitive project note", None)?;
        let (id, _) = db.project_snapshot("alpha", &sample(), 5)?;
        db.project_snapshot("beta", &sample(), 7)?;
        db.project_snapshot("old", &sample(), 7)?;
        db.db
            .execute("UPDATE memories SET expires_at=1 WHERE scope='old'", [])?;
        let (text, data) = compare(&db)?;
        assert_eq!(data["projects"].as_array().unwrap().len(), 2);
        assert_eq!(data["common"].as_array().unwrap().len(), 3);
        assert_eq!(data["common"][0]["projects"], json!(["alpha", "beta"]));
        for secret in ["private", "sensitive", "Machine information", "old"] {
            assert!(!text.contains(secret) && !data.to_string().contains(secret));
        }
        db.edit_memory("alpha", id, &sample(), None)?;
        let (_, data) = compare(&db)?;
        assert_eq!(data["projects"][0]["scope"], "beta");
        assert_eq!(data["common"], json!([]));
        db.remove_memory("beta", None)?;
        assert_eq!(compare(&db)?.1["projects"], json!([]));
        Ok(())
    }
    #[test]
    fn unrecognized_values_and_abbreviated_lists_never_escape() -> Result<()> {
        let db = Store::temp();
        let input = format!(
            "{SUMMARY_TITLE}\nToolchains · Python, UnknownMarker, Rust and 4 more\nLocks · DoNotShow\nDeployment · /secret/path"
        );
        db.project_snapshot("reef", &input, 7)?;
        let (text, data) = compare(&db)?;
        assert_eq!(data["projects"][0]["partial"], true);
        assert_eq!(data["projects"][0]["toolchains"], json!(["Python", "Rust"]));
        for secret in ["UnknownMarker", "DoNotShow", "/secret"] {
            assert!(!text.contains(secret) && !data.to_string().contains(secret));
        }
        db.project_snapshot("reef", "unrecognized legacy format", 7)?;
        let (_, data) = compare(&db)?;
        assert_eq!(data["projects"][0]["toolchains"], json!([]));
        assert_eq!(data["projects"][0]["partial"], true);
        Ok(())
    }

    #[test]
    fn comparison_limit_is_visible() -> Result<()> {
        let db = Store::temp();
        for n in 0..=MAX_PROJECTS {
            db.project_snapshot(&format!("item-{n:02}"), &sample(), 4)?;
        }
        let (_, data) = compare(&db)?;
        assert_eq!(data["truncated"], true);
        assert_eq!(data["projects"].as_array().unwrap().len(), MAX_PROJECTS);
        assert_eq!(
            data["common"][0]["projects"].as_array().unwrap().len(),
            MAX_PROJECTS
        );
        Ok(())
    }
}
