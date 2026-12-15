use crate::{
    Ui,
    bridge::{Job, Reply},
    model_status::{Choice, Install, Inventory, Server, Target, field, valid_alias},
    widgets::*,
};
use gtk::{Align, glib, prelude::*};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

#[derive(Clone)]
struct Panel {
    heading: gtk::Label,
    setup: gtk::Label,
    settings: gtk::Button,
    inventory: Rc<RefCell<Inventory>>,
    preferred: Rc<RefCell<Option<String>>>,
    active: Rc<Cell<bool>>,
    refresh: glib::WeakRef<gtk::Button>,
    state: gtk::Label,
    detail: gtk::Label,
    raw: gtk::Label,
    problems: gtk::Label,
    mounted: gtk::DropDown,
    provider: gtk::DropDown,
    selection: gtk::Box,
    stop: gtk::Button,
    start: gtk::Button,
    check: gtk::Button,
    hint: gtk::Label,
}

impl Panel {
    fn refresh(&self) {
        let Some(button) = self.refresh.upgrade() else {
            return;
        };
        if !button.is_sensitive() {
            return;
        }
        button.set_sensitive(false);
        self.state.set_text("Checking…");
        self.stop.set_sensitive(false);
        self.selection.set_sensitive(false);
        let view = self.clone();
        start(Job::model(&["status"]), move |status| {
            if !status.ok {
                let reason = status.message.clone();
                view.apply(status, Reply::error(reason));
                return;
            }
            start(Job::model(&["list"]), move |list| view.apply(status, list));
        });
    }

    fn apply(&self, status: Reply, list: Reply) {
        let Some(refresh) = self.refresh.upgrade() else {
            return;
        };
        refresh.set_sensitive(true);
        let server = if status.ok {
            Server::parse(&status.message)
        } else {
            Server::Unknown
        };
        self.active.set(server.active());
        self.state.set_text(server.title());
        self.detail.set_text(&server.detail(&status.message));
        self.raw
            .set_text(&format!("{}\n\n{}", status.message, list.message));
        self.stop
            .set_sensitive(server.active() || server == Server::Failed);
        self.start.set_label(if server.active() {
            "Start or switch"
        } else {
            "Start model"
        });
        let installed = if list.ok {
            Inventory::parse(&list.message)
        } else {
            Inventory::default()
        };
        let install = Install::system();
        let guide = install.guide(&installed);
        self.heading.set_text(guide.title);
        self.setup.set_text(&guide.detail);
        self.settings.set_visible(guide.show_settings);
        let mut notices = Vec::new();
        if !list.ok {
            notices.push(list.message.trim().to_owned());
        } else if !installed.recognized {
            notices.push(
                "The manager returned an unfamiliar inventory. Review the details below.".into(),
            );
        } else {
            if let Some(name) = install.preferred()
                && !installed.choices.iter().any(|m| m.target.flag() == name)
            {
                notices.push(format!("The selected {name} files are missing or invalid. Check the installation media."));
            }
            if installed.broken {
                notices
                    .push("Some files are missing or invalid. Review the inventory below.".into());
            }
            if installed.choices.is_empty() {
                notices.push(
                    "No usable model yet. Import a local file below or follow the Complete media guide."
                        .into(),
                );
            }
        }
        self.problems.set_visible(!notices.is_empty());
        self.problems.set_text(&notices.join("\n"));
        let explicit = self.preferred.borrow_mut().take();
        let active = field(&status.message, "mode").map(|s| s.trim_start_matches("custom:"));
        let wanted = explicit
            .as_deref()
            .or(if server.active() { active } else { None })
            .or(install.preferred());
        let index = installed.preferred(wanted);
        let names: Vec<_> = installed.choices.iter().map(Choice::label).collect();
        let refs: Vec<_> = names.iter().map(String::as_str).collect();
        self.inventory.replace(installed);
        self.selection.set_visible(!refs.is_empty());
        self.selection.set_sensitive(true);
        self.mounted.set_model(Some(&gtk::StringList::new(&refs)));
        if !refs.is_empty() {
            self.mounted.set_selected(index as u32);
            selection_changed(
                &self.mounted,
                &self.inventory,
                &self.provider,
                &self.hint,
                &self.start,
                &self.check,
            );
        }
    }
}

