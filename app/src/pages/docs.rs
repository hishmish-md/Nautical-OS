mod discover;
mod guide;

use super::{date, value};
use crate::{
    Ui,
    bridge::{Job, Reply},
    state,
    widgets::*,
};
use gtk::prelude::*;
use std::rc::Rc;

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page(
        "Documentation",
        "Explore Linux basics offline, search local manuals or add a trusted reference.",
    );
    let search = card();
    let controls = row(8);
    let query = entry("Search indexed manuals and local documents");
    query.update_property(&[gtk::accessible::Property::Label(
        "Search indexed manuals and documents",
    )]);
    let (reference, filter) = guide::panel(&query);
    ui.guide_filter.set(Some(&filter));
    body.append(&reference);
    let go = action("system-search-symbolic", "Search", "primary");
    let sources = button("Sources", "");
    controls.append(&query);
    controls.append(&go);
    controls.append(&sources);
    search.append(&controls);
    let status = info("");
    search.append(&status);
    body.append(&search);
    let results = column(10);
    body.append(&results);
    for (b, all) in [(&go, false), (&sources, true)] {
        let c = controls.downgrade();
        let q = query.downgrade();
        let output = status.clone();
        let results = results.downgrade();
        let refresh = sources.downgrade();
        ui.click(b, move |u| {
            let (Some(c), Some(q), Some(target)) = (c.upgrade(), q.upgrade(), results.upgrade()) else {
                return;
            };
            let search = q.text().trim().to_string();
            if !all && search.is_empty() {
                u.toast("Enter a search term.");
                return;
            }
            let job = if all { Job::docs_sources() } else { Job::docs_search(&search) };
            let weak = Rc::downgrade(u);
            let status = output.clone();
            let refresh = refresh.clone();
            clear(&target);
            wait(&c, &output, "Checking the local index…", job, move |reply: Reply| {
                if !reply.ok {
                    return;
                }
                let Some(u) = weak.upgrade() else {
                    return;
                };
                if let Some(rows) = reply.data[if all { "sources" } else { "results" }].as_array() {
                    status.set_visible(rows.is_empty());
                    if rows.is_empty() {
                        status.set_text(if all {
                            "No local references have been indexed."
                        } else {
                            "No matches. Add a document or index the installed tool below."
                        });
                    }
                    for item in rows {
                        let panel = card();
                        let name = if all {
                            format!("{} {}", value(item, "tool"), value(item, "version"))
                        } else {
                            value(item, "title").to_string()
                        };
                        let meta = format!("{} {}  ·  {}  ·  {}", value(item, "tool"), value(item, "version"), value(item, "license"), date(&item["imported_at"]));
                        let line = row(10);
                        line.append(&title(&name, &meta));
                        let action = button(if all { "Remove source" } else { "Read section" }, if all { "danger" } else { "" });
                        line.append(&action);
                        panel.append(&line);
                        let origin = label(value(item, "source"), "footnote");
                        origin.set_selectable(true);
                        panel.append(&origin);
                        if all {
                            let sha = label(&format!("SHA-256  {}", value(item, "sha256")), "footnote");
                            sha.set_selectable(true);
                            panel.append(&sha);
                        } else {
                            let excerpt = label(value(item, "excerpt"), "");
                            excerpt.set_selectable(true);
                            panel.append(&excerpt);
                        }
                        let detail = info("");
                        panel.append(&detail);
                        let id = value(item, if all { "id" } else { "doc_id" }).to_owned();
                        let controls = action.downgrade();
                        let refresh = refresh.clone();
                        u.click(&action, move |u| {
                            let Some(control) = controls.upgrade() else {
                                return;
                            };
                            if all {
                                let job = Job::docs_forget(&id);
                                let refresh = refresh.clone();
                                let detail = detail.clone();
                                confirm(
                                    &u.window,
                                    "Remove this reference?",
                                    "All sections from this source will leave the index. The original file stays in place.",
                                    "Remove",
                                    move || {
                                        wait(&control, &detail, "Removing source…", job, move |r| {
                                            if r.ok
                                                && let Some(b) = refresh.upgrade()
                                            {
                                                b.emit_clicked();
                                            }
                                        });
                                    },
                                );
                            } else {
                                wait(&control, &detail, "Opening section…", Job::docs_read(&id), |_| {});
                            }
                        });
                        target.append(&panel);
                    }
                }
            });
        });
    }
    query.connect_activate(move |_| {
        go.grab_focus();
        go.emit_clicked();
    });
    let tools = card();
    tools.append(&title(
        "Installed tools",
        "Index an installed manual or README using a command name.",
    ));
    let row_tools = row(8);
    let command = entry("Tool name, e.g. systemctl");
    let index = button("Index manual", "");
    row_tools.append(&command);
    row_tools.append(&index);
    tools.append(&row_tools);
    let result = info("");
    tools.append(&result);
    tools.append(&discover::panel(&command, &result));
    let controls = row_tools.downgrade();
    ui.click(&index, move |u| {
        let tool = command.text().trim().to_string();
        if !state::is_project(&tool) {
            u.toast("Enter a tool name without paths or arguments.");
            return;
        }
        if let Some(c) = controls.upgrade() {
            wait(
                &c,
                &result,
                "Indexing the installed manual…",
                Job::docs_index(&tool),
                |_| {},
            );
        }
    });
    body.append(&tools);
    let local = card();
    local.append(&title(
        "Local document",
        "Import a UTF-8 manual, Markdown, HTML or text file up to 2 MiB.",
    ));
    let fields = row(8);
    let path = entry("File path");
    let choose = icon_button("folder-open-symbolic", "Choose a file");
    let validate = button("Check file", "");
    let import = button("Import", "");
    fields.append(&path);
    fields.append(&choose);
    fields.append(&validate);
    fields.append(&import);
    local.append(&fields);
    let status = info("");
    local.append(&status);
    let field = path.clone();
    ui.click(&choose, move |u| chooser(&u.window, &field, false));
    for (b, check) in [(&validate, true), (&import, false)] {
        let target = status.clone();
        let field = path.clone();
        let controls = fields.downgrade();
        ui.click(b, move |u| {
            let path = field.text().trim().to_string();
            if !std::path::Path::new(&path).is_absolute() {
                u.toast("Choose a local document first.");
                return;
            }
            let job = if check {
                Job::docs_validate(&path)
            } else {
                Job::docs_import(&path)
            };
            if let Some(c) = controls.upgrade() {
                wait(&c, &target, "Reading the document…", job, |_| {});
            }
        });
    }
    body.append(&local);
    let online = card();
    online.append(&title(
        "Online reference",
        "Fetch one HTTPS page from an approved documentation host. This sends a network request.",
    ));
    let url = entry("https://…");
    online.append(&url);
    let fields = row(8);
    let tool = entry("Tool");
    let version = entry("Version");
    let fetch = button("Fetch page", "");
    fields.append(&tool);
    fields.append(&version);
    fields.append(&fetch);
    online.append(&fields);
    let output = info("");
    online.append(&output);
    let controls = online.downgrade();
    ui.click(&fetch, move |u| {
        let name = tool.text().trim().to_string();
        let version = version.text().trim().to_string();
        let url = url.text().trim().to_string();
        if !state::is_project(&name) || version.is_empty() || !url.starts_with("https://") {
            u.toast("Enter a tool name, version and HTTPS address.");
            return;
        }
        if let Some(c) = controls.upgrade() {
            wait(
                &c,
                &output,
                "Fetching approved reference…",
                Job::docs_fetch(&name, &version, &url),
                |_| {},
            );
        }
    });
    body.append(&online);
    scroll
}
