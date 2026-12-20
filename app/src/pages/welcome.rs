use crate::{
    Page, Ui,
    bridge::{Job, Stop},
    model_status::{CatalogEntry, Install},
    widgets::*,
};
use gtk::{Align, prelude::*};
use std::{cell::RefCell, rc::Rc};

#[derive(Default)]
struct Picker {
    generation: u64,
    download: Option<Stop>,
}

impl Picker {
    fn refresh(&mut self) -> Option<u64> {
        if self.download.is_some() {
            return None;
        }
        self.generation += 1;
        Some(self.generation)
    }

    fn current(&self, generation: u64) -> bool {
        self.generation == generation && self.download.is_none()
    }

    fn cancel(&self) {
        if let Some(stop) = &self.download {
            stop.cancel();
        }
    }
}

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let welcome = column(18);
    margin(&welcome, 30, 28);
    let art = column(0);
    ui.welcome_art.set(Some(&art));
    ui.refresh_welcome_art();
    welcome.append(&art);

    let picker = card();
    picker.append(&title(
        "Choose a local AI model",
        "Download a Nautical model from Hugging Face, or connect your own local engine anytime from Models.",
    ));
    let suggestion = std::fs::read_to_string("/etc/nautical/model-suggestion").unwrap_or_default();
    let list = column(10);
    let footer_actions = row(8);
    let custom_btn = button("Other models…", "");
    ui.click(&custom_btn, |u| u.goto(Page::Models));
    let cancel_btn = button("Cancel download", "danger");
    cancel_btn.set_visible(false);
    let open_models_btn = button("Open Models & start", "primary");
    open_models_btn.set_visible(false);
    ui.click(&open_models_btn, |u| u.goto(Page::Models));
    let without = button("Continue without a model", "");
    ui.click(&without, |u| u.goto(Page::Chat));
    footer_actions.append(&without);
    footer_actions.append(&custom_btn);
    footer_actions.append(&cancel_btn);
    footer_actions.append(&open_models_btn);

    let status = info("");
    let active_pull = Rc::new(RefCell::new(Picker::default()));
    let pull_cancel = active_pull.clone();
    cancel_btn.connect_clicked(move |btn| {
        btn.set_sensitive(false);
        pull_cancel.borrow().cancel();
    });

    let render_entries = {
        let list = list.clone();
        let status = status.clone();
        let cancel_btn = cancel_btn.clone();
        let open_models_btn = open_models_btn.clone();
        let active_pull = active_pull.clone();
        let picker_weak = picker.downgrade();
        let ui_weak = Rc::downgrade(ui);
        move |mut entries: Vec<CatalogEntry>| {
            entries.sort_by_key(|e| e.id != suggestion.trim());
            clear(&list);
            for entry in entries {
                let r = row(12);
                let mut detail = entry.summary_line();
                if entry.id == suggestion.trim() && !entry.installed {
                    detail = format!("Selected during setup · {detail}");
                }
                let words = title(&entry.name, &detail);
                r.append(&words);
                if entry.installed {
                    let badge = button("Installed · Manage", "");
                    let u_weak = ui_weak.clone();
                    badge.connect_clicked(move |_| {
                        if let Some(u) = u_weak.upgrade() {
                            u.goto(Page::Models);
                        }
                    });
                    r.append(&badge);
                } else {
                    let dl = button("Download", "primary");
                    let list_ref = list.downgrade();
                    let status_ref = status.clone();
                    let cancel_ref = cancel_btn.clone();
                    let open_ref = open_models_btn.clone();
                    let active_ref = active_pull.clone();
                    let picker_w = picker_weak.clone();
                    let u_weak = ui_weak.clone();
                    let entry_id = entry.id.clone();
                    let entry_name = entry.name.clone();
                    let entry_repo = entry.repo.clone();
                    let dl_weak = dl.downgrade();
                    dl.connect_clicked(move |_| {
                        if active_ref.borrow().download.is_some() {
                            return;
                        }
                        let Some(list_done) = list_ref.upgrade() else { return };
                        list_done.set_sensitive(false);
                        cancel_ref.set_sensitive(true);
                        cancel_ref.set_visible(true);
                        open_ref.set_visible(false);
                        status_ref.set_visible(true);
                        status_ref.remove_css_class("error");
                        status_ref.set_text(&format!(
                            "Downloading {entry_name} from {entry_repo}… This can take several minutes."
                        ));
                        let job = Job::model_pull(&["pull", &entry_id, "--set-default"], None);
                        let download = dl_weak.clone();
                        let status_done = status_ref.clone();
                        let cancel_done = cancel_ref.clone();
                        let open_done = open_ref.clone();
                        let active_done = active_ref.clone();
                        let u_done = u_weak.clone();
                        let p_done = picker_w.clone();
                        let entry_done = entry_name.clone();
                        let stop = start(job, move |reply| {
                            active_done.borrow_mut().download.take();
                            cancel_done.set_visible(false);
                            list_done.set_sensitive(true);
                            if reply.ok {
                                if let Some(download) = download.upgrade() {
                                    download.set_label("Installed");
                                    download.set_sensitive(false);
                                }
                                status_done.remove_css_class("error");
                                status_done.set_text(&format!(
                                    "{entry_done} downloaded and verified. Click Open Models & start when ready."
                                ));
                                open_done.set_visible(true);
                                if let (Some(u), Some(_)) = (u_done.upgrade(), p_done.upgrade()) {
                                    u.toast(&format!("{entry_done} is ready in Models."));
                                }
                            } else {
                                report(&status_done, &reply);
                            }
                        });
                        active_ref.borrow_mut().download = Some(stop);
                    });
                    r.append(&dl);
                }
                list.append(&r);
            }
        }
    };

    picker.append(&list);
    picker.append(&footer_actions);
    picker.append(&status);
    welcome.append(&picker);

    let installation = Install::system();
    let actions = card();
    actions.append(&title(
        "Make it yours",
        "Setup is optional. Reopen this guide anytime from the sidebar.",
    ));
    for (page, name, detail) in [
        (Page::Models, installation.title(), installation.intro()),
        (
            Page::Settings,
            "Master prompt and privacy",
            "Choose the assistant’s style, voice and memory settings. Review permissions.",
        ),
        (
            Page::Memory,
            "Review saved memory",
            "Inspect project, shared and system notes. Keep passwords and private keys out.",
        ),
        (
            Page::Diagnostics,
            "Check this computer",
            "Inspect local hardware and services without installing a model.",
        ),
    ] {
        let b = gtk::Button::new();
        b.add_css_class("flat");
        let item = row(14);
        let image = icon(page.info().1);
        image.add_css_class("badge");
        item.append(&image);
        item.append(&title(name, detail));
        item.append(&icon("go-next-symbolic"));
        b.set_child(Some(&item));
        actions.append(&b);
        ui.click(&b, move |u| u.goto(page));
    }
    welcome.append(&actions);
    let bottom = row(12);
    let text = label(
        "Hold Ctrl+Alt+V to dictate a draft (or press Super+Shift+A anywhere in Hyprland). You review it before sending.",
        "muted",
    );
    text.set_hexpand(true);
    let start_btn = action("go-next-symbolic", "Open assistant", "primary");
    start_btn.set_valign(Align::Center);
    ui.click(&start_btn, |u| u.goto(Page::Chat));
    bottom.append(&text);
    bottom.append(&start_btn);
    welcome.append(&bottom);
    let scroll = scroller(&welcome);
    // The stack caches Welcome. Models or the terminal may have added or
    // removed files while it was hidden. Keep an active transfer cancellable.
    scroll.connect_map(move |_| {
        let Some(generation) = active_pull.borrow_mut().refresh() else {
            return;
        };
        clear(&list);
        status.set_visible(false);
        open_models_btn.set_visible(false);
        let loading = label("Loading model choices…", "muted");
        list.append(&loading);
        let active = active_pull.clone();
        let render = render_entries.clone();
        start(Job::model(&["catalog", "--json"]), move |reply| {
            if !active.borrow().current(generation) {
                return;
            }
            if reply.ok
                && let Some(entries) = CatalogEntry::parse_json(&reply.message)
                && !entries.is_empty()
            {
                render(entries);
            } else {
                loading.set_text(CatalogEntry::UNAVAILABLE);
            }
        });
    });
    scroll
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn returning_from_models_requests_a_fresh_catalog_and_ignores_old_replies() {
        let mut picker = Picker::default();
        let old = picker.refresh().unwrap();
        let latest = picker.refresh().unwrap();
        assert!(!picker.current(old));
        assert!(picker.current(latest));
    }

    #[test]
    fn remapping_welcome_preserves_the_original_cancel_handle_until_completion() {
        let stop = Stop::default();
        let mut picker = Picker::default();
        let original = picker.refresh().unwrap();
        picker.download = Some(stop.clone());
        assert!(picker.refresh().is_none());
        assert!(!picker.current(original));
        picker.cancel();
        assert!(stop.cancelled());
        assert!(picker.refresh().is_none());
        picker.download.take();
        assert!(picker.refresh().is_some());
        assert!(!picker.current(original));
    }
}