fn selection_changed(
    drop: &gtk::DropDown,
    inventory: &RefCell<Inventory>,
    provider: &gtk::DropDown,
    hint: &gtk::Label,
    run: &gtk::Button,
    check: &gtk::Button,
) {
    let inv = inventory.borrow();
    let Some(item) = inv.choices.get(drop.selected() as usize) else {
        return;
    };
    let use_cpu = item.gguf && (!item.hf || !inv.vllm);
    provider.set_selected(if use_cpu { 3 } else { 0 });
    provider.set_sensitive(item.hf);
    let supported = (item.gguf && inv.llama) || (item.hf && inv.vllm);
    run.set_sensitive(supported);
    check.set_sensitive(supported);
    hint.set_text(match (use_cpu, supported) {
        (true, true) => "GGUF is set to use the CPU through llama-server.",
        (true, false) => "This GGUF needs llama-server. Install it before starting the model.",
        (false, true) => "The manager checks compatibility and available memory before starting.",
        (false, false) => {
            "Hugging Face models need vLLM. See the Complete media guide for the optional runtime."
        }
    });
}

fn launch_job(
    target: &Target,
    provider: u32,
    length: &str,
    fraction: &str,
    dry_run: bool,
) -> Result<Job, &'static str> {
    let mut args = vec!["start", target.flag()];
    if let Target::Custom(name) = target {
        if !valid_alias(name) {
            return Err("The model name is invalid. Import it with a new name.");
        }
        args.extend(["--name", name.as_str()]);
    }
    match provider {
        0 => {}
        1 => args.extend(["--provider", "vllm-gpu"]),
        2 => args.extend(["--provider", "vllm-cpu", "--cpu"]),
        3 => args.extend(["--provider", "llama-server", "--cpu"]),
        _ => return Err("Choose an inference provider."),
    }
    if !length.is_empty() {
        if !length
            .parse::<u32>()
            .is_ok_and(|n| (256..=131072).contains(&n))
        {
            return Err("Use a context length from 256 to 131072 tokens.");
        }
        args.extend(["--context", length]);
    }
    if !fraction.is_empty() && provider < 2 {
        if !fraction
            .parse::<f32>()
            .is_ok_and(|v| (0.10..=0.98).contains(&v))
        {
            return Err("Set the GPU memory fraction between 0.10 and 0.98.");
        }
        args.extend(["--gpu-memory", fraction]);
    }
    if dry_run {
        args.push("--dry-run");
    }
    Ok(Job::model(&args))
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page(
        "Local models",
        "Start a model only when you need it. Diagnostics and manuals always work offline.",
    );
    let install = Install::system();
    let service = card();
    let heading = row(10);
    let title_text = label(install.title(), "heading");
    title_text.set_hexpand(true);
    let state = label("Checking…", "pill");
    let refresh = icon_button(
        "view-refresh-symbolic",
        "Refresh status and available models",
    );
    heading.append(&title_text);
    heading.append(&state);
    heading.append(&refresh);
    service.append(&heading);
    let setup = label(install.setup(), "muted");
    service.append(&setup);
    service.append(&super::media::guide());
    let settings = button("Open assistant settings", "");
    settings.set_halign(Align::Start);
    settings.set_visible(false);
    ui.click(&settings, super::check::review_chat);
    service.append(&settings);
    let server = row(8);
    let detail = label("Checking the local server…", "");
    detail.set_hexpand(true);
    let stop = action("media-playback-stop-symbolic", "Stop", "");
    stop.set_sensitive(false);
    server.append(&detail);
    server.append(&stop);
    service.append(&server);
    let problems = info("");
    service.append(&problems);
    let selection = column(9);
    selection.set_visible(false);
    let targets = row(8);
    let mounted = gtk::DropDown::from_strings(&[]);
    mounted.set_hexpand(true);
    let run = button("Start model", "primary");
    let check = button("Check launch", "");
    targets.append(&mounted);
    targets.append(&check);
    targets.append(&run);
    selection.append(&targets);
    let hint = label("", "muted");
    selection.append(&hint);
    let advanced = gtk::Expander::new(Some("Launch options"));
    let form = column(7);
    form.set_margin_top(9);
    let provider = gtk::DropDown::from_strings(&[
        "Configured provider",
        "vLLM · GPU",
        "vLLM · CPU",
        "GGUF · CPU",
    ]);
    let resources = row(8);
    let context = entry("Context length");
    context.set_input_purpose(gtk::InputPurpose::Digits);
    let budget = entry("GPU memory fraction");
    budget.set_input_purpose(gtk::InputPurpose::Number);
    resources.append(&provider);
    resources.append(&context);
    resources.append(&budget);
    form.append(&resources);
    let fraction = budget.clone();
    provider.connect_selected_notify(move |p| fraction.set_sensitive(p.selected() < 2));
    form.append(&label(
        "Leave values blank for defaults. A GPU fraction of 0.75 requests 75% of video memory.",
        "muted",
    ));
    advanced.set_child(Some(&form));
    selection.append(&advanced);
    service.append(&selection);
    let status = info("");
    service.append(&status);
    let plan = gtk::Expander::new(Some("Launch check details"));
    let plan_text = info("");
    plan_text.add_css_class("mono");
    plan_text.set_margin_top(7);
    plan.set_child(Some(&plan_text));
    plan.set_visible(false);
    service.append(&plan);
    let technical = gtk::Expander::new(Some("Server details and model inventory"));
    let raw = info("Loading details…");
    raw.add_css_class("mono");
    raw.set_margin_top(7);
    technical.set_child(Some(&raw));
    service.append(&technical);
    let inventory = Rc::new(RefCell::new(Inventory::default()));
    let preferred = Rc::new(RefCell::new(None));
    let active = Rc::new(Cell::new(false));
    let panel = Panel {
        heading: title_text,
        setup,
        settings,
        inventory: inventory.clone(),
        preferred: preferred.clone(),
        active: active.clone(),
        refresh: refresh.downgrade(),
        state,
        detail,
        raw,
        problems,
        mounted: mounted.clone(),
        provider: provider.clone(),
        selection,
        stop: stop.clone(),
        start: run.clone(),
        check: check.clone(),
        hint: hint.clone(),
    };
    let inv = inventory.clone();
    let prov = provider.clone();
    let start_button = run.clone();
    let validate = check.clone();
    mounted.connect_selected_notify(move |dd| {
        selection_changed(dd, &inv, &prov, &hint, &start_button, &validate)
    });
    refresh.connect_clicked(move |_| panel.refresh());
    for (control, dry_run) in [(&run, false), (&check, true)] {
        let outer = service.downgrade();
        let output = status.clone();
        let pick = mounted.downgrade();
        let provider = provider.clone();
        let context = context.clone();
        let budget = budget.clone();
        let inventory = inventory.clone();
        let refresh = refresh.downgrade();
        let active = active.clone();
        let plan = plan.clone();
        let plan_text = plan_text.clone();
        ui.click(control, move |u| {
            let (Some(c), Some(dd)) = (outer.upgrade(), pick.upgrade()) else {
                return;
            };
            let Some(choice) = inventory.borrow().choices.get(dd.selected() as usize).cloned() else {
                return;
            };
            if provider.selected() == 3 && !choice.gguf {
                u.toast("Choose a vLLM provider for a Hugging Face model.");
                return;
            }
            let job = match launch_job(&choice.target, provider.selected(), context.text().trim(), budget.text().trim(), dry_run) {
                Ok(job) => job,
                Err(msg) => {
                    u.toast(msg);
                    return;
                }
            };
            let output = output.clone();
            let reload = refresh.clone();
            let plan = plan.clone();
            let plan_text = plan_text.clone();
            let start = move || {
                plan.set_visible(false);
                let message = if dry_run {
                    "Checking files and launch options…"
                } else {
                    "Starting the model. The first launch can take several minutes…"
                };
                let report = output.clone();
                wait(&c, &output, message, job, move |r| {
                    if dry_run && r.ok {
                        let runtime = field(&r.message, "provider").unwrap_or("the selected provider");
                        report.set_text(&format!("Launch check passed for {} using {runtime}. No model was started.", choice.target.name()));
                        plan_text.set_text(&r.message);
                        plan.set_expanded(false);
                        plan.set_visible(true);
                    } else if !dry_run {
                        if r.ok {
                            report.set_text("Launch requested. Use Refresh to check readiness.");
                        }
                        if let Some(b) = reload.upgrade() {
                            b.emit_clicked();
                        }
                    }
                });
            };
            if active.get() && !dry_run {
                confirm(
                    &u.window,
                    "Switch the active model?",
                    "The current model service will restart. Unfinished answers may be interrupted.",
                    "Switch model",
                    start,
                );
            } else {
                start();
            }
        });
    }
    let outer = service.downgrade();
    let refresh_on_stop = refresh.downgrade();
    ui.click(&stop, move |_| {
        plan.set_visible(false);
        if let Some(c) = outer.upgrade() {
            let refresh = refresh_on_stop.clone();
            wait(
                &c,
                &status,
                "Stopping the local model…",
                Job::model(&["stop"]),
                move |_| {
                    if let Some(b) = refresh.upgrade() {
                        b.emit_clicked();
                    }
                },
            );
        }
    });
    body.append(&service);
    let (samples, test) = super::check::build(ui, crate::checks::Kind::Model);
    let reset = test.clone();
    refresh.connect_clicked(move |_| reset.clear());
    service.connect_sensitive_notify(move |controls| {
        if !controls.is_sensitive() {
            test.clear();
        }
    });
    service
        .bind_property("sensitive", &samples, "sensitive")
        .sync_create()
        .build();
    body.append(&samples);
    body.append(&import_panel(ui, &refresh, preferred));
    let on_map = refresh.downgrade();
    scroll.connect_map(move |_| {
        if let Some(b) = on_map.upgrade() {
            b.emit_clicked();
        }
    });
    scroll
}

