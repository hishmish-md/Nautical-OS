use super::{date, value};
use crate::{
    Ui,
    bridge::{Diagnostic, Job},
    widgets::*,
};
use gtk::{Align, prelude::*};
use serde_json::Value;
use std::rc::Rc;

mod report;
use report::{Filter, Report, Status, plain};

type Mode = (&'static str, &'static str);
const MODES: [Mode; 9] = [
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

fn available_modes(docker: bool) -> Vec<Mode> {
    MODES
        .into_iter()
        .filter(|(_, flag)| docker || *flag != "--docker")
        .collect()
}

#[derive(Clone)]
struct Form {
    modes: Vec<Mode>,
    mode: gtk::DropDown,
    project: gtk::Entry,
    service: gtk::Entry,
    save: gtk::CheckButton,
    explain: gtk::CheckButton,
}

impl Form {
    fn flag(&self) -> &'static str {
        self.modes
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
    header: gtk::Box,
    caption: gtk::Label,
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
        // A comparison report also contains the raw current checks. The CLI's
        // comparison text is the only content to display or copy in this mode.
        let detailed = !compare && reply.data["checks"].is_array();
        let report = if detailed {
            let Some(report) = Report::read(&reply.data) else {
                self.error("The report is incomplete or its counts disagree. Run a fresh check.");
                return;
            };
            Some(report)
        } else {
            None
        };
        self.notice.set_visible(false);
        self.message.set_text(&reply.message);
        clear(&self.details);
        if let Some(report) = report {
            let mode = value(&reply.data, "mode");
            let title = MODES
                .iter()
                .find(|(_, flag)| flag.strip_prefix("--") == Some(mode))
                .map(|(title, _)| *title)
                .unwrap_or("Report");
            let prefix = if saved { "Saved · " } else { "" };
            let date = date(&reply.data["timestamp"]);
            self.caption
                .set_text(&format!("{prefix}{title}  ·  {date}"));
            render_report(&self.details, &reply.data, report);
        }
        self.message.set_visible(!detailed);
        self.details.set_visible(detailed);
        self.caption.set_visible(detailed);
        self.copy.set_label(if compare {
            "Copy comparison"
        } else {
            "Copy report"
        });
        self.copy.set_tooltip_text(Some(if detailed {
            "Copy the original text for all checks, including rows hidden by the filter"
        } else {
            "Copy the displayed text"
        }));
        self.header.set_visible(true);
    }
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page(
        "Diagnostics",
        "Inspect this device without making changes. No model is required.",
    );
    let panel = card();
    let form = column(11);
    let docker = std::path::Path::new("/usr/bin/docker").is_file();
    let modes = available_modes(docker);
    let names: Vec<_> = modes.iter().map(|m| m.0).collect();
    let fields = Form {
        mode: gtk::DropDown::from_strings(&names),
        modes: modes.clone(),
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
            let flag = modes.get(mode.selected() as usize).map(|item| item.1);
            let previous = flag == Some("--last");
            security.set_visible(flag == Some("--security"));
            filters.set_visible(docker && matches!(flag, Some("--docker" | "--full")));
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
        header: row(8),
        caption: label("", "heading"),
        details: column(7),
        copy: button("Copy report", "flat"),
    };
    output.message.add_css_class("mono");
    output.details.set_visible(false);
    output.caption.set_hexpand(true);
    output.header.append(&output.caption);
    output.header.append(&output.copy);
    output.header.set_visible(false);
    panel.append(&output.notice);
    panel.append(&output.message);
    panel.append(&output.header);
    panel.append(&output.details);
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
        "Off by default. A daily background check uses CPU, memory and disk and replaces your last saved report.",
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
        ui.click(&b, move |u| {
            if let Some(c) = controls.upgrade() {
                let output = output.clone();
                let submit = move || {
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
                };
                if enable == Some(true) {
                    confirm(
                        &u.window,
                        "Enable daily background checks?",
                        "A quick check uses CPU, memory and disk each day. A missed check can run when you sign in. Each run replaces the last saved report. No AI model starts. You can disable the schedule here.",
                        "Enable daily checks",
                        submit,
                    );
                } else {
                    submit();
                }
            }
        });
        buttons.append(&b);
    }
    schedule.append(&buttons);
    schedule.append(&status);
    body.append(&schedule);
    scroll
}

