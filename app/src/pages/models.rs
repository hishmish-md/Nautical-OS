use crate::{
    Ui,
    bridge::{Job, Reply, Stop},
    model_status::{
        CatalogAction, CatalogEntry, Choice, Install, Inventory, Launch, Outcome, Progress, Server,
        Target, field, valid_alias, valid_hf_repo,
    },
    state::{
        DEFAULT_ENDPOINT, DEFAULT_MODEL_ALIAS, validate_loopback_endpoint, validate_model_alias,
    },
    widgets::*,
};
use gtk::{Align, glib, prelude::*};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
    time::Duration,
};

struct Panel {
    visible: Cell<bool>,
    can_stop: Cell<bool>,
    reload: Cell<bool>,
    reader: RefCell<Option<Stop>>,
    launch: RefCell<Option<Launch>>,
    clock: RefCell<Option<glib::SourceId>>,
    inventory_text: gtk::Label,
    report: gtk::Label,
    extras: gtk::Box,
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
    update_model: gtk::Button,
    remove_model: gtk::Button,
    hint: gtk::Label,
}

impl Panel {
    // A single reader serializes status and optional inventory work. A cancelled
    // child must finish before a quickly remapped page can start a fresh read.
    fn controls(&self) {
        let busy = self.reader.borrow().is_some();
        let loading = self.launch.borrow().is_some();
        let Some(refresh) = self.refresh.upgrade() else {
            return;
        };
        refresh.set_sensitive(!busy);
        self.stop.set_sensitive(!busy && self.can_stop.get());
        self.selection.set_sensitive(!busy && !loading);
        self.extras
            .set_sensitive(!loading && refresh.is_sensitive());
    }

    fn notice(&self, message: &str, error: bool) {
        self.report.set_text(message);
        self.report.set_visible(true);
        if error {
            self.report.add_css_class("error");
        } else {
            self.report.remove_css_class("error");
        }
    }

    fn end_follow(&self) {
        if let Some(timer) = self.clock.take() {
            timer.remove();
        }
        self.launch.take();
        self.controls();
    }

    fn leave(&self) {
        self.visible.set(false);
        self.reload.set(false);
        if let Some(reader) = self.reader.borrow().as_ref() {
            reader.cancel();
        }
        self.end_follow();
    }

    fn begin(self: &Rc<Self>, target: &Target) {
        self.end_follow();
        self.launch.replace(Some(Launch::new(target)));
        self.state.set_text("Preparing…");
        self.detail
            .set_text("Checking model files and requesting the local service.");
        self.controls();
        let weak = Rc::downgrade(self);
        self.clock.replace(Some(glib::timeout_add_local(
            Duration::from_secs(1),
            move || {
                let Some(view) = weak.upgrade() else {
                    return glib::ControlFlow::Break;
                };
                if view.tick() {
                    glib::ControlFlow::Continue
                } else {
                    // GLib removes this source on Break.
                    view.clock.take();
                    glib::ControlFlow::Break
                }
            },
        )));
    }

    fn tick(self: &Rc<Self>) -> bool {
        let (step, elapsed) = {
            let launch = self.launch.borrow();
            let Some(launch) = launch.as_ref() else {
                return false;
            };
            let seconds = launch.elapsed();
            (launch.progress(seconds), seconds)
        };
        match step {
            Progress::Expired => {
                if let Some(reader) = self.reader.borrow().as_ref() {
                    reader.cancel();
                }
                self.launch.take();
                self.controls();
                self.notice("Automatic checks ended after five minutes. The model may still be loading. Use Refresh to check again.", false);
                return false;
            }
            Progress::Preparing => self.notice(
                &format!("Preparing the local model…  {elapsed} s elapsed. Large files can take several minutes."), false,
            ),
            Progress::Waiting | Progress::Check => {
                self.notice(&format!("Waiting for the local model…  {elapsed} s elapsed. Checking readiness for up to five minutes."), false);
                if step == Progress::Check && self.reader.borrow().is_none() {
                    self.read(false);
                }
            }
        }
        true
    }

    fn submitted(self: &Rc<Self>, reply: Reply) {
        let following = self.launch.borrow().is_some();
        if !reply.ok {
            self.end_follow();
            self.notice(
                &format!(
                    "{}\nReview Launch options and choose Check launch before retrying.",
                    reply.message
                ),
                true,
            );
            if following {
                self.read(false);
            }
            return;
        }
        self.active.set(true);
        self.can_stop.set(true);
        self.state.set_text("Starting");
        self.detail
            .set_text("Waiting for the server to report that it is ready.");
        self.start.set_label("Start or switch");
        if !following {
            // The user left the page or the time limit elapsed during verification.
            self.notice("Launch requested. Use Refresh to check readiness.", false);
            self.controls();
            return;
        }
        if let Some(launch) = self.launch.borrow_mut().as_mut() {
            launch.submitted();
        }
        if !self.tick() {
            self.end_follow();
        }
    }

