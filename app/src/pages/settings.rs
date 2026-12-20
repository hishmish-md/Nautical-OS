use crate::{Page, Ui, bridge::Job, state::STYLE_NAMES, widgets::*};
use gtk::{Align, prelude::*};
use std::rc::Rc;

fn editor(text: &str, height: i32) -> (gtk::ScrolledWindow, gtk::TextBuffer) {
    let view = gtk::TextView::builder()
        .wrap_mode(gtk::WrapMode::WordChar)
        .accepts_tab(false)
        .build();
    let buffer = view.buffer();
    buffer.set_text(text);
    let frame = scroller(&view);
    frame.set_height_request(height);
    frame.set_vexpand(false);
    frame.add_css_class("master");
    (frame, buffer)
}
fn content(buffer: &gtk::TextBuffer) -> String {
    buffer
        .text(&buffer.start_iter(), &buffer.end_iter(), false)
        .to_string()
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page("Settings", "Customize your desktop and local assistant.");
    let s = ui.settings.borrow().clone();
    let tabs = gtk::Stack::builder()
        .hhomogeneous(false)
        .vhomogeneous(false)
        .build();
    let links = gtk::StackSwitcher::builder()
        .stack(&tabs)
        .halign(Align::Start)
        .build();
    let tab_bar = gtk::ScrolledWindow::builder()
        .hscrollbar_policy(gtk::PolicyType::Automatic)
        .vscrollbar_policy(gtk::PolicyType::Never)
        .child(&links)
        .build();
    body.append(&tab_bar);
    body.append(&tabs);
    let assistant = card();
    let fields = row(12);
    let name = entry("Assistant display name");
    name.set_max_length(24);
    name.set_text(&s.assistant_name);
    let mut choices = STYLE_NAMES.to_vec();
    if !choices.contains(&s.personality.as_str()) {
        choices.push(&s.personality);
    }
    let style = gtk::DropDown::from_strings(&choices);
    style.set_selected(
        choices
            .iter()
            .position(|v| *v == s.personality)
            .unwrap_or(0) as u32,
    );
    fields.append(&name);
    fields.append(&style);
    assistant.append(&title(
        "Name and conversation style",
        "Choose Custom to write your own style instructions.",
    ));
    assistant.append(&fields);
    let custom = ui.paths.custom_style();
    let master = ui.paths.master();
    let editable = custom.is_ok() && master.is_ok();
    if let Some(error) = custom.as_ref().err().or(master.as_ref().err()) {
        assistant.append(&label(&error.to_string(), "error"));
    }
    let custom_group = column(8);
    let (custom_frame, custom_text) = editor(&custom.unwrap_or_default(), 80);
    custom_group.append(&label(
        "Style instructions use the first 320 characters.",
        "muted",
    ));
    custom_group.append(&custom_frame);
    custom_group.set_visible(s.personality == "custom");
    assistant.append(&custom_group);
    style.connect_selected_notify(move |dd| custom_group.set_visible(dd.selected() == 4));
    assistant.append(&title(
        "Master prompt",
        "The first 1,100 characters guide the model. Permission checks always apply.",
    ));
    let (master_frame, master_text) = editor(&master.unwrap_or_default(), 138);
    assistant.append(&master_frame);
    let (plain, chat_only) = toggle(
        "Chat only",
        "For general models. Disable all model-requested operations.",
        s.chat_only,
    );
    ui.chat_only.set(Some(&chat_only));
    assistant.append(&plain);
    tabs.add_titled(&assistant, Some("assistant"), "Assistant");
    let privacy = card();
    let (history, keep) = toggle(
        "Save chat history",
        "Keep up to 40 exchanges per project on this device. Avoid entering secrets.",
        s.keep_history,
    );
    let (notes, memory) = toggle(
        "Use saved memory",
        "Use and edit your confirmed notes. Turning this off keeps existing entries.",
        s.memory,
    );
    let (search, retrieval) = toggle(
        "Use indexed documentation",
        "Include relevant local references when answering.",
        s.retrieval,
    );
    let (voice, wake) = toggle(
        "Show local wake listening",
        "Adds a control to listen for “Hey Nautical” for up to 29 minutes. Start it manually in chat.",
        s.wake_enabled,
    );
    for part in [history, notes, search, voice] {
        privacy.append(&part);
    }
    let forget = button("Clear this project’s chat history", "danger");
    forget.set_halign(Align::Start);
    ui.click(&forget, move |u| {
        if u.chat.busy() {
            u.toast("Finish the current request or recording first.");
            return;
        }
        let project = u.project();
        let weak = Rc::downgrade(u);
        confirm(
            &u.window,
            "Clear chat history?",
            &format!("Delete the saved chat and clear this window’s conversation for {project}. Saved memory is separate."),
            "Clear history",
            move || {
                if let Some(ui) = weak.upgrade() {
                    match ui.paths.clear(&project) {
                        Err(e) => ui.toast(&e.to_string()),
                        Ok(()) => {
                            if ui.project() == project && !ui.chat.busy() {
                                ui.chat.reset();
                            }
                            ui.toast("Chat history cleared.");
                        }
                    }
                }
            },
        );
    });
    privacy.append(&forget);
    tabs.add_titled(&privacy, Some("privacy"), "Privacy");
    let appearance = card();
    let theme = row(16);
    theme.append(&title(
        "Desktop theme",
        "Switch between light and twilight straight away.",
    ));
    let change = action("weather-clear-night-symbolic", "Switch theme", "");
    ui.click(&change, |u| {
        if u.theme.is_sensitive() {
            u.toggle_theme();
        }
    });
    theme.append(&change);
    appearance.append(&theme);
    let (glass, opaque) = toggle(
        "Opaque background",
        "Use a solid window background in this app.",
        s.opaque,
    );
    let (motion, reduced) = toggle(
        "Reduce motion",
        "Disable transitions in the assistant.",
        s.reduced_motion,
    );
    appearance.append(&glass);
    appearance.append(&motion);
    appearance.append(&label(
        "Ctrl+L   Focus the message\nCtrl+N   New chat\nCtrl+Alt+V   Hold to dictate (Super+Shift+A globally in Hyprland)\nCtrl+,   Open settings",
        "muted",
    ));
    tabs.add_titled(&appearance, Some("desktop"), "Appearance");
    let access = card();
    access.append(&title("Permissions and activity", "The assistant can only request registered operations. Review each change before approving it."));
    let actions = row(8);
    let result = info("");
    result.add_css_class("mono");
    let previous = result.downgrade();
    ui.project_name.connect_label_notify(move |_| {
        if let Some(r) = previous.upgrade() {
            r.set_text("");
            r.set_visible(false);
        }
    });
    for (caption, index) in [
        ("Allowed operations", 0),
        ("Project activity", 1),
        ("Assistant status", 2),
    ] {
        let b = button(caption, "");
        let controls = actions.downgrade();
        let target = result.clone();
        ui.click(&b, move |u| {
            if let Some(controls) = controls.upgrade() {
                let job = match index {
                    0 => Job::operations(),
                    1 => Job::audit(&u.project()),
                    _ => Job::status(),
                };
                let project = u.project();
                let weak = Rc::downgrade(u);
                let report = target.clone();
                wait(
                    &controls,
                    &target,
                    "Reading local information…",
                    job,
                    move |_| {
                        if weak.upgrade().is_some_and(|u| u.project() != project) {
                            report.set_text("");
                            report.set_visible(false);
                        }
                    },
                );
            }
        });
        actions.append(&b);
    }
    access.append(&actions);
    access.append(&result);
    tabs.add_titled(&access, Some("permissions"), "Permissions");
    let about = card();
    about.append(&title(
        &format!("Nautical OS Assistant {}", env!("CARGO_PKG_VERSION")),
        "Deep Space Minimal · Local-first Arch desktop and typed system assistant.",
    ));
    let about_div = gtk::Separator::new(gtk::Orientation::Horizontal);
    about_div.add_css_class("divider");
    about.append(&about_div);
    about.append(&title(
        "Starfield Wallpaper Attribution (heic1215a)",
        "Hubble image of MACS J0717 with mass overlay — Source: https://esahubble.org/images/heic1215a/",
    ));
    let hubble_credit = label(
        "Credit: NASA, ESA, Harald Ebeling (University of Hawaii at Manoa) & Jean-Paul Kneib (LAM) — Source: ESA/Hubble\n\
         License: CC BY 4.0 (https://esahubble.org/copyright/; 2012 Wikimedia Commons mirror notes CC BY 3.0 Unported).\n\
         Modifications: Center-cropped 7 px horizontally and Lanczos-scaled from 4000×2246 to 3840×2160 (and 1920×1080 for GRUB). No ESA, NASA, or Hubble endorsement is implied.",
        "muted",
    );
    hubble_credit.set_selectable(true);
    about.append(&hubble_credit);
    about.append(&label(
        "Light wallpaper: Original Nautical OS pale-blue/silver daylight artwork.\n\
         Typography, icons & cursors: IBM Plex Sans & Arabic (OFL-1.1), CaskaydiaCove Nerd Font (OFL-1.1), Papirus Icon Theme (GPL-3.0-or-later), papirus-folders (MIT), Bibata-Modern-Ice (GPL-3.0-or-later).\n\
         Full notices: /usr/share/licenses/nautical-identity/CREDITS.md",
        "muted",
    ));
    tabs.add_titled(&about, Some("about"), "About");
    let controls = row(8);
    let spacer = column(0);
    spacer.set_hexpand(true);
    let discard = button("Reset form", "flat");
    let save = button("Save settings", "primary");
    save.set_sensitive(editable);
    controls.append(&spacer);
    controls.append(&discard);
    controls.append(&save);
    body.append(&controls);
    ui.click(&discard, |u| u.rebuild(Page::Settings));
    ui.click(&save, move |u| {
        let mut cfg = u.settings.borrow().clone();
        cfg.assistant_name = name.text().trim().to_owned();
        if cfg.assistant_name.is_empty() {
            u.toast("Give your assistant a display name.");
            return;
        }
        cfg.personality = style
            .selected_item()
            .and_downcast::<gtk::StringObject>()
            .map(|v| v.string().into())
            .unwrap_or_else(|| "professional".into());
        cfg.chat_only = chat_only.is_active();
        cfg.keep_history = keep.is_active();
        cfg.memory = memory.is_active();
        cfg.retrieval = retrieval.is_active();
        cfg.wake_enabled = wake.is_active();
        cfg.opaque = opaque.is_active();
        cfg.reduced_motion = reduced.is_active();
        let prompt = content(&master_text);
        let custom = content(&custom_text);
        if cfg.personality == "custom" && custom.trim().is_empty() {
            u.toast("Write your custom style or choose a built-in style.");
            return;
        }
        match u.paths.save_preferences(&cfg, &prompt, &custom) {
            Err(e) => u.toast(&e.to_string()),
            Ok(()) => {
                let memory_changed = u.settings.borrow().memory != cfg.memory;
                u.settings.replace(cfg);
                u.refresh_appearance();
                if memory_changed {
                    u.rebuild(Page::Memory);
                }
                u.toast("Settings saved.");
            }
        }
    });
    scroll
}
