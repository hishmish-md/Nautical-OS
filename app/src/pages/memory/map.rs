//! An on-demand view of saved scan markers. No inventory paths, notes, chat
//! messages or model calls enter this view. Leaving the tab discards the result.
use super::{date, open_project};
use crate::{
    Page, Ui,
    bridge::{Job, Stop},
    state,
    widgets::*,
};
use gtk::{Align, glib, prelude::*};
use serde::Deserialize;
use serde_json::Value;
use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
    rc::Rc,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Comparison {
    schema: u8,
    as_of: u64,
    truncated: bool,
    projects: Vec<Project>,
    common: Vec<Shared>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Project {
    scope: String,
    verified_at: u64,
    expires_at: u64,
    partial: bool,
    toolchains: Vec<String>,
    deployment: Vec<String>,
}

#[derive(Clone, Copy, Deserialize, Eq, Ord, PartialEq, PartialOrd)]
#[serde(rename_all = "lowercase")]
enum Group {
    Toolchains,
    Deployment,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Shared {
    group: Group,
    label: String,
    projects: Vec<String>,
}

impl Comparison {
    fn checked(data: Value) -> Option<Self> {
        for key in ["projects", "common"] {
            let rows = data.get(key)?.as_array()?;
            if rows.len() > 64 || !rows.iter().all(Value::is_object) {
                return None;
            }
            if key == "common" && !rows.iter().all(|row| row["group"].is_string()) {
                return None;
            }
        }
        let result: Self = serde_json::from_value(data).ok()?;
        if result.schema != 1
            || !(1..=253_402_300_799).contains(&result.as_of)
            || !result.projects.windows(2).all(|p| p[0].scope < p[1].scope)
            || !result
                .common
                .windows(2)
                .all(|g| g[0].projects.len() >= g[1].projects.len())
        {
            return None;
        }

        // Reconstruct the membership of each label from the bounded project
        // rows. Never offer a switch or imply a relationship on a bad reply.
        let mut expected: BTreeMap<(Group, &str), Vec<&str>> = BTreeMap::new();
        for project in &result.projects {
            if !state::is_project(&project.scope)
                || !(1..=result.as_of).contains(&project.verified_at)
                || project.expires_at <= result.as_of
                || project.expires_at > 253_402_300_799
            {
                return None;
            }
            for (group, labels) in [
                (Group::Toolchains, &project.toolchains),
                (Group::Deployment, &project.deployment),
            ] {
                if labels.len() > 32 {
                    return None;
                }
                for name in labels {
                    if !(1..=40).contains(&name.len())
                        || name.trim() != name
                        || !name.bytes().any(|b| b.is_ascii_alphanumeric())
                        || !name
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b" +.-".contains(&b))
                    {
                        return None;
                    }
                    let scopes = expected.entry((group, name.as_str())).or_default();
                    let scope = project.scope.as_str();
                    if scopes.last() == Some(&scope) {
                        return None;
                    }
                    scopes.push(scope);
                }
            }
        }
        expected.retain(|_, scopes| scopes.len() > 1);
        for shared in &result.common {
            let scopes = expected.remove(&(shared.group, shared.label.as_str()))?;
            if !shared.projects.iter().map(String::as_str).eq(scopes) {
                return None;
            }
        }
        if !expected.is_empty() {
            return None;
        }
        Some(result)
    }
}

const DISABLED: &str = "Comparison needs memory lookup permission and Use saved memory in Settings → Privacy. You can still review individual notes.";
const PREVIEW: &str = "In This project, choose Project inventory → Choose folder. Review the preview and select Save for 7 days.";

fn failure(message: &str) -> &'static str {
    if message.contains("disabled")
        || message.contains("memory.lookup")
        || message.contains("memory lookup permission")
    {
        DISABLED
    } else if message.contains("timed out") {
        "Reading saved inventories took too long. Try Refresh."
    } else {
        "Comparison is unavailable. Check that the Nautical assistant supports saved inventory comparisons."
    }
}

fn detail(parent: &gtk::Box, text: String, summary: String) {
    let full = label(&text, "muted");
    full.set_selectable(true);
    if text.len() <= 120 {
        parent.append(&full);
    } else {
        let more = gtk::Expander::new(None);
        more.set_label_widget(Some(&label(&summary, "author")));
        more.set_child(Some(&full));
        parent.append(&more);
    }
}