    fn refresh(self: &Rc<Self>) {
        let inventory = self.launch.borrow().is_none();
        if inventory {
            self.report.set_visible(false);
        }
        self.read(inventory);
    }

    fn read(self: &Rc<Self>, inventory: bool) {
        if !self.visible.get() {
            return;
        }
        if let Some(reader) = self.reader.borrow().as_ref() {
            if inventory && reader.cancelled() {
                self.reload.set(true);
            }
            return;
        }
        if !self
            .refresh
            .upgrade()
            .is_some_and(|button| button.is_sensitive())
        {
            return;
        }
        if inventory {
            self.state.set_text("Checking…");
        }
        let weak = Rc::downgrade(self);
        self.reader
            .replace(Some(start(Job::model(&["status"]), move |status| {
                let Some(view) = weak.upgrade() else { return };
                if !view.accept_read() {
                    return;
                }
                if !inventory || !status.ok {
                    view.apply(status, None);
                    return;
                }
                let weak = Rc::downgrade(&view);
                view.reader
                    .replace(Some(start(Job::model(&["list"]), move |list| {
                        if let Some(view) = weak.upgrade()
                            && view.accept_read()
                        {
                            view.apply(status, Some(list));
                        }
                    })));
            })));
        self.controls();
    }

    fn accept_read(self: &Rc<Self>) -> bool {
        let cancelled = self.reader.take().is_none_or(|job| job.cancelled());
        if !cancelled && self.visible.get() {
            return true;
        }
        self.controls();
        if self.reload.replace(false) && self.visible.get() {
            self.refresh();
        }
        false
    }

    fn apply(&self, status: Reply, list: Option<Reply>) {
        let server = if status.ok {
            Server::parse(&status.message)
        } else {
            Server::Unknown
        };
        if server != Server::Unknown {
            self.active.set(server.active());
            self.can_stop
                .set(server.active() || server == Server::Failed);
        }
        self.state.set_text(server.title());
        self.detail.set_text(&server.detail(&status.message));
        self.start.set_label(if self.active.get() {
            "Start or switch"
        } else {
            "Start model"
        });
        if let Some(list) = list {
            self.inventory_text
                .set_text(&format!("Last inventory scan\n{}", list.message));
            self.inventory_text.set_visible(true);
            self.apply_inventory(&server, &status.message, list);
        } else if !status.ok && self.inventory.borrow().choices.is_empty() {
            self.problems.set_text(&status.message);
            self.problems.set_visible(true);
        }
        self.raw.set_text(&status.message);
        let outcome = self
            .launch
            .borrow_mut()
            .as_mut()
            .and_then(|launch| launch.observe(&server, &status.message, launch.elapsed()));
        if let Some(outcome) = outcome {
            self.end_follow();
            match outcome {
                Outcome::Ready => self.notice("Model ready. Open Assistant to ask a question.", false),
                Outcome::DifferentModel => self.notice("The server reports a different model. Review its name above before using Assistant.", false),
                Outcome::Failed => self.notice("The model service failed. Check the diagnostic under Server details. For memory errors, try a shorter context in Launch options.", true),
                Outcome::Stopped => self.notice("The model stopped before becoming ready. Review Server details and choose Check launch before retrying.", true),
                Outcome::Unknown => self.notice("Could not confirm readiness. Check Server details and use Refresh to try again.", true),
            }
        }
        self.controls();
    }

