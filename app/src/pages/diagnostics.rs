use super::{date, value};
use crate::{Ui, bridge::Job, widgets::*};
use gtk::{Align, prelude::*};
use std::rc::Rc;

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page(
        "Diagnostics",
        "Inspect this device without making changes. No model is required.",
    );
    let panel = card();
    panel.append(&title(
        "System check",
        "Choose which parts of the system to inspect.",
    ));
    let controls = row(10);
    let options = gtk::DropDown::from_strings(&[
        "Quick overview",
        "Full report",
        "Graphics",
        "Storage",
        "Docker",
        "Desktop",
        "Boot",
        "Last saved report",
    ]);
    options.set_hexpand(true);
    let run = action("media-playback-start-symbolic", "Run check", "primary");
    controls.append(&options);
    controls.append(&run);
    panel.append(&controls);
    let flags = row(12);
    let save = gtk::CheckButton::with_label("Save report locally");
    let explain = gtk::CheckButton::with_label("Explain with the local model");
    let s = save.clone();
    options.connect_selected_notify(move |dd| s.set_sensitive(dd.selected() != 7));
    flags.append(&save);
    flags.append(&explain);
    panel.append(&flags);
    let status = info("");
    status.add_css_class("mono");
    let rendered = column(7);
    rendered.set_visible(false);
    let copy = action("edit-copy-symbolic", "Copy report", "flat");
    copy.set_halign(Align::Start);
    copy.set_visible(false);
    let buttons = controls.downgrade();
    let output = status.clone();
    let show = copy.clone();
    let details = rendered.clone();
    ui.click(&run, move |_| {
        let flags = [
            "--quick",
            "--full",
            "--gpu",
            "--storage",
            "--docker",
            "--desktop",
            "--boot",
            "--last",
        ];
        if let (Some(controls), Some(flag)) =
            (buttons.upgrade(), flags.get(options.selected() as usize))
        {
            show.set_visible(false);
            clear(&details);
            details.set_visible(false);
            let show = show.clone();
            let d = details.clone();
            let raw = output.clone();
            let previous = options.selected() == 7;
            wait(
                &controls,
                &output,
                "Inspecting this computer…",
                Job::diagnose(flag, save.is_active(), explain.is_active()),
                move |r| {
                    if r.ok && r.data["checks"].is_array() {
                        render_report(&d, &r.data, previous);
                        raw.set_visible(false);
                        d.set_visible(true);
                    }
                    show.set_visible(true);
                },
            );
        }
    });
    panel.append(&status);
    panel.append(&rendered);
    panel.append(&copy);
    ui.click(&copy, move |u| {
        u.window.clipboard().set_text(&status.text());
        u.toast("Report copied.");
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
