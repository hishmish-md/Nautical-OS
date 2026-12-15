//! Manual, project-scoped inventory. A preview can be discarded without ever
//! creating a note. The selected path stays in memory only until the next action.
use crate::{
    Page, Ui,
    bridge::{Job, Reply, Stop},
    widgets::*,
};
use gtk::{Align, glib, prelude::*};
use serde::Deserialize;
use serde_json::Value;
use std::{
    cell::{Cell, RefCell},
    path::PathBuf,
    rc::Rc,
};

#[derive(Deserialize)]
struct Inventory {
    scope: String,
    scope_type: String,
    source: String,
    saved: bool,
    can_save: bool,
    id: Option<u64>,
    ttl_days: Option<u32>,
    expires_at: Option<u64>,
    text: String,
    preview_sha256: String,
    inventory: Value,
}

const GROUPS: [&str; 8] = [
    "toolchains",
    "manifests",
    "lockfiles",
    "deployment",
    "documentation",
    "tests",
    "ci",
    "workspaces",
];

impl Inventory {
    fn checked(data: Value, project: &str, expected: Option<&str>) -> Option<Self> {
        let result: Self = serde_json::from_value(data).ok()?;
        if result.scope != project
            || result.scope_type != "project"
            || result.source != "project inventory"
            || result.saved != expected.is_some()
            || result.preview_sha256.len() != 64
            || !result
                .preview_sha256
                .bytes()
                .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
            || result.text.trim().is_empty()
            || result.text.len() > 4096
            || result.text.contains(['/', '\\'])
            || result.text.chars().any(|c| c.is_control() && c != '\n')
            || !result.inventory["truncated"].is_boolean()
        {
            return None;
        }
        let mut markers = 0;
        for key in GROUPS {
            let labels = result.inventory[key].as_array()?;
            for name in labels {
                let name = name.as_str()?;
                if name.is_empty()
                    || name.len() > 64
                    || !name
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b". +-_".contains(&b))
                {
                    return None;
                }
                markers += 1;
            }
        }
        if markers > 256 || (markers == 0 && result.can_save) {
            return None;
        }
        if let Some(digest) = expected {
            if result.preview_sha256 != digest
                || !result.can_save
                || result.id? == 0
                || result.ttl_days? != 7
                || result.expires_at? <= crate::state::now()
            {
                return None;
            }
        } else if result.id.is_some() || result.ttl_days.is_some() || result.expires_at.is_some() {
            return None;
        }
        Some(result)
    }

    fn empty(&self) -> bool {
        GROUPS
            .iter()
            .all(|key| self.inventory[*key].as_array().is_none_or(Vec::is_empty))
    }
}

// Do not reflect paths, CLI arguments, stderr or unrecognized helper messages.
fn failure(message: &str) -> &'static str {
    if message.contains("markers changed") {
        "The folder or detected markers changed. Choose the folder again to review a fresh preview."
    } else if message.contains("disabled") {
        "Memory is disabled. No inventory was saved."
    } else if message.contains("single project")
        || message.contains("home root")
        || message.contains("specific project")
    {
        "Choose one project inside a collection. Home, system and private folders are excluded."
    } else if message.contains("symlinks") {
        "Choose a readable local folder without symbolic links."
    } else if message.contains("timed out") {
        "The check timed out. Refresh the project notes before trying again."
    } else {
        "Could not verify the project inventory. Check that the assistant supports folder previews and try again."
    }
}

struct Panel {
    project: String,
    root: glib::WeakRef<gtk::Box>,
    output: glib::WeakRef<gtk::Box>,
    reload: glib::WeakRef<gtk::Button>,
    preview: RefCell<Option<Stop>>,
    generation: Cell<u64>,
}

impl Panel {
    fn discard(&self) {
        self.generation.set(self.generation.get().wrapping_add(1));
        if let Some(stop) = self.preview.take() {
            stop.cancel();
        }
        if let Some(output) = self.output.upgrade() {
            clear(&output);
            output.set_visible(false);
        }
    }