    fn apply_inventory(&self, server: &Server, status: &str, list: Reply) {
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
                    "No usable model yet. Download a model from the catalog or import a local GGUF file."
                        .into(),
                );
            }
        }
        self.problems.set_visible(!notices.is_empty());
        self.problems.set_text(&notices.join("\n"));
        let explicit = self.preferred.borrow_mut().take();
        let previous = self
            .inventory
            .borrow()
            .choices
            .get(self.mounted.selected() as usize)
            .cloned();
        let previous_provider = self.provider.selected();
        let active = field(status, "mode").map(|s| s.trim_start_matches("custom:"));
        let wanted = explicit
            .as_deref()
            .or_else(|| previous.as_ref().map(|choice| choice.target.name()))
            .or(if server.active() { active } else { None })
            .or(install.preferred());
        let index = installed.preferred(wanted);
        let keep_provider = previous.as_ref().is_some_and(|old| {
            installed.choices.get(index).is_some_and(|item| {
                item.target == old.target && item.hf == old.hf && item.gguf == old.gguf
            })
        });
        let changed = self.inventory.borrow().choices != installed.choices;
        self.selection.set_visible(!installed.choices.is_empty());
        self.inventory.replace(installed);
        if changed {
            let names: Vec<_> = self
                .inventory
                .borrow()
                .choices
                .iter()
                .map(Choice::label)
                .collect();
            let refs: Vec<_> = names.iter().map(String::as_str).collect();
            self.mounted.set_model(Some(&gtk::StringList::new(&refs)));
        }
        if !self.inventory.borrow().choices.is_empty() {
            self.mounted.set_selected(index as u32);
            if keep_provider {
                self.provider.set_selected(previous_provider);
            }
            self.selection_changed(!keep_provider);
        }
    }

    fn selection_changed(&self, choose_default: bool) {
        let inv = self.inventory.borrow();
        let Some(item) = inv.choices.get(self.mounted.selected() as usize) else {
            self.update_model.set_visible(false);
            self.remove_model.set_visible(false);
            return;
        };
        if choose_default {
            // GGUF-only entries still need the selector to switch between
            // automatic offload and CPU-only. launch_hint gates unsupported starts.
            self.provider
                .set_selected(if inv.prefer_gguf(item) { 3 } else { 0 });
        }
        let is_custom = matches!(item.target, Target::Custom(_));
        self.remove_model.set_visible(is_custom);
        self.update_model
            .set_visible(is_custom && item.hf_source.is_some());
        let hint = inv.launch_hint(item, self.provider.selected());
        self.start.set_sensitive(hint.is_ok());
        self.check.set_sensitive(hint.is_ok());
        self.hint.set_text(match hint {
            Ok(note) | Err(note) => note,
        });
    }
}

