//! The only desktop operations are status and a user-selected ISO preview.
//! Terminal examples stay static, independent of anything supplied by a mount.
use super::tools::{desktop_session, installed};
use crate::{
    Ui,
    bridge::Stop,
    checks::update::{PROGRAM, Packages, Report, Request, UNAVAILABLE},
    widgets::*,
};
use gtk::{gio, glib, prelude::*};
use std::{cell::RefCell, rc::Rc};

const CHECK: &str = "Check for offline updates";
const HINT: &str = "List installed versions and mounted ISOs without changing anything";

pub(super) fn build(ui: &Rc<Ui>) -> (gtk::Button, gtk::Box) {
    let check = button(CHECK, "");
    check.set_tooltip_text(Some(HINT));
    let output = card();
    output.set_visible(false);
    let view = Rc::new(View {
        button: check.downgrade(),
        output: output.clone(),
        active: RefCell::default(),
    });
    let leaving = view.clone();
    check.connect_unmap(move |_| {
        if let Some(stop) = leaving.active.borrow().as_ref() {
            stop.cancel();
        }
        leaving.output.set_visible(false);
        clear(&leaving.output);
    });
    ui.click(&check, move |ui| view.start(ui, Request::Status));
    (check, output)
}

struct View {
    button: glib::WeakRef<gtk::Button>,
    output: gtk::Box,
    active: RefCell<Option<Stop>>,
}

impl View {
    fn start(self: &Rc<Self>, ui: &Rc<Ui>, request: Request) {
        let Some(button) = self.button.upgrade() else {
            return;
        };
        if let Some(stop) = self.active.borrow().as_ref() {
            stop.cancel();
            button.set_sensitive(false);
            return;
        }
        clear(&self.output);
        self.output.set_visible(true);
        if !desktop_session() || !installed(PROGRAM) {
            self.heading("Offline updates unavailable");
            self.output.append(&label(UNAVAILABLE, "muted"));
            return;
        }

        let busy = row(10);
        let spinner = gtk::Spinner::new();
        spinner.start();
        busy.append(&spinner);
        let work = match &request {
            Request::Status => "Reading installed versions and mounted ISOs…",
            Request::Preview(_) => {
                "Checking package signatures, files and dependencies. Allow up to three minutes…"
            }
        };
        busy.append(&label(work, "muted"));
        self.output.append(&busy);
        button.set_label("Cancel check");
        button.set_tooltip_text(Some("Cancel and discard the report"));
        button.add_css_class("danger");
        button.grab_focus();

        let stop = Stop::default();
        self.active.replace(Some(stop.clone()));
        let view = self.clone();
        let owner = Rc::downgrade(ui);
        let guard = ui.window.application().map(|app| app.hold());
        glib::spawn_future_local(async move {
            let result = gio::spawn_blocking(move || {
                let report = request.run(&stop);
                (request, report)
            })
            .await;
            drop(guard);
            let cancelled = view.active.take().is_none_or(|stop| stop.cancelled());
            button.set_label(CHECK);
            button.set_sensitive(true);
            button.remove_css_class("danger");
            button.set_tooltip_text(Some(HINT));
            clear(&view.output);
            if cancelled || !button.is_mapped() {
                view.output.set_visible(false);
                return;
            }
            if let Some(ui) = owner.upgrade() {
                match result {
                    Ok((request, Ok(report))) => view.show(&ui, request, report),
                    result => {
                        let preview = matches!(result, Ok((Request::Preview(_), _)));
                        view.heading(if preview {
                            "Could not verify this release"
                        } else {
                            "Update status unavailable"
                        });
                        let message = match &result {
                            Ok((_, Err(message))) => *message,
                            _ => "The local check stopped. Try again.",
                        };
                        view.output.append(&label(message, "error"));
                        if preview {
                            view.output.append(&instructions(false));
                        }
                    }
                }
            }
        });
    }

    fn heading(&self, text: &str) {
        let line = row(10);
        let caption = label(text, "heading");
        caption.set_hexpand(true);
        line.append(&caption);
        let dismiss = icon_button("window-close-symbolic", "Dismiss this report");
        let output = self.output.downgrade();
        dismiss.connect_clicked(move |_| {
            if let Some(output) = output.upgrade() {
                output.set_visible(false);
                clear(&output);
            }
        });
        line.append(&dismiss);
        self.output.append(&line);
    }

