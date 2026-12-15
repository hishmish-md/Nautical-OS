use super::{date, value};
use crate::{
    Page, Ui,
    bridge::{Job, Memory, Scope},
    state,
    widgets::*,
};
use gtk::{Align, glib, prelude::*};
use std::rc::Rc;

mod map;

fn open_project(ui: &Rc<Ui>, button: &gtk::Button, project: String) {
    ui.click(button, move |u| {
        if u.project() == project {
            u.rebuild(Page::Memory);
        } else {
            u.set_project(&project);
        }
    });
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page(
        "Memory",
        "Review saved facts by scope. Never save passwords, API tokens, private keys or sensitive logs.",
    );
    let tabs = gtk::Stack::builder()
        .hhomogeneous(false)
        .vhomogeneous(false)
        .build();
    let links = gtk::StackSwitcher::builder()
        .stack(&tabs)
        .halign(Align::Start)
        .build();
    body.append(&links);
    body.append(&tabs);
    let (current, project_load) = notes(ui, Scope::Project(ui.project()));
    let (shared, global_load) = notes(ui, Scope::Shared);
    let (machine, machine_load) = notes(ui, Scope::Machine);
    tabs.add_titled(&current, Some("project"), "This project");
    tabs.add_titled(&shared, Some("global"), "Shared notes");
    tabs.add_titled(&machine, Some("machine"), "System");
    let overview = column(12);
    let summary = card();
    summary.append(&title(
        "Project overview",
        "See how many active notes each project has. Select a project to inspect its notes.",
    ));
    let status = info("");
    let load = button("Refresh overview", "");
    load.set_halign(Align::Start);
    summary.append(&load);
    summary.append(&status);
    overview.append(&summary);
    overview.append(&map::build(ui));
    let projects = column(9);
    overview.append(&projects);
    tabs.add_titled(&overview, Some("overview"), "Overview");
    let controls = load.downgrade();
    let target = projects.downgrade();
    ui.click(&load, move |u| {
        let Some(controls) = controls.upgrade() else {
            return;
        };
        let Some(target) = target.upgrade() else {
            return;
        };
        let w = Rc::downgrade(u);
        let status_copy = status.clone();
        clear(&target);
        wait(
            &controls,
            &status,
            "Reading project summary…",
            Job::overview(),
            move |r| {
                let Some(u) = w.upgrade() else {
                    return;
                };
                if r.ok
                    && let Some(rows) = r.data["projects"].as_array()
                {
                    status_copy.set_visible(rows.is_empty());
                    if rows.is_empty() {
                        status_copy.set_text("No active notes yet.");
                    }
                    for item in rows {
                        let project = value(item, "scope").to_owned();
                        let b = gtk::Button::new();
                        let line = row(10);
                        line.append(&icon("folder-symbolic"));
                        let desc = format!(
                            "{} active  ·  Updated {}",
                            item["count"],
                            date(&item["updated_at"])
                        );
                        line.append(&title(&project, &desc));
                        if !matches!(project.as_str(), "global" | "machine")
                            && state::is_project(&project)
                        {
                            line.append(&icon("go-next-symbolic"));
                            open_project(&u, &b, project);
                        } else {
                            b.set_sensitive(false);
                        }
                        b.set_child(Some(&line));
                        target.append(&b);
                    }
                }
            },
        );
    });
    project_load.emit_clicked();
    tabs.connect_visible_child_name_notify(move |t| match t.visible_child_name().as_deref() {
        Some("global") => global_load.emit_clicked(),
        Some("machine") => machine_load.emit_clicked(),
        Some("overview") => load.emit_clicked(),
        _ => project_load.emit_clicked(),
    });
    scroll
}

