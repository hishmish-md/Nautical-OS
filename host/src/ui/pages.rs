use super::{Host, Pane, common::*};
use crate::{
    Overview, art,
    commands::{Check, Link, Missing, Scope},
    inventory::{self, Activity, Containers, Specs, UnitSet},
    resources::{Snapshots, gib},
};
use gtk::{Align, gio, glib, prelude::*};
use std::rc::Rc;

pub(super) fn render(host: &Rc<Host>, data: &Overview, selected: Pane) {
    match selected {
        Pane::Overview => overview(host, data),
        Pane::Graphics => super::graphics::render(host),
        Pane::Services => services(host, data),
        Pane::Containers => containers(host, data),
        Pane::Development => tools(host, data),
        Pane::Recovery => recovery(host, data),
    }
}

fn metric(glyph: &str, title: &str, percent: Option<f64>, detail: &str) -> gtk::Box {
    let panel = tile();
    let top = row(8);
    top.append(&icon(glyph, "glyph"));
    top.append(&label(title, "strong"));
    panel.append(&top);
    if let Some(percent) = percent {
        panel.append(&label(&format!("{percent:.1}%"), "metric"));
        let bar = gtk::ProgressBar::new();
        bar.set_fraction((percent / 100.).clamp(0., 1.));
        if percent >= 90. {
            bar.add_css_class("high");
        }
        bar.set_tooltip_text(Some(&format!("{percent:.1}% in use")));
        panel.append(&bar);
    } else {
        panel.append(&label("Unavailable", "metric-unavailable"));
    }
    panel.append(&label(detail, "muted"));
    panel
}

fn shortcut(host: &Rc<Host>, pane: Pane, glyph: &str, name: &str, detail: &str) -> gtk::Button {
    let b = gtk::Button::new();
    b.add_css_class("shortcut");
    let inner = row(13);
    inner.append(&icon(glyph, "mark"));
    let text = heading(name, detail);
    inner.append(&text);
    inner.append(&icon("go-next-symbolic", "link-arrow"));
    b.set_child(Some(&inner));
    host.connect(&b, move |h| h.show(pane));
    b
}

fn overview(host: &Rc<Host>, data: &Overview) {
    let v = &host.content;
    let r = &data.resources;
    let cpus = r
        .logical
        .map(|v| format!(" · {v} logical CPUs"))
        .unwrap_or_default();
    v.append(&art::banner(
        &format!("Uptime {}{cpus}", r.uptime_label()),
        host.dark.get(),
    ));
    let tiles = row(12);
    tiles.set_homogeneous(true);
    tiles.append(&metric(
        "power-profile-performance-symbolic",
        "CPU use",
        r.cpu,
        if r.cpu.is_some() {
            "Sampled at refresh"
        } else {
            "No CPU reading"
        },
    ));
    for (glyph, title, usage) in [
        ("computer-symbolic", "Memory", r.memory),
        ("drive-harddisk-symbolic", "Storage (/)", r.storage),
    ] {
        let detail = usage
            .map(|v| format!("{} available", gib(v.available)))
            .unwrap_or_else(|| "No capacity reading".into());
        tiles.append(&metric(
            glyph,
            title,
            usage.and_then(|u| u.percent()),
            &detail,
        ));
    }
    v.append(&tiles);
    let service = shortcut(
        host,
        Pane::Services,
        "preferences-system-symbolic",
        "Service health",
        &inventory::health_summary(data.system.failed, data.user.failed),
    );
    let firewall = shortcut(
        host,
        Pane::Services,
        "security-high-symbolic",
        "Firewall services",
        &data.system.firewall_summary(),
    );
    let developer = shortcut(
        host,
        Pane::Development,
        "applications-utilities-symbolic",
        "Developer tools",
        &data.tool_summary(),
    );
    let backup = shortcut(
        host,
        Pane::Recovery,
        "document-revert-symbolic",
        "Recovery",
        &data.recovery.summary(),
    );
    v.append(&pair(&service, &firewall));
    v.append(&pair(&developer, &backup));
    let bottom = row(12);
    let info = label(
        if data.docker_cli {
            "Open Containers to check access to local Docker services."
        } else {
            "Read-only snapshot. Select Refresh for a new sample."
        },
        "muted",
    );
    info.set_hexpand(true);
    bottom.append(&info);
    bottom.append(&launch(host, Link::Diagnostics, "Open diagnostics", ""));
    v.append(&bottom);
}

