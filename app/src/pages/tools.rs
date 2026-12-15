//! The launch targets are fixed at build time. Workbench examples are display
//! text only and have no route to the process launcher.
use crate::{Ui, widgets::*};
use gtk::{Align, gio, glib, prelude::*};
use std::{ffi::OsStr, fs, os::unix::fs::PermissionsExt, rc::Rc};

#[derive(Clone, Copy)]
struct DesktopApp {
    title: &'static str,
    detail: &'static str,
    icon: &'static str,
    argv: &'static [&'static str],
}

const APPS: [DesktopApp; 4] = [
    DesktopApp {
        title: "Host overview",
        detail: "Check resources, services, containers and developer tools.",
        icon: "computer-symbolic",
        argv: &["/usr/bin/nautical-host"],
    },
    DesktopApp {
        title: "Desktop settings",
        detail: "Adjust the desktop theme, motion, devices and shortcuts.",
        icon: "preferences-system-symbolic",
        argv: &["/usr/bin/nautical-settings"],
    },
    DesktopApp {
        title: "Nautical handbook",
        detail: "Read offline guides for the desktop, development and hosting.",
        icon: "help-browser-symbolic",
        argv: &["/usr/bin/nautical-handbook"],
    },
    DesktopApp {
        title: "Recovery",
        detail: "Review snapshots, file backups and restore options.",
        icon: "document-revert-symbolic",
        argv: &["/usr/bin/nautical-recovery", "--gui"],
    },
];

pub(super) fn installed(path: &'static str) -> bool {
    fs::metadata(path).is_ok_and(|metadata| {
        let mode = metadata.permissions().mode();
        metadata.is_file() && mode & 0o111 != 0 && mode & 0o6000 == 0
    })
}

pub(super) fn desktop_session() -> bool {
    // SAFETY: both calls take no arguments and return the current process IDs.
    unsafe { libc::getuid() != 0 && libc::geteuid() != 0 }
}

impl DesktopApp {
    fn ready(self) -> bool {
        desktop_session() && installed(self.argv[0])
    }

    fn open(self, ui: &Rc<Ui>) {
        if !self.ready() {
            ui.toast("This launcher is unavailable. Use the regular desktop session and check its package.");
            return;
        }
        let launcher = gio::SubprocessLauncher::new(
            gio::SubprocessFlags::STDOUT_SILENCE | gio::SubprocessFlags::STDERR_SILENCE,
        );
        launcher.set_cwd("/");
        launcher.setenv("PATH", "/usr/bin", true);
        launcher.setenv("PYTHONNOUSERSITE", "1", true);
        for key in ["PYTHONPATH", "PYTHONHOME", "NAUTICAL_HANDBOOK_DIR"] {
            launcher.unsetenv(key);
        }
        let argv: Vec<_> = self.argv.iter().map(OsStr::new).collect();
        let Ok(child) = launcher.spawn(&argv) else {
            ui.toast(&format!(
                "Could not open {}. Check its package.",
                self.title
            ));
            return;
        };
        let weak = Rc::downgrade(ui);
        glib::spawn_future_local(async move {
            if child.wait_check_future().await.is_err()
                && let Some(ui) = weak.upgrade()
            {
                ui.toast(&format!(
                    "{} closed with an error. Check its desktop dependencies.",
                    self.title
                ));
            }
        });
    }

    fn button(self, ui: &Rc<Ui>) -> gtk::Button {
        let button = gtk::Button::new();
        button.add_css_class("flat");
        let item = row(14);
        let image = icon(self.icon);
        image.add_css_class("badge");
        image.set_valign(Align::Center);
        item.append(&image);
        item.append(&title(self.title, self.detail));
        let inactive = label(
            if desktop_session() {
                "Unavailable"
            } else {
                "User session required"
            },
            "pill",
        );
        inactive.set_wrap(false);
        inactive.set_valign(Align::Center);
        item.append(&inactive);
        let arrow = icon("window-new-symbolic");
        item.append(&arrow);
        button.set_child(Some(&item));
        button.connect_map(move |b| {
            let ready = self.ready();
            b.set_sensitive(ready);
            arrow.set_visible(ready);
            inactive.set_visible(!ready);
            b.set_tooltip_text(Some(if ready { self.title } else { self.argv[0] }));
        });
        ui.click(&button, move |u| self.open(u));
        button
    }
}

const EXAMPLES: [(&str, &str); 3] = [
    ("Installed tools", "nautical-workbench status"),
    (
        "Development catalog",
        "nautical-workbench catalog --profile development",
    ),
    (
        "Hosting catalog",
        "nautical-workbench catalog --profile hosting",
    ),
];

fn workbench(ui: &Rc<Ui>) -> gtk::Box {
    let card = card();
    let head = row(10);
    head.append(&title(
        "Developer Workbench",
        "Choose a read-only command to copy into a terminal. Nothing runs here.",
    ));
    let unavailable = label("Not installed", "pill");
    unavailable.set_wrap(false);
    unavailable.set_valign(Align::Center);
    head.append(&unavailable);
    card.append(&head);
    let fields = row(10);
    let options = gtk::DropDown::from_strings(&EXAMPLES.map(|(title, _)| title));
    options.set_valign(Align::Center);
    fields.append(&options);
    let command = info(EXAMPLES[0].1);
    command.set_hexpand(true);
    command.add_css_class("mono");
    fields.append(&command);
    let copy = icon_button("edit-copy-symbolic", "Copy the selected Workbench command");
    fields.append(&copy);
    card.append(&fields);
    options.connect_selected_notify(move |pick| {
        if let Some((_, text)) = EXAMPLES.get(pick.selected() as usize) {
            command.set_text(text);
        }
    });
    ui.click(&copy, move |u| {
        if let Some((_, text)) = EXAMPLES.get(options.selected() as usize) {
            u.window.clipboard().set_text(text);
            u.toast("Command copied. Run it in a terminal when ready.");
        }
    });
    card.connect_map(move |_| {
        let present = installed("/usr/bin/nautical-workbench");
        unavailable.set_visible(!present);
        copy.set_sensitive(present);
        if !present {
            copy.set_tooltip_text(Some(
                "The optional nautical-workbench package is unavailable.",
            ));
        } else {
            copy.set_tooltip_text(Some("Copy the selected Workbench command"));
        }
    });
    card
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (check, updates) = super::updates::build(ui);
    let (scroll, body) = page_with_action(
        "System tools",
        "Local checks and companion apps. No model required.",
        Some(&check),
    );
    body.append(&updates);
    let apps = card();
    apps.add_css_class("compact-card");
    apps.add_css_class("tool-links");
    apps.set_spacing(5);
    for app in APPS {
        apps.append(&app.button(ui));
    }
    body.append(&apps);
    let (hardware, _) = super::check::build(ui, crate::checks::Kind::Hardware);
    body.append(&hardware);
    body.append(&workbench(ui));
    scroll
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fixed_desktop_launchers_only() {
        let targets: Vec<_> = APPS.iter().map(|app| app.argv).collect();
        assert_eq!(
            targets,
            [
                &["/usr/bin/nautical-host"][..],
                &["/usr/bin/nautical-settings"][..],
                &["/usr/bin/nautical-handbook"][..],
                &["/usr/bin/nautical-recovery", "--gui"][..],
            ]
        );
    }

    #[test]
    fn only_local_read_only_workbench_examples() {
        for (_, command) in EXAMPLES {
            assert!(matches!(
                command,
                "nautical-workbench status"
                    | "nautical-workbench catalog --profile development"
                    | "nautical-workbench catalog --profile hosting"
            ));
        }
    }
}
