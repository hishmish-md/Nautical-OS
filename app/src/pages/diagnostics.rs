use super::{date, value};
use crate::{
    Ui,
    bridge::{Diagnostic, Job},
    widgets::*,
};
use gtk::{Align, prelude::*};
use std::rc::Rc;

const MODES: [(&str, &str); 9] = [
    ("Quick overview", "--quick"),
    ("Full report", "--full"),
    ("Graphics", "--gpu"),
    ("Storage", "--storage"),
    ("Docker", "--docker"),
    ("Desktop", "--desktop"),
    ("Boot", "--boot"),
    ("Local security", "--security"),
    ("Last saved report", "--last"),
];

#[derive(Clone)]
struct Form {
    mode: gtk::DropDown,
    project: gtk::Entry,
    service: gtk::Entry,
    save: gtk::CheckButton,
    explain: gtk::CheckButton,
}

impl Form {
    fn flag(&self) -> &'static str {
        MODES
            .get(self.mode.selected() as usize)
            .map(|item| item.1)
            .unwrap_or("")
    }
    fn job(&self, compare: bool) -> Result<Job, &'static str> {
        let action = if compare {
            Diagnostic::Compare
        } else {
            Diagnostic::Run {
                save: self.save.is_active(),
                explain: self.explain.is_active(),
            }
        };
        let mode = self.flag();
        if matches!(mode, "--full" | "--docker") {
            Job::diagnose(mode, action, &self.project.text(), &self.service.text())
        } else {
            Job::diagnose(mode, action, "", "")
        }
    }
}

#[derive(Clone)]
struct ResultView {
    notice: gtk::Label,
    message: gtk::Label,
    details: gtk::Box,
    copy: gtk::Button,
}

impl ResultView {
    fn error(&self, reason: &str) {
        // Keep the previous report in place on errors. No fallback check or save.
        self.notice.set_text(reason);
        self.notice.add_css_class("error");
        self.notice.set_visible(true);
    }

    fn show(&self, reply: crate::bridge::Reply, compare: bool, saved: bool) {
        if reply.message.contains('\0') {
            self.error("The assistant returned an invalid report.");
            return;
        }
        if !reply.ok {
            self.error(&reply.message);
            return;
        }
        if compare && !reply.data["comparison"].is_object() {
            self.error("The installed assistant did not return a comparison. Check its version.");
            return;
        }
        self.notice.set_visible(false);
        self.message.set_text(&reply.message);
        clear(&self.details);
        // A comparison report also contains the raw current checks. The CLI's
        // comparison text is the only content to display or copy in this mode.
        let detailed = !compare && reply.data["checks"].is_array();
        if detailed {
            render_report(&self.details, &reply.data, saved);
        }
        self.message.set_visible(!detailed);
        self.details.set_visible(detailed);
        self.copy.set_label(if compare {
            "Copy comparison"
        } else {
            "Copy report"
        });
        self.copy.set_visible(true);
    }
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page(
        "Diagnostics",
        "Inspect this device without making changes. No model is required.",
    );
    let panel = card();
    let form = column(11);
    let fields = Form {
        mode: gtk::DropDown::from_strings(&MODES.map(|item| item.0)),
        project: entry("Compose project"),
        service: entry("Service (optional)"),
        save: gtk::CheckButton::with_label("Save report locally"),
        explain: gtk::CheckButton::with_label("Explain with the local model"),
    };
    let controls = row(10);
    fields.mode.set_hexpand(true);
    let run = button("Run check", "primary");
    controls.append(&fields.mode);
    controls.append(&run);
    form.append(&controls);

    let security = label(
        "Review package integrity, local permissions and firewall services. A running service alone cannot confirm which rules apply.",
        "muted",
    );
    security.set_visible(false);
    form.append(&security);

    let filters = row(10);
    for (field, name) in [
        (&fields.project, "Compose project"),
        (&fields.service, "Compose service"),
    ] {
        field.update_property(&[gtk::accessible::Property::Label(name)]);
        filters.append(field);
    }
    fields.project.set_tooltip_text(Some(
        "Optional Docker Compose project, independent of your chat project",
    ));
    fields
        .service
        .set_tooltip_text(Some("Optional service within the named Compose project"));
    filters.set_visible(false);
    form.append(&filters);

    let flags = row(12);
    fields.save.set_tooltip_text(Some(
        "Running a check with Save selected replaces the last saved report.",
    ));
    flags.append(&fields.save);
    flags.append(&fields.explain);
    form.append(&flags);
    let divider = column(0);
    divider.add_css_class("divider");
    form.append(&divider);