fn import_panel(
    ui: &Rc<Ui>,
    refresh: &gtk::Button,
    preferred: Rc<RefCell<Option<String>>>,
) -> gtk::Box {
    let custom = card();
    custom.append(&title(
        "Import an existing model",
        "Choose a trusted GGUF file for CPU use. Hugging Face folders need the optional vLLM runtime.",
    ));
    let fields = column(8);
    let location = row(8);
    let path = entry("Local path");
    let browse = button("HF folder", "");
    let file = button("GGUF file", "");
    let import = button("Import", "primary");
    location.append(&path);
    location.append(&file);
    location.append(&browse);
    let options = row(8);
    let name = entry("Model name  ·  Optional");
    name.set_max_length(64);
    let default = gtk::CheckButton::with_label("Default custom model");
    options.append(&name);
    options.append(&default);
    options.append(&import);
    fields.append(&location);
    fields.append(&options);
    custom.append(&fields);
    custom.append(&label(
        "Import verifies files in place. Keep them available. Nothing starts automatically.",
        "footnote",
    ));
    let output = info("");
    custom.append(&output);
    let entry = path.clone();
    ui.click(&browse, move |u| chooser(&u.window, &entry, true));
    let entry = path.clone();
    ui.click(&file, move |u| chooser(&u.window, &entry, false));
    let controls = fields.downgrade();
    let refresh = refresh.downgrade();
    ui.click(&import, move |u| {
        let full = path.text().trim().to_owned();
        if !std::path::Path::new(&full).is_absolute() {
            u.toast("Choose an absolute path to the model.");
            return;
        }
        let controls = controls.clone();
        let output = output.clone();
        let mut args = vec!["import", &full];
        let name = name.text();
        let name = name.trim();
        if !name.is_empty() {
            if !valid_alias(name) {
                u.toast("Use letters, digits, dots, underscores or dashes. Start with a letter, digit or underscore.");
                return;
            }
            args.extend(["--name", name]);
        }
        if default.is_active() {
            args.push("--set-default");
        }
        let job = Job::model(&args);
        let reload = refresh.clone();
        let preferred = preferred.clone();
        let prompt = "This registers a model in place and can replace an existing entry with the same name. File verification can take several minutes.";
        confirm(&u.window, "Register this local model?", prompt, "Import", move || {
            if let Some(c) = controls.upgrade() {
                let result = output.clone();
                wait(&c, &output, "Verifying the model…", job, move |r| {
                    if r.ok {
                        let name = field(&r.message, "name").filter(|s| valid_alias(s)).map(str::to_owned);
                        preferred.replace(name);
                        result.set_text("Imported. Review the selected model above and choose Start model when ready.");
                        if let Some(b) = reload.upgrade() {
                            b.emit_clicked();
                        }
                    }
                });
            }
        });
    });
    custom
}

#[cfg(test)]
mod tests {
    use super::{Target, launch_job, valid_alias};
    #[test]
    fn valid_profile_name() {
        assert!(valid_alias("workshop-1.1"));
        for bad in [
            "--no-verify",
            ".hidden",
            "../test",
            "full",
            "name with spaces",
            "",
        ] {
            assert!(!valid_alias(bad));
        }
    }
    #[test]
    fn bounds_match_runtime() {
        assert!(launch_job(&Target::Full, 1, "4096", "0.80", true).is_ok());
        assert!(launch_job(&Target::Light, 1, "255", "", true).is_err());
        assert!(launch_job(&Target::Light, 1, "", "NaN", true).is_err());
        assert!(launch_job(&Target::Custom("demo".into()), 3, "", "", true).is_ok());
    }
}