fn shared_row(_: &Rc<Ui>, shared: &Shared) -> gtk::Box {
    let line = column(4);
    let header = row(8);
    let group = match shared.group {
        Group::Toolchains => "Toolchain",
        Group::Deployment => "Deployment",
    };
    header.append(&label(group, "pill"));
    let name = label(&shared.label, "suggestion-text");
    name.set_hexpand(true);
    header.append(&name);
    header.append(&label(
        &format!("{} projects", shared.projects.len()),
        "footnote",
    ));
    line.append(&header);
    detail(
        &line,
        shared.projects.join(", "),
        "Show project names".into(),
    );
    line
}

fn project_row(ui: &Rc<Ui>, project: &Project) -> gtk::Box {
    let line = column(4);
    let header = row(8);
    let name = one_line(&project.scope, "suggestion-text");
    name.set_tooltip_text(Some(&project.scope));
    name.set_hexpand(true);
    header.append(&name);
    if project.partial {
        header.append(&label("Partial", "pill"));
    }
    let open = button(
        if ui.project() == project.scope {
            "Open notes"
        } else {
            "Switch project"
        },
        "",
    );
    open_project(ui, &open, project.scope.clone());
    header.append(&open);
    line.append(&header);
    line.append(&label(
        &format!(
            "Saved {}  ·  Expires {}",
            date(&Value::from(project.verified_at)),
            date(&Value::from(project.expires_at))
        ),
        "footnote",
    ));
    let names = |values: &[String]| {
        if values.is_empty() {
            "None recorded".into()
        } else {
            values.join(", ")
        }
    };
    detail(
        &line,
        format!(
            "Toolchains  ·  {}\nDeployment  ·  {}",
            names(&project.toolchains),
            names(&project.deployment)
        ),
        format!(
            "Show markers  ·  Toolchains {}  ·  Deployment {}",
            project.toolchains.len(),
            project.deployment.len()
        ),
    );
    line
}

// Only build the visible chunk. Paging never contacts the assistant again.
fn paged<T: 'static>(
    ui: &Rc<Ui>,
    items: Vec<T>,
    size: usize,
    render: fn(&Rc<Ui>, &T) -> gtk::Box,
) -> gtk::Box {
    let body = column(10);
    let content = column(10);
    let count = items.len();
    let target = content.downgrade();
    let owner = Rc::downgrade(ui);
    let draw = move |index: usize| {
        let (Some(content), Some(ui)) = (target.upgrade(), owner.upgrade()) else {
            return;
        };
        let Some(chunk) = items.chunks(size).nth(index) else {
            return;
        };
        clear(&content);
        for (i, item) in chunk.iter().enumerate() {
            if i > 0 {
                content.append(&gtk::Separator::new(gtk::Orientation::Horizontal));
            }
            content.append(&render(&ui, item));
        }
    };
    draw(0);
    if count > size {
        let ranges: Vec<_> = (0..count)
            .step_by(size)
            .map(|i| format!("{}–{} of {count}", i + 1, (i + size).min(count)))
            .collect();
        let pick =
            gtk::DropDown::from_strings(&ranges.iter().map(String::as_str).collect::<Vec<_>>());
        pick.set_halign(Align::Start);
        pick.set_tooltip_text(Some("Choose rows to display"));
        pick.connect_selected_notify(move |w| draw(w.selected() as usize));
        body.append(&pick);
    }
    body.append(&content);
    body
}

