//! Shared presentation and cancellation for the two voluntary local checks.
use crate::{
    Page, Ui,
    bridge::Stop,
    checks::{Issue, Kind, Report},
    widgets::*,
};
use gtk::{Align, gio, glib, prelude::*};
use std::{
    cell::RefCell,
    rc::Rc,
    time::{Duration, Instant},
};

#[derive(Clone)]
pub(super) struct Run {
    stop: Rc<RefCell<Option<Stop>>>,
    output: glib::WeakRef<gtk::Box>,
}

impl Run {
    pub fn clear(&self) {
        if let Some(stop) = self.stop.borrow().as_ref() {
            stop.cancel();
        }
        if let Some(output) = self.output.upgrade() {
            clear(&output);
            output.set_visible(false);
        }
    }
}

pub(super) fn reveal(widget: &gtk::Box) {
    // The allocation still reflects the last report during the callback.
    widget.add_tick_callback(|widget, _| {
        let weak = widget.downgrade();
        glib::idle_add_local_once(move || {
            if let Some(widget) = weak.upgrade()
                && widget.is_mapped()
                && let Some(view) = widget
                    .ancestor(gtk::Viewport::static_type())
                    .and_downcast::<gtk::Viewport>()
            {
                view.scroll_to(&widget, None);
            }
        });
        glib::ControlFlow::Break
    });
}

pub(super) fn review_chat(ui: &Rc<Ui>) {
    ui.goto(Page::Settings);
    // Focus the existing switch, keeping any unsaved form edits intact.
    if let Some(toggle) = ui.chat_only.upgrade() {
        if let Some(tabs) = toggle
            .ancestor(gtk::Stack::static_type())
            .and_downcast::<gtk::Stack>()
        {
            tabs.set_visible_child_name("assistant");
        }
        toggle.grab_focus();
        toggle.add_tick_callback(|toggle, _| {
            let page = toggle
                .ancestor(gtk::ScrolledWindow::static_type())
                .and_downcast::<gtk::ScrolledWindow>();
            glib::idle_add_local_once(move || {
                if let Some(page) = page {
                    let scroll = page.vadjustment();
                    scroll.set_value(scroll.upper());
                }
            });
            glib::ControlFlow::Break
        });
    }
}

fn show(ui: &Rc<Ui>, output: &gtk::Box, report: Report) {
    let heading = row(10);
    let name = label(report.headline, "heading");
    name.set_hexpand(true);
    if report.caution {
        name.add_css_class("error");
    }
    heading.append(&name);
    if let Ok(clock) = glib::DateTime::now_local()
        && let Ok(stamp) = clock.format("%H:%M")
    {
        let time = label(&format!("Sample  ·  {stamp}"), "pill");
        time.set_valign(Align::Center);
        time.set_wrap(false);
        heading.append(&time);
    }
    output.append(&heading);
    output.append(&label(&report.summary, ""));
    if !report.observations.is_empty() {
        let group = column(8);
        group.add_css_class("report");
        for (key, value) in report.observations {
            let line = row(10);
            let caption = label(key, "author");
            caption.set_valign(Align::Start);
            caption.set_width_request(124);
            line.append(&caption);
            let observation = label(&value, "");
            observation.set_hexpand(true);
            observation.set_selectable(true);
            line.append(&observation);
            group.append(&line);
        }
        output.append(&group);
    }
    if !report.details.is_empty() {
        let details = gtk::Expander::new(Some(&format!(
            "Review findings and skipped checks ({})",
            report.details.len()
        )));
        let body = info(&report.details.join("\n\n"));
        body.set_margin_top(8);
        details.set_child(Some(&body));
        let section = output.downgrade();
        details.connect_expanded_notify(move |details| {
            if details.is_expanded()
                && let Some(panel) = section.upgrade()
            {
                reveal(&panel);
            }
        });
        output.append(&details);
    }
    output.append(&label(report.limits, "muted"));
    if report.review_chat {
        let review = button("Review Chat only", "");
        review.set_halign(Align::Start);
        review.set_tooltip_text(Some(
            "Open Assistant settings without changing your preference",
        ));
        ui.click(&review, review_chat);
        output.append(&review);
    }
}