fn notes(ui: &Rc<Ui>, project: Scope) -> (gtk::Box, gtk::Button) {
    let panel = column(12);
    let summary = card();
    let name = project.name();
    let heading = match &project {
        Scope::Project(s) => format!("Project · {s}"),
        Scope::Machine => "System notes".into(),
        Scope::Shared => "Shared notes".into(),
    };
    let description = if !ui.settings.borrow().memory {
        "Memory is disabled. You can still review and remove saved notes."
    } else if project == Scope::Machine {
        "Keep system details here. A snapshot records hardware and installed package information for seven days."
    } else if project == Scope::Shared {
        "These notes are available to all your projects."
    } else {
        "Only this project can use these notes."
    };
    summary.append(&title(&heading, description));
    let input = row(7);
    let field = entry("A preference or confirmed fact");
    let expiry =
        gtk::DropDown::from_strings(&["No expiry", "7 days", "30 days", "90 days", "1 year"]);
    let add = button("Save note", "primary");
    input.append(&field);
    input.append(&expiry);
    input.append(&add);
    input.set_sensitive(ui.settings.borrow().memory);
    summary.append(&input);
    let controls = row(8);
    let refresh = button("Refresh", "");
    let export = button("Export JSON", "");
    let forget = button("Clear notes", "danger");
    controls.append(&refresh);
    controls.append(&export);
    controls.append(&forget);
    let status = info("");
    summary.append(&controls);
    summary.append(&status);
    panel.append(&summary);
    if let Scope::Project(name) = &project {
        panel.append(&super::inventory::build(ui, name, &refresh));
    }
    let results = column(10);
    panel.append(&results);
    if project == Scope::Machine {
        let snapshot = button("Save snapshot", "");
        snapshot.set_sensitive(ui.settings.borrow().memory);
        let parent = summary.downgrade();
        let output = status.clone();
        let reload = refresh.downgrade();
        ui.click(&snapshot, move |u| {
            let parent = parent.clone();
            let output = output.clone();
            let reload = reload.clone();
            confirm(
                &u.window,
                "Save a system snapshot?",
                "Record current hardware and package information for seven days. This refreshes the previous unedited snapshot.",
                "Save snapshot",
                move || {
                    if let Some(c) = parent.upgrade() {
                        wait(&c, &output, "Taking a local snapshot…", Job::snapshot(), move |r| {
                            if r.ok
                                && let Some(b) = reload.upgrade()
                            {
                                b.emit_clicked();
                            }
                        });
                    }
                },
            );
        });
        controls.append(&snapshot);
    }
    let target = results.downgrade();
    let root = panel.downgrade();
    let p = project.clone();
    let output = status.clone();
    let reload = refresh.downgrade();
    ui.click(&refresh, move |u| {
        let (Some(t), Some(root)) = (target.upgrade(), root.upgrade()) else {
            return;
        };
        clear(&t);
        let w = Rc::downgrade(u);
        let p = p.clone();
        let output = output.clone();
        let reload = reload.clone();
        let label = output.clone();
        wait(
            &root,
            &output,
            "Reading saved notes…",
            Job::memory(&p, Memory::List),
            move |reply| {
                let (Some(u), Some(reload)) = (w.upgrade(), reload.upgrade()) else {
                    return;
                };
                if reply.ok
                    && let Some(rows) = reply.data["entries"].as_array()
                {
                    label.set_visible(rows.is_empty());
                    if rows.is_empty() {
                        label.set_text("No saved notes in this scope.");
                    }
                    for row in rows {
                        let Some(id) = row["id"].as_u64() else {
                            continue;
                        };
                        t.append(&note(&u, p.clone(), id, row, &reload));
                    }
                }
            },
        );
    });
    let controls = input.downgrade();
    let p = project.clone();
    let output = status.clone();
    let reload = refresh.downgrade();
    let draft = field.clone();
    ui.click(&add, move |u| {
        let text = draft.text().trim().to_owned();
        if text.is_empty() {
            u.toast("Write a note first.");
            return;
        }
        let Some(c) = controls.upgrade() else {
            return;
        };
        let ttl = [0, 7, 30, 90, 365]
            .get(expiry.selected() as usize)
            .copied()
            .unwrap_or(0);
        let draft = draft.clone();
        let reload = reload.clone();
        wait(
            &c,
            &output,
            "Saving note…",
            Job::memory(&p, Memory::Add(&text)).expire(ttl),
            move |r| {
                if r.ok {
                    draft.set_text("");
                    if let Some(b) = reload.upgrade() {
                        b.emit_clicked();
                    }
                }
            },
        );
    });
    let add = add.downgrade();
    field.connect_activate(move |_| {
        if let Some(add) = add.upgrade() {
            add.grab_focus();
            add.emit_clicked();
        }
    });
    let p = project.clone();
    let controls = export.downgrade();
    let output = status.clone();
    ui.click(&export, move |u| {
        let Some(c) = controls.upgrade() else {
            return;
        };
        let scope = p.name().to_owned();
        let weak = Rc::downgrade(u);
        let output_copy = output.clone();
        wait(
            &c,
            &output,
            "Preparing private export…",
            Job::memory(&p, Memory::Export),
            move |r| {
                if r.ok {
                    output_copy.set_visible(false);
                    let Ok(data) = serde_json::to_vec_pretty(&r.data) else {
                        return;
                    };
                    let dialog = gtk::FileDialog::builder()
                        .title("Export notes")
                        .initial_name(format!("nautical-{scope}.json"))
                        .build();
                    glib::spawn_future_local(async move {
                        let Some(u) = weak.upgrade() else {
                            return;
                        };
                        if let Ok(file) = dialog.save_future(Some(&u.window)).await {
                            let Some(path) = file.path() else {
                                u.toast("Choose a local destination.");
                                return;
                            };
                            match state::write_private(&path, &data) {
                                Ok(()) => u.toast("Notes exported."),
                                Err(e) => u.toast(&e.to_string()),
                            }
                        }
                    });
                }
            },
        );
    });
    let root = panel.downgrade();
    let reload = refresh.downgrade();
    let prompt = format!("Remove every note in {name}? This cannot be undone.");
    ui.click(&forget, move |u| {
        let root = root.clone();
        let reload = reload.clone();
        let status = status.clone();
        let job = Job::memory(&project, Memory::Clear);
        confirm(
            &u.window,
            "Clear saved notes?",
            &prompt,
            "Clear notes",
            move || {
                if let Some(c) = root.upgrade() {
                    wait(&c, &status, "Removing notes…", job, move |r| {
                        if r.ok
                            && let Some(b) = reload.upgrade()
                        {
                            b.emit_clicked();
                        }
                    });
                }
            },
        );
    });
    (panel, refresh)
}