    fn show(self: &Rc<Self>, ui: &Rc<Ui>, request: Request, report: Report) {
        let output = &self.output;
        match report {
            Report::Status {
                installed, mounts, ..
            } => {
                self.heading(&format!(
                    "Installed  ·  Nautical {}",
                    installed["nautical-identity"]
                ));
                output.append(&versions(&installed, &Packages::new()));
                if mounts.is_empty() {
                    output.append(&label("No usable ISO mount found. Mount a matching Desktop or Complete release read-only as ISO9660, then check again.", "muted"));
                    return;
                }
                output.append(&label(
                    "These mounts are unverified. Choose an ISO to check its signatures and packages.",
                    "muted",
                ));
                for root in mounts {
                    let choose = gtk::Button::new();
                    let line = row(10);
                    line.append(&icon("media-optical-symbolic"));
                    let path = label(&root, "mono");
                    path.set_hexpand(true);
                    line.append(&path);
                    line.append(&label("Preview", "author"));
                    choose.set_child(Some(&line));
                    let weak = Rc::downgrade(self);
                    ui.click(&choose, move |ui| {
                        if let Some(view) = weak.upgrade() {
                            view.start(ui, Request::Preview(root.clone()));
                        }
                    });
                    output.append(&choose);
                }
            }
            Report::Preview {
                installed,
                signer,
                updates,
                refresh,
                stage_bytes,
                plan,
                ..
            } => {
                let status = match updates.len() {
                    0 if refresh => "Cache refresh only".to_owned(),
                    0 => "Packages and cache are current".to_owned(),
                    1 => "1 package update".to_owned(),
                    n => format!("{n} package updates"),
                };
                self.heading(&format!("Verified preview  ·  {status}"));
                if let Request::Preview(root) = request {
                    output.append(&label(
                        &format!(
                            "Installed Nautical {}  ·  {}",
                            installed["nautical-identity"], root
                        ),
                        "muted",
                    ));
                }
                let key = info(&format!("Signer   {signer}"));
                key.add_css_class("mono");
                output.append(&key);
                output.append(&versions(&installed, &updates));
                if refresh || !updates.is_empty() {
                    let cache = if refresh {
                        "Refreshing the offline cache needs space for both copies."
                    } else {
                        "The offline cache already matches."
                    };
                    let mib = stage_bytes as f64 / 1_048_576.;
                    output.append(&label(
                        &format!("Plan {plan}  ·  {mib:.1} MiB to stage. {cache} Arch packages and models stay unchanged."),
                        "muted",
                    ));
                    output.append(&instructions(true));
                } else {
                    output.append(&label(
                        "This matches the selected ISO. No changes needed.",
                        "muted",
                    ));
                }
            }
        }
    }
}

fn versions(installed: &Packages, updates: &Packages) -> gtk::Expander {
    let expander = gtk::Expander::new(Some(if updates.is_empty() {
        "Installed versions"
    } else {
        "Package changes"
    }));
    let listed = if updates.is_empty() {
        installed
    } else {
        updates
    };
    let width = listed.keys().map(String::len).max().unwrap_or_default();
    let lines = installed
        .iter()
        .filter_map(|(name, current)| {
            if updates.is_empty() {
                Some(format!("{name:<width$}   {current}"))
            } else {
                updates
                    .get(name)
                    .map(|target| format!("{name:<width$}   {current} → {target}"))
            }
        })
        .collect::<Vec<_>>();
    let text = info(&lines.join("\n"));
    text.add_css_class("mono");
    text.set_margin_top(8);
    expander.set_child(Some(&text));
    expander.set_expanded(!updates.is_empty() && updates.len() <= 4);
    expander
}

fn instructions(changes: bool) -> gtk::Expander {
    let guide = gtk::Expander::new(Some(if changes {
        "Review in a terminal"
    } else {
        "Terminal preview"
    }));
    guide.add_css_class("media-guide");
    let body = column(9);
    body.set_margin_top(10);
    body.append(&label(
        "Keep the ISO mounted. Replace /mnt/release with its quoted mount path.",
        "muted",
    ));
    let preview = info("nautical-update preview --media /mnt/release");
    preview.add_css_class("mono");
    body.append(&preview);
    if changes {
        body.append(&label("Back up first and close other package managers. If the plan matches, run this in an administrator terminal.", "muted"));
        let command = info("nautical-update apply --media /mnt/release");
        command.add_css_class("mono");
        body.append(&command);
        body.append(&label("After review, type UPDATE, a space and the matching code. Check pacman’s prompt. Package and cache changes happen separately, without automatic rollback.", "muted"));
    }
    guide.set_child(Some(&body));
    guide
}