    let line = row(12);
    let compare = button("Compare with saved report", "");
    let hint = "Checks the same mode and filters once, without saving or using a model.";
    let help = label(hint, "muted");
    help.set_hexpand(true);
    line.append(&compare);
    line.append(&help);
    form.append(&line);
    {
        let save = fields.save.clone();
        let run = run.downgrade();
        let compare = compare.downgrade();
        fields.mode.connect_selected_notify(move |mode| {
            let flag = MODES.get(mode.selected() as usize).map(|item| item.1);
            let previous = flag == Some("--last");
            security.set_visible(flag == Some("--security"));
            filters.set_visible(matches!(flag, Some("--docker" | "--full")));
            save.set_sensitive(!previous);
            if previous {
                save.set_active(false);
            }
            if let Some(control) = run.upgrade() {
                control.set_label(if previous { "Open report" } else { "Run check" });
            }
            if let Some(control) = compare.upgrade() {
                control.set_sensitive(!previous && flag.is_some());
            }
            help.set_text(if previous {
                "Select a live check to compare."
            } else {
                hint
            });
        });
    }
    panel.append(&form);
    let output = ResultView {
        notice: info(""),
        message: info(""),
        details: column(7),
        copy: button("Copy report", "flat"),
    };
    output.message.add_css_class("mono");
    output.details.set_visible(false);
    output.copy.set_halign(Align::Start);
    output.copy.set_visible(false);
    panel.append(&output.notice);
    panel.append(&output.message);
    panel.append(&output.details);
    panel.append(&output.copy);
    for (trigger, comparing) in [(&run, false), (&compare, true)] {
        let form = form.downgrade();
        let fields = fields.clone();
        let result = output.clone();
        ui.click(trigger, move |_| {
            let Some(form) = form.upgrade() else { return };
            if !form.is_sensitive() {
                return;
            }
            let job = match fields.job(comparing) {
                Ok(job) => job,
                Err(error) => return result.error(error),
            };
            let saved = fields.flag() == "--last";
            form.set_sensitive(false);
            result.notice.remove_css_class("error");
            result.notice.set_visible(true);
            result.notice.set_text(if comparing {
                "Comparing a fresh check with the saved report…"
            } else if saved {
                "Opening the last saved report…"
            } else {
                "Inspecting this computer…"
            });
            let result = result.clone();
            start(job, move |reply| {
                form.set_sensitive(true);
                result.show(reply, comparing, saved);
            });
        });
    }
    let text = output.message.clone();
    ui.click(&output.copy, move |u| {
        u.window.clipboard().set_text(&text.text());
        u.toast("Copied as plain text.");
    });
    body.append(&panel);
    let schedule = card();
    schedule.append(&title(
        "Scheduled checks",
        "Optional checks run under your user account. Turn them off at any time.",
    ));
    let buttons = row(8);
    let status = info("");
    for (name, enable) in [
        ("Check schedule", None),
        ("Enable", Some(true)),
        ("Disable", Some(false)),
    ] {
        let b = button(name, "");
        let controls = buttons.downgrade();
        let output = status.clone();
        ui.click(&b, move |_| {
            if let Some(c) = controls.upgrade() {
                let f = output.clone();
                wait(
                    &c,
                    &output,
                    "Checking schedule…",
                    Job::timer(enable),
                    move |r| {
                        if r.ok {
                            f.set_text(match enable {
                                Some(true) => "Scheduled checks enabled.",
                                Some(false) => "Scheduled checks disabled.",
                                None => "Scheduled checks enabled.",
                            });
                        } else if r.message.trim() == "disabled" {
                            f.remove_css_class("error");
                            f.set_text("Scheduled checks disabled.");
                        }
                    },
                );
            }
        });
        buttons.append(&b);
    }
    schedule.append(&buttons);
    schedule.append(&status);
    body.append(&schedule);
    scroll
}

fn render_report(container: &gtk::Box, data: &serde_json::Value, previous: bool) {
    let Some(checks) = data["checks"].as_array() else {
        return;
    };
    let date = date(&data["timestamp"]);
    let report = if previous { "Saved report" } else { "Report" };
    container.append(&label(
        &format!(
            "{report}  ·  {date}  ·  {} checks  ·  {} need attention  ·  {} unavailable",
            checks.len(),
            data["attention"],
            data["unavailable"]
        ),
        "muted",
    ));
    if let Some(text) = data["explanation"].as_str() {
        container.append(&title("Local explanation", text));
    }
    if let Some(text) = data["explanation_error"].as_str() {
        container.append(&label(&format!("Explanation unavailable. {text}"), "error"));
    }
    for check in checks {
        let line = row(8);
        let icon_name = match value(check, "status") {
            "attention" => "dialog-warning-symbolic",
            "unavailable" => "dialog-question-symbolic",
            _ => "dialog-information-symbolic",
        };
        line.append(&icon(icon_name));
        let words = label(value(check, "check"), "suggestion-text");
        words.set_hexpand(true);
        line.append(&words);
        let state = label(
            value(check, "status"),
            if check["status"] == "attention" {
                "error"
            } else {
                "pill"
            },
        );
        line.append(&state);
        let summary = gtk::Expander::new(None);
        summary.set_label_widget(Some(&line));
        summary.set_hexpand(true);
        summary.set_margin_top(5);
        let evidence = if let Some(s) = check["reason"].as_str() {
            s.to_string()
        } else {
            check["evidence"]
                .as_object()
                .into_iter()
                .flat_map(|m| m.iter())
                .filter(|(_, v)| !v.is_null())
                .map(|(key, v)| {
                    let formatted = if let Some(text) = v.as_str() {
                        text.to_string()
                    } else {
                        serde_json::to_string_pretty(v).unwrap_or_default()
                    };
                    format!("{}  ·  {formatted}", key.replace('_', " "))
                })
                .collect::<Vec<_>>()
                .join("\n")
        };
        let details = info(&evidence);
        details.add_css_class("mono");
        details.set_margin_top(7);
        summary.set_child(Some(&details));
        summary.set_expanded(check["status"] == "attention");
        container.append(&summary);
    }
}