    fn request(self: &Rc<Self>, ui: &Rc<Ui>, folder: PathBuf, expected: Option<&str>) {
        let (Some(root), Some(output)) = (self.root.upgrade(), self.output.upgrade()) else {
            return;
        };
        let saving = expected.is_some();
        if ui.project() != self.project
            || ui.current.get() != Page::Memory
            || !root.is_mapped()
            || !root.is_sensitive()
            || (saving && !ui.settings.borrow().memory)
        {
            return;
        }
        self.discard();
        output.set_visible(true);
        let Some(job) = Job::project_inventory(&self.project, &folder, expected) else {
            output.append(&label(
                "Choose a local project folder and try again.",
                "error",
            ));
            return;
        };
        let generation = self.generation.get();
        root.set_sensitive(false);
        output.append(&label(
            if saving {
                "Verifying the preview and saving…"
            } else {
                "Checking local project markers…"
            },
            "muted",
        ));
        let panel = self.clone();
        let owner = Rc::downgrade(ui);
        let expected = expected.map(str::to_owned);
        let stop = start(job, move |reply| {
            let Some(ui) = owner.upgrade() else {
                return;
            };
            root.set_sensitive(true);
            if panel.generation.get() != generation || ui.project() != panel.project {
                if saving && let Some(reload) = panel.reload.upgrade() {
                    reload.emit_clicked();
                }
                return;
            }
            panel.preview.take();
            clear(&output);
            let Reply { ok, message, data } = reply;
            if !ok {
                output.append(&label(failure(&message), "error"));
            } else if let Some(result) =
                Inventory::checked(data, &panel.project, expected.as_deref())
            {
                if result.saved {
                    output.append(&label("Inventory saved for seven days. Review or remove it in this project’s notes.", "author"));
                    if let Some(reload) = panel.reload.upgrade() {
                        reload.emit_clicked();
                    }
                } else {
                    panel.present(&ui, &output, folder, result);
                }
            } else {
                output.append(&label(
                    "Unexpected inventory response. Refresh notes and check the assistant version.",
                    "error",
                ));
            }
            super::check::reveal(&root);
        });
        if !saving {
            self.preview.replace(Some(stop));
        }
    }

    fn present(
        self: &Rc<Self>,
        ui: &Rc<Ui>,
        output: &gtk::Box,
        folder: PathBuf,
        result: Inventory,
    ) {
        let heading = row(8);
        let name = label(&format!("Preview  ·  {}", self.project), "heading");
        name.set_hexpand(true);
        heading.append(&name);
        let state = if result.inventory["truncated"] == true {
            "Partial preview"
        } else {
            "Unsaved"
        };
        heading.append(&label(state, "pill"));
        output.append(&heading);
        output.append(&info(&result.text));
        let allowed = result.can_save && ui.settings.borrow().memory;
        let note = if result.empty() {
            "No recognized markers to save. Existing project notes are unchanged."
        } else if allowed {
            "Saving replaces this project’s last unedited inventory. Manual notes are kept."
        } else {
            "Saving is unavailable while memory is disabled. Review Settings → Privacy."
        };
        output.append(&label(note, "muted"));
        let controls = row(8);
        controls.set_halign(Align::End);
        let discard = button("Discard preview", "");
        let panel = self.clone();
        discard.connect_clicked(move |_| panel.discard());
        controls.append(&discard);
        if allowed {
            let save = button("Save for 7 days", "primary");
            let panel = self.clone();
            let hash = result.preview_sha256;
            let generation = self.generation.get();
            ui.click(&save, move |ui| {
                if panel.generation.get() == generation {
                    panel.request(ui, folder.clone(), Some(&hash));
                }
            });
            controls.append(&save);
        }
        output.append(&controls);
    }
}