fn unit_table(title: &str, set: &UnitSet, entries: Specs) -> gtk::Box {
    let panel = tile();
    let head = row(8);
    let name = label(title, "heading");
    name.set_hexpand(true);
    head.append(&name);
    let startup = label("Startup", "muted");
    startup.set_width_request(88);
    head.append(&startup);
    let current = label("Current", "muted");
    current.set_width_request(98);
    head.append(&current);
    panel.append(&head);
    let list = column(0);
    let mut absent = Vec::new();
    let mut unknown = Vec::new();
    for &(id, title) in entries {
        let service = set.get(id);
        let style = match service.activity {
            Activity::Missing => {
                absent.push(title);
                continue;
            }
            Activity::Unknown => {
                unknown.push(title);
                continue;
            }
            Activity::Failed => "alert",
            Activity::Active => "ok",
            Activity::Changing => "note",
            Activity::Inactive => "",
        };
        let line = row(8);
        line.add_css_class("row");
        let text = column(3);
        text.set_hexpand(true);
        text.append(&label(title, "strong"));
        text.append(&label(id, "mono"));
        line.append(&text);
        let boot = label(service.boot(), "muted");
        boot.set_width_request(88);
        line.append(&boot);
        let badge = pill(service.activity.text(), style);
        badge.set_width_request(98);
        line.append(&badge);
        list.append(&line);
    }
    if list.first_child().is_some() {
        panel.append(&list);
    } else {
        startup.set_visible(false);
        current.set_visible(false);
    }
    if !unknown.is_empty() {
        panel.append(&label(
            &format!("Status unavailable for {}.", unknown.join(", ")),
            "muted",
        ));
    }
    if !absent.is_empty() {
        let text = column(4);
        text.append(&label(&absent.join(", "), "muted"));
        panel.append(&expandable(
            &format!("{} not installed", absent.len()),
            &text,
        ));
    }
    panel
}

fn services(host: &Rc<Host>, data: &Overview) {
    let v = &host.content;
    let action = launch(host, Link::Diagnostics, "Open diagnostics", "");
    v.append(&page_title(
        "Services",
        "Compare startup policy with current state. A dash means no direct startup setting was reported.",
        Some(&action),
    ));
    let health = |scope: Scope| {
        let tile = tile();
        let top = row(8);
        let caption = label(scope.title(), "strong");
        caption.set_hexpand(true);
        let set = data.units(scope);
        let state = match set.failed {
            Ok(0) => "ok",
            Ok(_) => "alert",
            Err(_) => "",
        };
        top.append(&caption);
        top.append(&pill(&set.failures(), state));
        tile.append(&top);
        tile
    };
    v.append(&pair(&health(Scope::System), &health(Scope::User)));
    v.append(&label("Counts cover all failed units. Only selected hosting and desktop services are listed below.", "muted"));
    if [data.system.failed, data.user.failed]
        .iter()
        .any(|c| matches!(c, Ok(n) if *n > 0))
    {
        v.append(&stripe("Check the affected scope in Diagnostics. Confirm the service is needed before changing its startup policy."));
    }
    let firewall = unit_table("Firewall managers", &data.system, inventory::FIREWALL);
    firewall.append(&stripe(&format!(
        "{}. This describes service state only. Firewall rules are not inspected.",
        data.system.firewall_summary()
    )));
    v.append(&firewall);
    v.append(&unit_table(
        "Hosting and network services",
        &data.system,
        inventory::HOSTING,
    ));
    v.append(&unit_table("Your session", &data.user, inventory::PERSONAL));
}

fn docker_result(layout: &gtk::Box, result: Check<Containers>) {
    clear(layout);
    match result {
        Ok(c) => {
            let counts = row(10);
            counts.set_homogeneous(true);
            for (value, name) in [
                (c.total, "Total"),
                (c.running, "Running"),
                (c.stopped, "Stopped"),
                (c.unhealthy, "Unhealthy"),
            ] {
                let field = column(4);
                field.add_css_class("stripe");
                field.append(&label(&value.to_string(), "heading"));
                field.append(&label(name, "muted"));
                counts.append(&field);
            }
            layout.append(&counts);
            let unclassified = c.running.saturating_sub(c.healthy + c.unhealthy);
            layout.append(&label(
                &format!(
                    "{} healthy · {unclassified} with no health verdict · {} paused · {} restarting · {} being removed",
                    c.healthy, c.paused, c.restarting, c.other
                ),
                "muted",
            ));
            if c.restarting + c.unhealthy > 0 {
                layout.append(&stripe("Review your application’s health check and restart policy in your local project."));
            }
        }
        Err(e) => layout.append(&label(
            &format!(
                "{}. Refresh to check the service and local permissions again.",
                e.text()
            ),
            "muted",
        )),
    }
}