fn present(ui: &Rc<Ui>, output: &gtk::Box, data: Comparison) {
    if data.truncated {
        output.append(&label(
            "Partial list. Only the projects shown here count toward shared markers.",
            "error",
        ));
    }
    let count = data.projects.len();
    let common = data.common.len();
    if count == 0 {
        output.append(&title("No current inventories to compare", PREVIEW));
        return;
    }
    let coverage = if data.projects.iter().any(|p| p.partial) {
        "Some scans are partial and may omit markers."
    } else {
        "Unedited, unexpired inventories only"
    };
    output.append(&label(
        &format!("As of {}  ·  {coverage}", date(&Value::from(data.as_of))),
        "footnote",
    ));
    output.append(&label(
        "Markers alone cannot confirm installed versions, dependencies between projects or running services.",
        "muted",
    ));
    if common == 0 {
        if count == 1 {
            output.append(&title("Save a second project to compare", PREVIEW));
        } else {
            output.append(&label(
                "No shared toolchains or deployment markers recorded.",
                "author",
            ));
        }
        output.append(&paged(ui, data.projects, 3, project_row));
        return;
    }
    let tabs = gtk::Stack::builder()
        .hhomogeneous(false)
        .vhomogeneous(false)
        .build();
    let switcher = gtk::StackSwitcher::builder()
        .stack(&tabs)
        .halign(Align::Start)
        .build();
    tabs.add_titled(
        &paged(ui, data.common, 4, shared_row),
        Some("shared"),
        &format!("Shared markers ({common})"),
    );
    tabs.add_titled(
        &paged(ui, data.projects, 3, project_row),
        Some("projects"),
        &format!("Projects ({count})"),
    );
    output.append(&switcher);
    output.append(&tabs);
}

struct Panel {
    read: glib::WeakRef<gtk::Button>,
    close: glib::WeakRef<gtk::Button>,
    output: glib::WeakRef<gtk::Box>,
    pending: RefCell<Option<Stop>>,
    generation: Cell<u64>,
}

impl Panel {
    fn clear(&self) {
        self.generation.set(self.generation.get().wrapping_add(1));
        if let Some(job) = self.pending.take() {
            job.cancel();
        }
        if let Some(read) = self.read.upgrade() {
            read.set_label("Compare");
            read.set_sensitive(true);
        }
        if let Some(close) = self.close.upgrade() {
            close.set_visible(false);
        }
        if let Some(output) = self.output.upgrade() {
            clear(&output);
            output.set_visible(false);
        }
    }