fn parse_hf_source(raw: &str) -> Option<(&str, &str, &str)> {
    let rest = raw.strip_prefix("hf:")?;
    let (repo_and_file, rev) = rest.rsplit_once('@')?;
    let mut slash = repo_and_file.splitn(3, '/');
    let owner = slash.next()?;
    let repo_name = slash.next()?;
    let file = slash.next()?;
    let repo_len = owner.len() + 1 + repo_name.len();
    let repo = &repo_and_file[..repo_len];
    if repo.is_empty() || file.is_empty() || rev.is_empty() {
        None
    } else {
        Some((repo, file, rev))
    }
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
        3 => args.extend(["--provider", "llama-server"]),
        4 => args.extend(["--provider", "llama-server", "--cpu"]),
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
        "Start a model when you need it. Diagnostics and installed manuals work without one.",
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
    let update_model = button("Update", "");
    update_model.set_visible(false);
    let remove_model = button("Remove", "danger");
    remove_model.set_visible(false);
    selection.append(&mounted);
    targets.append(&check);
    targets.append(&run);
    targets.append(&update_model);
    targets.append(&remove_model);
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
        "GGUF · Auto (GPU/CPU)",
        "GGUF · CPU only",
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
    let inventory_text = info("");
    inventory_text.add_css_class("mono");
    let details = column(6);
    details.append(&raw);
    details.append(&inventory_text);
    technical.set_child(Some(&details));
    service.append(&technical);
    let inventory = Rc::new(RefCell::new(Inventory::default()));
    let preferred = Rc::new(RefCell::new(None));
    let active = Rc::new(Cell::new(false));
    let extras = column(18);
    let panel = Rc::new(Panel {
        visible: Cell::new(false),
        can_stop: Cell::new(false),
        reload: Cell::new(false),
        reader: RefCell::default(),
        launch: RefCell::default(),
        clock: RefCell::default(),
        inventory_text,
        report: status.clone(),
        extras: extras.clone(),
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
        update_model: update_model.clone(),
        remove_model: remove_model.clone(),
        hint,
    });
    // A dry run describes one selection. Do not leave its result on different settings.
    let checked = Rc::new(Cell::new(false));
    let invalidate_check = {
        let checked = checked.clone();
        let plan = plan.clone();
        let status = status.clone();
        move || {
            if checked.replace(false) {
                plan.set_visible(false);
                status.set_visible(false);
            }
        }
    };
    for (selector, reset) in [(&mounted, true), (&provider, false)] {
        let view = Rc::downgrade(&panel);
        let invalidate = invalidate_check.clone();
        selector.connect_selected_notify(move |_| {
            invalidate();
            if let Some(view) = view.upgrade() {
                view.selection_changed(reset);
            }
        });
    }
    for input in [&context, &budget] {
        let invalidate = invalidate_check.clone();
        input.connect_changed(move |_| invalidate());
    }
    let view = panel.clone();
    refresh.connect_clicked(move |_| {
        invalidate_check();
        view.refresh();
    });
    for (control, dry_run) in [(&run, false), (&check, true)] {
        let outer = service.downgrade();
        let output = status.clone();
        let pick = mounted.downgrade();
        let provider = provider.clone();
        let context = context.clone();
        let budget = budget.clone();
        let inventory = inventory.clone();
        let view = Rc::downgrade(&panel);
        let active = active.clone();
        let plan = plan.clone();
        let plan_text = plan_text.clone();
        let checked = checked.clone();
        ui.click(control, move |u| {
            let (Some(c), Some(dd)) = (outer.upgrade(), pick.upgrade()) else {
                return;
            };
            let Some(choice) = inventory.borrow().choices.get(dd.selected() as usize).cloned() else {
                return;
            };
            if matches!(provider.selected(), 3 | 4) && !choice.gguf {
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
            let Some(view) = view.upgrade() else { return };
            let output = output.clone();
            let plan = plan.clone();
            let plan_text = plan_text.clone();
            let checked = checked.clone();
            let start = move || {
                if !view.visible.get() || view.reader.borrow().is_some() || view.launch.borrow().is_some() || !c.is_sensitive() {
                    return;
                }
                checked.set(dry_run);
                plan.set_visible(false);
                let message = if dry_run {
                    "Checking files and launch options…"
                } else {
                    view.begin(&choice.target);
                    "Preparing the local model. The first launch can take several minutes…"
                };
                let report = output.clone();
                wait(&c, &output, message, job, move |r| {
                    if dry_run && r.ok {
                        let runtime = field(&r.message, "provider").unwrap_or("the selected provider");
                        report.set_text(&format!("Launch check passed for {} using {runtime}. No model was started.", choice.target.name()));
                        plan_text.set_text(&r.message);
                        plan_text.set_visible(true);
                        plan.set_expanded(false);
                        plan.set_visible(true);
                    } else if !dry_run {
                        view.submitted(r);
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
    let stop_view = Rc::downgrade(&panel);
    let stop_status = status.clone();
    ui.click(&stop, move |_| {
        let (Some(c), Some(view)) = (outer.upgrade(), stop_view.upgrade()) else {
            return;
        };
        if view.reader.borrow().is_some() || !c.is_sensitive() {
            return;
        }
        checked.set(false);
        plan.set_visible(false);
        view.end_follow();
        wait(
            &c,
            &stop_status,
            "Stopping the local model…",
            Job::model(&["stop"]),
            move |reply| {
                if reply.ok {
                    view.notice("Stop requested.", false);
                }
                view.read(false);
            },
        );
    });
    {
        let outer = service.downgrade();
        let pick = mounted.downgrade();
        let inventory = inventory.clone();
        let output = status.clone();
        let reload = refresh.downgrade();
        ui.click(&remove_model, move |u| {
            let (Some(c), Some(dd)) = (outer.upgrade(), pick.upgrade()) else {
                return;
            };
            let Some(choice) = inventory.borrow().choices.get(dd.selected() as usize).cloned()
            else {
                return;
            };
            let Target::Custom(alias) = choice.target else {
                return;
            };
            let output = output.clone();
            let reload = reload.clone();
            let alias_clone = alias.clone();
            let detail = if choice.hf_source.is_some() {
                format!(
                    "Remove '{alias}' from your model list and delete its downloaded GGUF file from ~/.local/share/nautical/models?"
                )
            } else {
                format!(
                    "Unregister '{alias}' from Nautical? Files stored outside ~/.local/share/nautical/models are kept untouched."
                )
            };
            confirm(
                &u.window,
                "Remove this model?",
                &detail,
                "Remove",
                move || {
                    wait(
                        &c,
                        &output,
                        "Removing model…",
                        Job::model(&["remove", &alias_clone, "--delete-file"]),
                        move |r| {
                            if r.ok
                                && let Some(b) = reload.upgrade()
                            {
                                b.emit_clicked();
                            }
                        },
                    );
                },
            );
        });
    }
    {
        let outer = service.downgrade();
        let pick = mounted.downgrade();
        let inventory = inventory.clone();
        let output = status.clone();
        let reload = refresh.downgrade();
        let preferred = preferred.clone();
        ui.click(&update_model, move |u| {
            let (Some(c), Some(dd)) = (outer.upgrade(), pick.upgrade()) else {
                return;
            };
            let Some(choice) = inventory
                .borrow()
                .choices
                .get(dd.selected() as usize)
                .cloned()
            else {
                return;
            };
            let Target::Custom(alias) = choice.target else {
                return;
            };
            let Some(src) = choice.hf_source.as_deref() else {
                return;
            };
            let Some((repo, file, rev)) = parse_hf_source(src) else {
                u.toast("Cannot parse the saved Hugging Face source.");
                return;
            };
            let repo = repo.to_owned();
            let file = file.to_owned();
            let rev = rev.to_owned();
            let alias_clone = alias.clone();
            let output = output.clone();
            let reload = reload.clone();
            let preferred = preferred.clone();
            confirm(
                &u.window,
                "Update model from Hugging Face?",
                &format!("Re-download {repo}/{file} ({rev}) and replace '{alias}'?"),
                "Update",
                move || {
                    preferred.replace(Some(alias_clone.clone()));
                    wait(
                        &c,
                        &output,
                        "Downloading updated model from Hugging Face…",
                        Job::model_pull(
                            &[
                                "pull",
                                "--repo",
                                &repo,
                                "--file",
                                &file,
                                "--revision",
                                &rev,
                                "--name",
                                &alias_clone,
                            ],
                            None,
                        ),
                        move |r| {
                            if r.ok
                                && let Some(b) = reload.upgrade()
                            {
                                b.emit_clicked();
                            }
                        },
                    );
                },
            );
        });
    }
    body.append(&service);
    let (samples, test) = super::check::build(ui, crate::checks::Kind::Model);
    let reset = test.clone();
    refresh.connect_clicked(move |_| reset.clear());
    let service_view = Rc::downgrade(&panel);
    service.connect_sensitive_notify(move |controls| {
        if !controls.is_sensitive() {
            test.clear();
        }
        if let Some(panel) = service_view.upgrade() {
            panel.controls();
        }
    });
    extras.append(&huggingface_panel(ui, &refresh, &panel));
    extras.append(&engine_panel(ui));
    extras.append(&samples);
    extras.append(&import_panel(ui, &refresh, preferred, &body));
    body.append(&extras);
    let on_map = refresh.downgrade();
    let entering = Rc::downgrade(&panel);
    scroll.connect_map(move |_| {
        if let (Some(b), Some(view)) = (on_map.upgrade(), entering.upgrade()) {
            view.visible.set(true);
            b.emit_clicked();
        }
    });
    scroll.connect_unmap(move |_| panel.leave());
    scroll
}

fn import_panel(
    ui: &Rc<Ui>,
    refresh: &gtk::Button,
    preferred: Rc<RefCell<Option<String>>>,
    page: &gtk::Box,
) -> gtk::Box {
    let custom = card();
    custom.append(&title(
        "Import an existing model",
        "Choose a trusted GGUF for GPU or CPU use. Hugging Face folders need the optional vLLM runtime.",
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
        "Temporary GGUF files are copied into managed storage. Keep other sources in place. Starting a model is a separate step.",
        "footnote",
    ));
    let output = info("");
    custom.append(&output);
    let entry = path.clone();
    ui.click(&browse, move |u| chooser(&u.window, &entry, true));
    let entry = path.clone();
    ui.click(&file, move |u| chooser(&u.window, &entry, false));
    // Verification can write the model registry. Serialize it with server jobs.
    let controls = page.downgrade();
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
        assert!(launch_job(&Target::Custom("demo".into()), 4, "", "", true).is_ok());
        assert!(launch_job(&Target::Custom("demo".into()), 5, "", "", true).is_err());
    }
}

fn huggingface_panel(ui: &Rc<Ui>, refresh: &gtk::Button, panel: &Rc<Panel>) -> gtk::Box {
    let box_card = card();
    box_card.append(&title(
        "Download or update from Hugging Face",
        "Pull a Nautical GGUF or any compatible Hugging Face GGUF repository into ~/.local/share/nautical/models.",
    ));

    // Keep cancellation outside the disabled input group. The controller
    // owns all model metadata, including the installed catalog revisions.
    let inputs = column(8);
    box_card.append(&inputs);
    let catalog_entries = Rc::new(RefCell::new(Vec::<CatalogEntry>::new()));
    let catalog_dd = gtk::DropDown::from_strings(&[]);
    catalog_dd.set_sensitive(false);
    catalog_dd.set_hexpand(true);
    let pull_catalog = button("Download", "primary");
    pull_catalog.set_sensitive(false);
    let catalog_row = row(8);
    catalog_row.append(&catalog_dd);
    catalog_row.append(&pull_catalog);
    let catalog_note = label("Loading model choices…", "muted");
    inputs.append(&catalog_row);
    inputs.append(&catalog_note);

    let custom_exp = gtk::Expander::new(Some("Custom Hugging Face repository"));
    let custom_col = column(8);
    custom_col.set_margin_top(9);
    let repo_entry = entry("Repository (owner/repo or Hugging Face URL)");
    let file_entry = entry("GGUF file path  ·  Leave blank to auto-detect single GGUF");
    let alias_entry = entry("Local alias  ·  Optional");
    alias_entry.set_max_length(64);
    let token_entry = gtk::PasswordEntry::builder()
        .placeholder_text("Access token  ·  Optional, only for private repos")
        .show_peek_icon(true)
        .hexpand(true)
        .build();
    let custom_opts = row(8);
    let make_default = gtk::CheckButton::with_label("Set as default");
    make_default.set_active(true);
    let pull_custom = button("Pull GGUF", "primary");
    custom_opts.append(&alias_entry);
    custom_opts.append(&make_default);
    custom_opts.append(&pull_custom);
    custom_col.append(&repo_entry);
    custom_col.append(&file_entry);
    custom_col.append(&custom_opts);
    custom_col.append(&token_entry);
    custom_exp.set_child(Some(&custom_col));
    inputs.append(&custom_exp);

    let progress_row = row(8);
    let status = info("");
    status.set_hexpand(true);
    let cancel_btn = button("Cancel", "danger");
    cancel_btn.set_visible(false);
    progress_row.append(&status);
    progress_row.append(&cancel_btn);
    box_card.append(&progress_row);

    let active_stop: Rc<RefCell<Option<Stop>>> = Rc::new(RefCell::new(None));
    let cancel_stop = active_stop.clone();
    cancel_btn.connect_clicked(move |b| {
        b.set_sensitive(false);
        if let Some(s) = cancel_stop.borrow().as_ref() {
            s.cancel();
        }
    });

    {
        let entries_ref = catalog_entries.clone();
        let note_ref = catalog_note.clone();
        let btn_ref = pull_catalog.clone();
        catalog_dd.connect_selected_notify(move |dd| {
            if let Some(item) = entries_ref.borrow().get(dd.selected() as usize) {
                note_ref.set_text(&item.summary_line());
                btn_ref.set_label(item.button_label());
            }
        });
    }

    {
        let entries_ref = catalog_entries.clone();
        let dd_weak = catalog_dd.downgrade();
        let note_weak = catalog_note.downgrade();
        let btn_weak = pull_catalog.downgrade();
        let generation = Rc::new(Cell::new(0u64));
        // The page emits Refresh on map, after a pull, and after removal.
        // Preserve the chosen ID across reorderings and reject stale replies.
        refresh.connect_clicked(move |_| {
            let seq = generation.get() + 1;
            generation.set(seq);
            let generation = generation.clone();
            let entries = entries_ref.clone();
            let (Some(dd), Some(note), Some(btn)) =
                (dd_weak.upgrade(), note_weak.upgrade(), btn_weak.upgrade())
            else {
                return;
            };
            let selected = entries
                .borrow()
                .get(dd.selected() as usize)
                .map(|e| e.id.clone());
            btn.set_sensitive(false);
            dd.set_sensitive(false);
            start(Job::model(&["catalog", "--json"]), move |reply| {
                if generation.get() != seq {
                    return;
                }
                if reply.ok
                    && let Some(loaded) = CatalogEntry::parse_json(&reply.message)
                    && !loaded.is_empty()
                {
                    let current = loaded
                        .iter()
                        .position(|e| Some(&e.id) == selected.as_ref())
                        .unwrap_or(0);
                    let names: Vec<_> = loaded.iter().map(|e| e.name.as_str()).collect();
                    let model = gtk::StringList::new(&names);
                    entries.replace(loaded);
                    dd.set_model(Some(&model));
                    dd.set_selected(current as u32);
                    let data = entries.borrow();
                    let item = &data[current];
                    note.set_text(&item.summary_line());
                    btn.set_label(item.button_label());
                    btn.set_sensitive(true);
                    dd.set_sensitive(true);
                } else {
                    entries.borrow_mut().clear();
                    dd.set_model(None::<&gtk::gio::ListModel>);
                    note.set_text(CatalogEntry::UNAVAILABLE);
                }
            });
        });
    }

    let run_pull = {
        let refresh_weak = refresh.downgrade();
        let preferred = panel.preferred.clone();
        let status = status.clone();
        let cancel_btn = cancel_btn.clone();
        let active_stop = active_stop.clone();
        let box_weak = inputs.downgrade();
        move |u: &Rc<Ui>, args: Vec<String>, token: Option<String>, summary: String| {
            if active_stop.borrow().is_some() {
                u.toast("A Hugging Face download is already running.");
                return;
            }
            let Some(outer_box) = box_weak.upgrade() else {
                return;
            };
            outer_box.set_sensitive(false);
            cancel_btn.set_sensitive(true);
            cancel_btn.set_visible(true);
            status.set_visible(true);
            status.remove_css_class("error");
            status.set_text(&summary);
            let arg_refs: Vec<&str> = args.iter().map(String::as_str).collect();
            let job = Job::model_pull(&arg_refs, token.as_deref());
            let box_done = outer_box.downgrade();
            let status_done = status.clone();
            let cancel_done = cancel_btn.clone();
            let active_done = active_stop.clone();
            let reload = refresh_weak.clone();
            let pref = preferred.clone();
            let ui_weak = Rc::downgrade(u);
            let stop = start(job, move |reply| {
                active_done.borrow_mut().take();
                cancel_done.set_visible(false);
                if let Some(b) = box_done.upgrade() {
                    b.set_sensitive(true);
                }
                report(&status_done, &reply);
                if reply.ok {
                    let name = field(&reply.message, "name")
                        .filter(|s| valid_alias(s))
                        .map(str::to_owned);
                    pref.replace(name);
                    if let Some(r) = reload.upgrade() {
                        r.emit_clicked();
                    }
                    if let Some(u) = ui_weak.upgrade() {
                        u.toast("Model downloaded from Hugging Face.");
                    }
                }
            });
            active_stop.replace(Some(stop));
        }
    };

    {
        let entries_ref = catalog_entries.clone();
        let dd_weak = catalog_dd.downgrade();
        let run_pull = run_pull.clone();
        let panel = Rc::downgrade(panel);
        ui.click(&pull_catalog, move |u| {
            let Some(dd) = dd_weak.upgrade() else { return };
            let Some(item) = entries_ref.borrow().get(dd.selected() as usize).cloned() else {
                return;
            };
            let args = match item.action() {
                Some(CatalogAction::Select(alias)) => {
                    let Some(panel) = panel.upgrade() else { return };
                    let index = panel.inventory.borrow().choices.iter().position(
                        |choice| matches!(&choice.target, Target::Custom(name) if name == &alias),
                    );
                    let Some(index) = index else {
                        u.toast(
                            "No usable copy in the model list. Refresh and check the inventory.",
                        );
                        return;
                    };
                    panel.mounted.set_selected(index as u32);
                    panel.mounted.grab_focus();
                    u.toast("Selected the local copy. Choose Check launch when ready.");
                    return;
                }
                Some(CatalogAction::Pull(args)) => args,
                None => {
                    u.toast("Cannot identify the model alias. Refresh Models and try again.");
                    return;
                }
            };
            let verb = if item.installed {
                "Updating"
            } else {
                "Downloading"
            };
            run_pull(
                u,
                args,
                None,
                format!(
                    "{verb} {} from {}… This can take several minutes.",
                    item.name, item.repo
                ),
            );
        });
    }

    {
        let repo_entry = repo_entry.clone();
        let file_entry = file_entry.clone();
        let alias_entry = alias_entry.clone();
        let token_entry = token_entry.clone();
        let make_default = make_default.clone();
        let run_pull = run_pull;
        ui.click(&pull_custom, move |u| {
            let raw_repo = repo_entry.text().trim().to_owned();
            if !valid_hf_repo(&raw_repo) {
                u.toast("Enter a Hugging Face repository as owner/repo (or full URL).");
                return;
            }
            let repo = raw_repo
                .strip_prefix("https://huggingface.co/")
                .unwrap_or(&raw_repo)
                .trim_end_matches('/')
                .to_owned();
            let mut args = vec!["pull".into(), "--repo".into(), repo.clone()];
            let file = file_entry.text().trim().to_owned();
            if !file.is_empty() {
                args.extend(["--file".into(), file]);
            }
            let alias = alias_entry.text().trim().to_owned();
            if !alias.is_empty() {
                if !valid_alias(&alias) {
                    u.toast("Use letters, digits, dots, underscores or dashes for the alias.");
                    return;
                }
                args.extend(["--name".into(), alias]);
            }
            if make_default.is_active() {
                args.push("--set-default".into());
            }
            let tok = token_entry.text().to_string();
            let token = (!tok.trim().is_empty()).then_some(tok);
            run_pull(
                u,
                args,
                token,
                format!("Downloading GGUF from {repo}… This can take several minutes."),
            );
        });
    }

    box_card
}

fn engine_panel(ui: &Rc<Ui>) -> gtk::Box {
    let engine_card = card();
    engine_card.append(&title(
        "Inference engine (Bring Your Own Engine)",
        "Point the assistant harness to Nautical’s managed server or any local OpenAI-compatible loopback engine.",
    ));

    const PRESETS: [(&str, &str, &str); 5] = [
        (
            "Nautical Managed (127.0.0.1:8787)",
            DEFAULT_ENDPOINT,
            DEFAULT_MODEL_ALIAS,
        ),
        (
            "Ollama (127.0.0.1:11434)",
            "http://127.0.0.1:11434/v1",
            "qwen2.5:7b",
        ),
        (
            "LM Studio (127.0.0.1:1234)",
            "http://127.0.0.1:1234/v1",
            "local-model",
        ),
        (
            "Local vLLM / OpenAI server (127.0.0.1:8000)",
            "http://127.0.0.1:8000/v1",
            "nautical",
        ),
        ("Custom loopback endpoint", "", ""),
    ];

    let preset_labels: Vec<&str> = PRESETS.iter().map(|p| p.0).collect();
    let presets = gtk::DropDown::from_strings(&preset_labels);
    let current = ui.settings.borrow().clone();
    let initial_idx = PRESETS
        .iter()
        .position(|(_, ep, _)| *ep == current.endpoint)
        .unwrap_or(4);
    presets.set_selected(initial_idx as u32);

    let endpoint_entry = entry("Loopback HTTP endpoint (e.g. http://127.0.0.1:8787/v1)");
    endpoint_entry.set_text(&current.endpoint);
    let alias_entry = entry("Served model ID (e.g. nautical or qwen2.5:7b)");
    alias_entry.set_text(&current.model_alias);

    let ep_ref = endpoint_entry.clone();
    let al_ref = alias_entry.clone();
    presets.connect_selected_notify(move |dd| {
        if let Some((_, ep, alias)) = PRESETS.get(dd.selected() as usize)
            && !ep.is_empty()
        {
            ep_ref.set_text(ep);
            if !alias.is_empty() {
                al_ref.set_text(alias);
            }
        }
    });

    let fields = row(8);
    fields.append(&endpoint_entry);
    fields.append(&alias_entry);

    let actions = row(8);
    let apply_btn = button("Apply to harness", "primary");
    let reset_btn = button("Reset to Nautical Managed", "");
    actions.append(&apply_btn);
    actions.append(&reset_btn);
    let status = info("");

    {
        let endpoint_entry = endpoint_entry.clone();
        let alias_entry = alias_entry.clone();
        let status = status.clone();
        ui.click(&apply_btn, move |u| {
            let ep = match validate_loopback_endpoint(endpoint_entry.text().trim()) {
                Ok(v) => v,
                Err(msg) => {
                    u.toast(msg);
                    return;
                }
            };
            let alias = match validate_model_alias(alias_entry.text().trim()) {
                Ok(v) => v,
                Err(msg) => {
                    u.toast(msg);
                    return;
                }
            };
            match u.paths.save_engine(&ep, &alias) {
                Ok((saved_ep, saved_alias)) => {
                    endpoint_entry.set_text(&saved_ep);
                    alias_entry.set_text(&saved_alias);
                    {
                        let mut s = u.settings.borrow_mut();
                        s.endpoint = saved_ep.clone();
                        s.model_alias = saved_alias.clone();
                    }
                    u.refresh_engine_badge();
                    status.remove_css_class("error");
                    status.set_visible(true);
                    status.set_text(&format!(
                        "Harness updated: model '{saved_alias}' at {saved_ep}"
                    ));
                    u.toast("Assistant harness endpoint updated.");
                }
                Err(e) => {
                    status.add_css_class("error");
                    status.set_visible(true);
                    status.set_text(&e.to_string());
                    u.toast(&e.to_string());
                }
            }
        });
    }

    {
        let presets = presets.clone();
        let endpoint_entry = endpoint_entry.clone();
        let alias_entry = alias_entry.clone();
        let status = status.clone();
        ui.click(&reset_btn, move |u| {
            presets.set_selected(0);
            endpoint_entry.set_text(DEFAULT_ENDPOINT);
            alias_entry.set_text(DEFAULT_MODEL_ALIAS);
            match u.paths.save_engine(DEFAULT_ENDPOINT, DEFAULT_MODEL_ALIAS) {
                Ok((saved_ep, saved_alias)) => {
                    {
                        let mut s = u.settings.borrow_mut();
                        s.endpoint = saved_ep.clone();
                        s.model_alias = saved_alias.clone();
                    }
                    u.refresh_engine_badge();
                    status.remove_css_class("error");
                    status.set_visible(true);
                    status.set_text(&format!(
                        "Harness reset to Nautical Managed ({saved_ep}, alias '{saved_alias}')."
                    ));
                    u.toast("Reset to Nautical Managed engine.");
                }
                Err(e) => u.toast(&e.to_string()),
            }
        });
    }

    engine_card.append(&presets);
    engine_card.append(&fields);
    engine_card.append(&actions);
    engine_card.append(&status);
    engine_card
}