fn note(
    ui: &Rc<Ui>,
    project: Scope,
    id: u64,
    data: &serde_json::Value,
    reload: &gtk::Button,
) -> gtk::Box {
    let panel = card();
    let top = row(8);
    let text = value(data, "text");
    let words = label(text, "");
    words.set_selectable(true);
    words.set_hexpand(true);
    top.append(&words);
    let edit = icon_button("document-edit-symbolic", "Edit note");
    let delete = icon_button("user-trash-symbolic", "Remove note");
    edit.set_sensitive(ui.settings.borrow().memory);
    top.append(&edit);
    top.append(&delete);
    panel.append(&top);
    let expiry = if data["expires_at"].is_null() {
        "No expiry".to_owned()
    } else {
        format!("Expires {}", date(&data["expires_at"]))
    };
    let meta = format!(
        "{}  ·  {}  ·  Created {}\nVerified {}  ·  {}",
        value(data, "source"),
        value(data, "confidence"),
        date(&data["created_at"]),
        date(&data["verified_at"]),
        expiry
    );
    panel.append(&label(&meta, "footnote"));
    let form = row(8);
    form.set_visible(false);
    let draft = entry("Update note");
    draft.set_text(text);
    let save = button("Update", "primary");
    form.append(&draft);
    form.append(&save);
    panel.append(&form);
    let output = info("");
    panel.append(&output);
    let f = form.downgrade();
    let d = draft.clone();
    ui.click(&edit, move |_| {
        if let Some(f) = f.upgrade() {
            f.set_visible(!f.is_visible());
            if f.is_visible() {
                d.grab_focus();
            }
        }
    });
    let root = panel.downgrade();
    let re = reload.downgrade();
    let p = project.clone();
    let status = output.clone();
    ui.click(&save, move |u| {
        let text = draft.text().trim().to_string();
        if text.is_empty() {
            u.toast("A saved note needs text.");
            return;
        }
        if let Some(c) = root.upgrade() {
            let re = re.clone();
            wait(
                &c,
                &status,
                "Updating note…",
                Job::memory(&p, Memory::Edit(id, &text)),
                move |r| {
                    if r.ok
                        && let Some(b) = re.upgrade()
                    {
                        b.emit_clicked();
                    }
                },
            );
        }
    });
    let root = panel.downgrade();
    let re = reload.downgrade();
    ui.click(&delete, move |u| {
        let root = root.clone();
        let re = re.clone();
        let output = output.clone();
        let job = Job::memory(&project, Memory::Delete(id));
        confirm(
            &u.window,
            "Remove this note?",
            "This deletion cannot be undone.",
            "Remove",
            move || {
                if let Some(c) = root.upgrade() {
                    wait(&c, &output, "Removing note…", job, move |r| {
                        if r.ok
                            && let Some(b) = re.upgrade()
                        {
                            b.emit_clicked();
                        }
                    });
                }
            },
        );
    });
    panel
}