pub(super) fn build(ui: &Rc<Ui>, project: &str, reload: &gtk::Button) -> gtk::Box {
    let root = card();
    let heading = row(12);
    heading.append(&title(
        "Project inventory",
        "Preview tools, tests and deployment markers in one folder. File contents and links are skipped.",
    ));
    let browse = button("Choose folder", "");
    heading.append(&browse);
    root.append(&heading);
    let output = column(10);
    output.set_visible(false);
    root.append(&output);
    let panel = Rc::new(Panel {
        project: project.to_owned(),
        root: root.downgrade(),
        output: output.downgrade(),
        reload: reload.downgrade(),
        preview: RefCell::new(None),
        generation: Cell::new(0),
    });
    let leaving = panel.clone();
    root.connect_unmap(move |_| leaving.discard());
    if !super::tools::desktop_session() || !super::tools::installed("/usr/bin/nautical") {
        browse.set_sensitive(false);
        root.append(&label(
            "Folder previews need the assistant package and a regular desktop session.",
            "muted",
        ));
    }
    ui.click(&browse, move |ui| {
        let owner = Rc::downgrade(ui);
        let panel = panel.clone();
        let generation = panel.generation.get();
        super::folder::pick(&ui.window, move |folder| {
            if panel.generation.get() == generation
                && let Some(ui) = owner.upgrade()
            {
                panel.request(&ui, folder, None);
            }
        });
    });
    root
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn preview() -> Value {
        json!({
            "scope": "drift", "scope_type": "project", "source": "project inventory",
            "saved": false, "can_save": true, "id": null, "ttl_days": null, "expires_at": null,
            "preview_sha256": "f".repeat(64), "text":"Toolchains · C or C++, Rust",
            "inventory": {"toolchains": ["C or C++","Rust"], "manifests":["Cargo"], "lockfiles":[],
                "deployment":[], "documentation":[], "tests":[], "ci":[], "workspaces":[], "truncated": false}
        })
    }

    #[test]
    fn no_cross_project_save_or_unreviewed_response() {
        let mut data = preview();
        assert!(Inventory::checked(data.clone(), "drift", None).is_some());
        assert!(Inventory::checked(data.clone(), "other", None).is_none());
        let token = "f".repeat(64);
        assert!(Inventory::checked(data.clone(), "drift", Some(&token)).is_none());
        data["saved"] = json!(true);
        data["id"] = json!(5);
        data["ttl_days"] = json!(7);
        data["expires_at"] = json!(crate::state::now() + 604800);
        assert!(Inventory::checked(data.clone(), "drift", Some(&token)).is_some());
        assert!(Inventory::checked(data.clone(), "drift", Some(&"a".repeat(64))).is_none());
        assert!(Inventory::checked(data.clone(), "drift", None).is_none());
        data["ttl_days"] = json!(30);
        assert!(Inventory::checked(data, "drift", Some(&token)).is_none());
    }

    #[test]
    fn disabled_empty_partial_and_malformed_previews() {
        let mut data = preview();
        data["can_save"] = json!(false);
        data["inventory"]["truncated"] = json!(true);
        let partial = Inventory::checked(data.clone(), "drift", None).unwrap();
        assert!(!partial.can_save && !partial.empty());
        for key in GROUPS {
            data["inventory"][key] = json!([]);
        }
        assert!(
            Inventory::checked(data.clone(), "drift", None)
                .unwrap()
                .empty()
        );
        data["can_save"] = json!(true);
        assert!(Inventory::checked(data, "drift", None).is_none());
        let mut misplaced = preview();
        misplaced["text"] = json!("/project/private path");
        assert!(Inventory::checked(misplaced, "drift", None).is_none());
        let mut malformed = preview();
        malformed["inventory"]["ci"] = json!(["/tmp/fixture"]);
        assert!(Inventory::checked(malformed, "drift", None).is_none());
        assert!(!failure("/tmp/fixture").contains("fixture"));
    }
}