pub(super) fn build(ui: &Rc<Ui>, kind: Kind) -> (gtk::Box, Run) {
    let (name, description, action, working) = match kind {
        Kind::Model => (
            "Response samples",
            "Send sample prompts to the current local server. This skips your chat history and never starts a model.",
            "Test running model",
            "Checking local replies",
        ),
        Kind::Hardware => (
            "Hardware readiness",
            "Check boot files, audio and memory locally. This may query an active NVIDIA GPU.",
            "Check hardware",
            "Reading local indicators",
        ),
    };
    let panel = card();
    let header = row(14);
    header.append(&title(name, description));
    let launch = button(action, "");
    launch.set_tooltip_text(Some(&format!(
        "Run this local check for up to {} seconds",
        Kind::SECONDS
    )));
    header.append(&launch);
    panel.append(&header);
    let busy = row(9);
    let spinner = gtk::Spinner::new();
    let progress = label("", "muted");
    busy.append(&spinner);
    busy.append(&progress);
    busy.set_visible(false);
    panel.append(&busy);
    let output = column(10);
    output.set_visible(false);
    panel.append(&output);

    let running = Run {
        stop: Default::default(),
        output: output.downgrade(),
    };
    let leaving = running.clone();
    panel.connect_unmap(move |_| leaving.clear());
    let check = running.clone();
    let trigger = launch.downgrade();
    let target = panel.downgrade();
    let missing = label(kind.error(Issue::Unavailable), "muted");
    missing.set_visible(false);
    panel.append(&missing);
    let availability = launch.downgrade();
    panel.connect_map(move |_| {
        let Some(launch) = availability.upgrade() else {
            return;
        };
        let user = super::tools::desktop_session();
        let present = user && super::tools::installed(kind.program());
        if !user {
            missing.set_text("Run checks from a regular desktop session.");
        }
        missing.set_visible(!present);
        launch.set_sensitive(present);
    });

    ui.click(&launch, move |ui| {
        let Some(launch) = trigger.upgrade() else {
            return;
        };
        if let Some(stop) = check.stop.borrow().as_ref() {
            stop.cancel();
            launch.set_sensitive(false);
            progress.set_text("Cancelling the local check…");
            return;
        }
        clear(&output);
        output.set_visible(false);
        if !super::tools::desktop_session() || !super::tools::installed(kind.program()) {
            output.append(&label(kind.error(Issue::Unavailable), "error"));
            output.set_visible(true);
            return;
        }
        let stop = Stop::default();
        check.stop.replace(Some(stop.clone()));
        launch.set_label("Cancel check");
        launch.set_tooltip_text(Some("Cancel this check and discard any partial report"));
        launch.add_css_class("danger");
        busy.set_visible(true);
        spinner.start();
        progress.set_text(&format!("{working}…  Up to {} seconds.", Kind::SECONDS));
        if let Some(panel) = target.upgrade() {
            reveal(&panel);
        }
        let started = Instant::now();
        let clock = progress.clone();
        let token = stop.clone();
        let timer = glib::timeout_add_local(Duration::from_secs(1), move || {
            if !token.cancelled() {
                clock.set_text(&format!(
                    "{working}…  {} s elapsed  ·  {} s limit",
                    started.elapsed().as_secs(),
                    Kind::SECONDS
                ));
            }
            glib::ControlFlow::Continue
        });
        let observer = stop.clone();
        let active = check.clone();
        let spinner = spinner.clone();
        let busy = busy.clone();
        let output = output.clone();
        let owner = Rc::downgrade(ui);
        let target = target.clone();
        // Keep the event loop alive until a worker cancelled at window close
        // has reaped its helper. No service or model is stopped by this action.
        let guard = ui.window.application().map(|app| app.hold());
        glib::spawn_future_local(async move {
            let outcome = gio::spawn_blocking(move || kind.run(&stop))
                .await
                .unwrap_or(Err(Issue::Failed));
            timer.remove();
            active.stop.take();
            drop(guard);
            spinner.stop();
            busy.set_visible(false);
            launch.remove_css_class("danger");
            launch.set_label(action);
            launch.set_tooltip_text(Some(&format!(
                "Run this local check for up to {} seconds",
                Kind::SECONDS
            )));
            launch.set_sensitive(
                super::tools::desktop_session() && super::tools::installed(kind.program()),
            );
            let (Some(ui), Some(panel)) = (owner.upgrade(), target.upgrade()) else {
                return;
            };
            if !panel.is_mapped() {
                return;
            }
            let outcome = if observer.cancelled() {
                Err(Issue::Cancelled)
            } else {
                outcome
            };
            match outcome {
                Ok(report) => show(&ui, &output, report),
                Err(issue) => {
                    let style = if issue == Issue::Cancelled {
                        "muted"
                    } else {
                        "error"
                    };
                    output.append(&label(kind.error(issue), style));
                }
            }
            output.set_visible(true);
            reveal(&panel);
        });
    });
    (panel, running)
}