#[test]
fn desktop_report_flags_do_not_shift_when_docker_is_absent() {
    let desktop = available_modes(false);
    assert_eq!(desktop[4], ("Desktop", "--desktop"));
    assert_eq!(desktop.last(), Some(&("Last saved report", "--last")));
    assert!(!desktop.iter().any(|(_, flag)| *flag == "--docker"));
    assert_eq!(available_modes(true), MODES);
}

fn render_report(container: &gtk::Box, data: &Value, report: Report<'_>) {
    container.append(&label(report.summary(), "muted"));
    let filters = row(14);
    filters.update_property(&[gtk::accessible::Property::Label("Filter diagnostic checks")]);
    filters.set_margin_top(3);
    container.append(&filters);
    let rows = Rc::new(
        report
            .rows
            .iter()
            .map(|&(status, check)| (status, check_row(status, check)))
            .collect::<Vec<_>>(),
    );
    let all = gtk::CheckButton::with_label(&format!("All ({})", rows.len()));
    let attention = gtk::CheckButton::with_label(&format!("Attention ({})", report.attention));
    let unavailable =
        gtk::CheckButton::with_label(&format!("Unavailable ({})", report.unavailable));
    attention.set_group(Some(&all));
    unavailable.set_group(Some(&all));
    all.set_active(true);
    let empty = label(
        "No checks in this view. Choose All to see the report.",
        "muted",
    );
    empty.set_visible(false);
    for (button, filter) in [
        (all, Filter::All),
        (attention, Filter::Attention),
        (unavailable, Filter::Unavailable),
    ] {
        let rows = rows.clone();
        let empty = empty.clone();
        button.connect_toggled(move |button| {
            if !button.is_active() {
                return;
            }
            let mut visible = false;
            for (status, widget) in rows.iter() {
                let show = filter.shows(*status);
                widget.set_visible(show);
                visible |= show;
            }
            empty.set_visible(!visible);
        });
        filters.append(&button);
    }
    if let Some(text) = data["explanation"].as_str() {
        let explanation = gtk::Expander::new(Some("Local model explanation"));
        explanation.set_child(Some(&info(&plain(text))));
        explanation.set_expanded(true);
        container.append(&explanation);
    }
    if let Some(text) = data["explanation_error"].as_str() {
        container.append(&label(
            &format!("Explanation unavailable. {}", plain(text)),
            "error",
        ));
    }
    let divider = column(0);
    divider.add_css_class("divider");
    container.append(&divider);
    container.append(&empty);
    for (_, widget) in rows.iter() {
        container.append(widget);
    }
}

fn check_row(status: Status, check: &Value) -> gtk::Expander {
    let (icon_name, state) = match status {
        Status::Attention => ("dialog-warning-symbolic", "Review"),
        Status::Unavailable => ("dialog-question-symbolic", "Unavailable"),
        Status::Observed => ("dialog-information-symbolic", "Observed"),
    };
    let name = value(check, "check");
    let note = report::interpretation(check, status);
    let line = row(9);
    line.set_hexpand(true);
    let symbol = icon(icon_name);
    symbol.set_valign(Align::Start);
    symbol.set_margin_top(2);
    symbol.add_css_class(if status == Status::Attention {
        "error"
    } else {
        "arrow"
    });
    line.append(&symbol);
    let words = column(2);
    words.set_hexpand(true);
    let caption = row(8);
    let heading = label(name, "suggestion-text");
    heading.set_hexpand(true);
    caption.append(&heading);
    let badge = label(
        state,
        if status == Status::Attention {
            "pill"
        } else {
            "muted"
        },
    );
    badge.set_wrap(false);
    caption.append(&badge);
    words.append(&caption);
    if !note.is_empty() {
        words.append(&label(&note, "muted"));
    }
    line.append(&words);
    let expander = gtk::Expander::new(None);
    expander.set_label_widget(Some(&line));
    expander.set_hexpand(true);
    expander.set_margin_top(4);
    let spoken = format!("{name}. {state}. {note}");
    expander.update_property(&[gtk::accessible::Property::Label(&spoken)]);
    let content = column(6);
    content.set_margin_top(7);
    if let Some(context) = report::context(check, status) {
        content.append(&label(context, ""));
    }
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
    let details = info(&plain(&evidence));
    details.add_css_class("mono");
    content.append(&details);
    expander.set_child(Some(&content));
    expander
}