    fn request(self: &Rc<Self>, ui: &Rc<Ui>) {
        let (Some(read), Some(close), Some(output)) = (
            self.read.upgrade(),
            self.close.upgrade(),
            self.output.upgrade(),
        ) else {
            return;
        };
        if !read.is_mapped() || !read.is_sensitive() || ui.current.get() != Page::Memory {
            return;
        }
        self.clear();
        output.set_visible(true);
        close.set_visible(true);
        close.set_label("Close");
        if !ui.settings.borrow().memory {
            output.append(&label(DISABLED, "muted"));
            return;
        }
        read.set_sensitive(false);
        close.set_label("Cancel");
        output.append(&label("Reading saved inventories…", "muted"));
        let owner = Rc::downgrade(ui);
        let panel = self.clone();
        let generation = self.generation.get();
        let job = start(Job::project_map(), move |reply| {
            if generation != panel.generation.get() {
                return;
            }
            panel.pending.take();
            let Some(ui) = owner.upgrade() else {
                return;
            };
            if !read.is_mapped() || ui.current.get() != Page::Memory || !ui.settings.borrow().memory
            {
                panel.clear();
                return;
            }
            read.set_sensitive(true);
            read.set_label("Refresh");
            close.set_label("Close");
            clear(&output);
            if !reply.ok {
                output.append(&label(failure(&reply.message), "error"));
            } else if let Some(data) = Comparison::checked(reply.data) {
                present(&ui, &output, data);
            } else {
                output.append(&label(
                    "Could not verify this comparison. Check the assistant version and try Refresh.",
                    "error",
                ));
            }
        });
        self.pending.replace(Some(job));
    }
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::Box {
    let root = card();
    let header = row(10);
    let unavailable = if !ui.settings.borrow().memory {
        Some(DISABLED)
    } else if !super::super::tools::installed("/usr/bin/nautical") {
        Some("This comparison requires the Nautical assistant package.")
    } else {
        None
    };
    header.append(&title(
        "Compare saved inventories",
        unavailable.unwrap_or("Find shared toolchains and deployment markers. Results are never saved or sent to a model."),
    ));
    root.append(&header);
    let read = button("Compare", "");
    header.append(&read);
    if unavailable.is_some() {
        read.set_sensitive(false);
        return root;
    }
    let close = button("Close", "");
    close.set_tooltip_text(Some("Clear this comparison and keep saved notes"));
    close.set_visible(false);
    header.append(&close);
    let output = column(10);
    output.set_visible(false);
    root.append(&output);
    let panel = Rc::new(Panel {
        read: read.downgrade(),
        close: close.downgrade(),
        output: output.downgrade(),
        pending: RefCell::new(None),
        generation: Cell::new(0),
    });
    let leaving = panel.clone();
    root.connect_unmap(move |_| leaving.clear());
    let dismiss = panel.clone();
    close.connect_clicked(move |_| dismiss.clear());
    ui.click(&read, move |ui| panel.request(ui));
    root
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn project(scope: &str) -> Value {
        json!({
            "scope":scope, "verified_at":90, "expires_at":120, "partial":false,
            "toolchains":["C or C++", "Rust"], "deployment":["Docker Compose"]
        })
    }

    fn sample() -> Value {
        let mut beta = project("beta");
        beta["toolchains"] = json!([".NET", "Rust"]);
        beta["partial"] = json!(true);
        json!({
            "schema":1, "as_of":100, "truncated":false,
            "projects":[project("alpha"), beta],
            "common":[
                {"group":"toolchains","label":"Rust","projects":["alpha","beta"]},
                {"group":"deployment","label":"Docker Compose","projects":["alpha","beta"]}
            ]
        })
    }

    #[test]
    fn empty_partial_and_unshared_are_valid() {
        let result = Comparison::checked(sample()).unwrap();
        assert_eq!(result.common.len(), 2);
        assert!(result.projects[1].partial);
        let mut data = sample();
        data["common"] = json!([]);
        data["projects"] = json!([]);
        assert!(
            Comparison::checked(data.clone())
                .unwrap()
                .projects
                .is_empty()
        );
        let mut machine = project("machine");
        machine["toolchains"] = json!([]);
        machine["deployment"] = json!([]);
        data["projects"] = json!([project("global"), machine]);
        data["truncated"] = json!(true);
        assert!(Comparison::checked(data).unwrap().truncated);
    }

    #[test]
    fn reject_expired_malformed_and_unbounded_data() {
        for (field, value) in [
            ("scope", json!("../private")),
            ("scope", json!("beta")),
            ("verified_at", json!(101)),
            ("expires_at", json!(100)),
            ("partial", json!(1)),
            ("text", json!("unrelated note")),
            ("deployment", json!(["Docker Compose", "Docker Compose"])),
            ("toolchains", json!(["Rust", "<b>Rust</b>"])),
            ("toolchains", json!(["Rust", "A\nB"])),
            ("toolchains", json!(["Rust", "x".repeat(41)])),
            (
                "toolchains",
                json!((0..33).map(|n| format!("Tool {n}")).collect::<Vec<_>>()),
            ),
        ] {
            let mut data = sample();
            data["projects"][0][field] = value;
            assert!(Comparison::checked(data).is_none(), "{field}");
        }
        for (field, value) in [
            ("schema", json!(2)),
            ("as_of", json!(-1)),
            ("projects", json!(vec![project("alpha"); 65])),
            ("common", json!(vec![sample()["common"][0].clone(); 65])),
        ] {
            let mut data = sample();
            data[field] = value;
            assert!(Comparison::checked(data).is_none(), "{field}");
        }
    }

    #[test]
    fn reject_forged_shared_memberships_and_unfiltered_errors() {
        for (field, value) in [
            ("projects", json!(["alpha"])),
            ("projects", json!(["alpha", "alpha"])),
            ("projects", json!(["alpha", "other"])),
            ("projects", json!(["beta", "alpha"])),
            ("group", json!("deployment")),
            ("group", json!("notes")),
            ("group", json!({"toolchains":null})),
            ("label", json!("Shell")),
        ] {
            let mut data = sample();
            data["common"][0][field] = value;
            assert!(Comparison::checked(data).is_none(), "{field}");
        }
        let mut missing = sample();
        missing["common"].as_array_mut().unwrap().pop();
        assert!(Comparison::checked(missing).is_none());
        assert_eq!(failure("Memory is disabled"), DISABLED);
        assert_eq!(
            failure("Project comparison requires memory and memory lookup permission"),
            DISABLED
        );
        assert!(!failure("unknown subcommand /private/foo").contains("private"));
    }
}