fn engine(host: &Rc<Host>, data: &Overview, scope: Scope) -> gtk::Box {
    let panel = tile();
    let service = data.units(scope).get("docker.service").activity;
    let availability = Containers::access(scope, service);
    let title = if scope == Scope::User {
        "Rootless Docker"
    } else {
        "System Docker"
    };
    let description = match availability {
        Ok(()) => "Service active. The local socket is accessible to your account.",
        Err(Missing::Absent) => "No Docker client or service detected here. Refresh after setup.",
        Err(Missing::NotRunning) => "Service inactive. Refresh when the service is running.",
        Err(_) => {
            "The service or socket is inaccessible. This check never requests more privileges."
        }
    };
    let line = row(14);
    line.append(&heading(title, description));
    panel.append(&line);
    if availability.is_err() {
        return panel;
    }
    let go = button("Read counts", "");
    line.append(&go);
    let result = column(9);
    result.set_visible(false);
    panel.append(&result);
    let button = go.downgrade();
    host.connect(&go, move |_| {
        let Some(control) = button.upgrade() else {
            return;
        };
        control.set_sensitive(false);
        clear(&result);
        result.set_visible(true);
        result.append(&label(
            "Reading aggregate counts from the local socket…",
            "muted",
        ));
        let result = result.downgrade();
        let control = control.downgrade();
        glib::spawn_future_local(async move {
            let result_data = gio::spawn_blocking(move || Containers::read(scope))
                .await
                .unwrap_or(Err(Missing::Invalid));
            if let (Some(layout), Some(control)) = (result.upgrade(), control.upgrade()) {
                control.set_sensitive(true);
                docker_result(&layout, result_data);
            }
        });
    });
    panel
}
fn containers(host: &Rc<Host>, data: &Overview) {
    let v = &host.content;
    let guide = launch(host, Link::Hosting, "Container guide", "");
    v.append(&page_title(
        "Containers",
        "Request a one-time count from an already running local Docker service.",
        Some(&guide),
    ));
    v.append(&engine(host, data, Scope::User));
    v.append(&engine(host, data, Scope::System));
    v.append(&stripe(concat!(
        "Each request uses a fixed local Unix socket. Remote contexts are ignored. ",
        "Container names, images, commands, logs and environment variables stay hidden. ",
        "Counts disappear when you leave this view or refresh.",
    )));
    v.append(&label("A running container may have no health check. Health counts include explicit results only.", "muted"));
}

fn tools(host: &Rc<Host>, data: &Overview) {
    let v = &host.content;
    let guide = launch(host, Link::Development, "Developer guide", "");
    v.append(&page_title(
        "Developer tools",
        "Workbench checks system tools offline. Personal aliases and custom paths are excluded.",
        Some(&guide),
    ));
    let tile = tile();
    tile.add_css_class("tools");
    tile.append(&label(&data.tool_summary(), "heading"));
    match &data.tools {
        Ok(tools) => {
            let list = column(0);
            for tool in &tools.tools {
                let fields = row(15);
                fields.add_css_class("row");
                let name = label(tool.title, "strong");
                name.set_hexpand(true);
                fields.append(&name);
                if let Some(version) = &tool.version {
                    fields.append(&label(version, "mono"));
                }
                let badge = match tool.installed {
                    Some(true) => pill("Installed", "ok"),
                    Some(false) => pill("Missing", ""),
                    None => pill("Unknown", ""),
                };
                badge.set_width_request(82);
                fields.append(&badge);
                list.append(&fields);
            }
            tile.append(&list);
            tile.append(&label("Versions appear when a tool reports a number. Check Services for running daemons.", "muted"));
        }
        Err(Missing::Absent) => tile.append(&stripe("Install the optional nautical-workbench package with your package manager, then refresh.")),
        Err(_) => tile.append(&stripe("No usable offline Workbench report. Refresh to retry or open the developer guide.")),
    }
    v.append(&tile);
}

fn recovery(host: &Rc<Host>, data: &Overview) {
    let v = &host.content;
    let guide = launch(host, Link::RecoveryGuide, "Recovery guide", "");
    v.append(&page_title(
        "Recovery",
        "Verify what is available before planning a change.",
        Some(&guide),
    ));
    let snapshots = tile();
    let top = row(8);
    top.append(&heading("Root snapshots", &data.recovery.summary()));
    top.append(&pill(
        if data.recovery.snapper {
            "Snapper installed"
        } else {
            "Snapper unavailable"
        },
        if data.recovery.snapper { "ok" } else { "" },
    ));
    snapshots.append(&top);
    let detail = match data.recovery.snapshots {
        Snapshots::Count(_) => {
            "Only numbered root snapshot folders are counted. Recovery can help you inspect available snapshots."
        }
        Snapshots::OtherFilesystem => {
            "Nautical’s Btrfs snapshot workflow is unavailable for this root filesystem. File backups can still be used."
        }
        Snapshots::NotConfigured => {
            "The default root snapshot directory is absent. Check the recovery guide for supported layouts."
        }
        Snapshots::Unknown => {
            "Snapshot information is unavailable to this account. No permission changes were attempted."
        }
    };
    snapshots.append(&label(detail, "muted"));
    v.append(&snapshots);
    let backups = tile();
    let top = row(8);
    top.append(&heading(
        "File backup",
        "A snapshot on the same disk cannot replace an independent backup.",
    ));
    top.append(&pill(
        if data.recovery.rsync {
            "rsync installed"
        } else {
            "rsync unavailable"
        },
        if data.recovery.rsync { "ok" } else { "" },
    ));
    backups.append(&top);
    backups.append(&stripe("No backup location was searched. Verify that an independent copy exists and can be restored."));
    let action = launch(host, Link::Recovery, "Open Nautical Recovery", "primary");
    action.set_halign(Align::Start);
    backups.append(&action);
    if !Link::Recovery.available() {
        backups.append(&label("Nautical Recovery is not installed.", "muted"));
    }
    v.append(&backups);
    v.append(&unit_table(
        "Snapshot timers",
        &data.system,
        inventory::RECOVERY,
    ));
}
