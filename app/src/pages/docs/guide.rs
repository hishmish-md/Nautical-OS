//! One local read, followed by in-memory filtering and navigation only.
mod data;

use crate::{bridge::Job, widgets::*};
use data::Topic;
use gtk::prelude::*;
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

pub(super) fn panel(manual: &gtk::Entry) -> gtk::Box {
    let section = column(8);
    section.add_css_class("media-guide");
    let caption = row(9);
    caption.append(&icon("help-browser-symbolic"));
    caption.append(&label("Quick reference", "suggestion-text"));
    caption.append(&label("Offline", "pill"));
    section.append(&caption);
    let filters = row(8);
    let filter = entry("Filter by words or topic ID, e.g. free space");
    filter.update_property(&[gtk::accessible::Property::Label(
        "Filter built-in quick reference topics",
    )]);
    filter.set_max_length(120);
    let reset = icon_button("edit-clear-symbolic", "Clear the topic filter");
    reset.set_sensitive(false);
    let toggle = gtk::ToggleButton::with_label("Browse");
    toggle.set_tooltip_text(Some("Show or hide the offline topic reader"));
    filters.append(&filter);
    filters.append(&reset);
    filters.append(&toggle);
    section.append(&filters);
    let content = column(10);
    content.append(&label("Opening built-in topics…", "muted"));
    content.set_visible(false);
    section.append(&content);

    let requested = Cell::new(false);
    let content = content.downgrade();
    let input = filter.downgrade();
    reset.connect_clicked(move |_| {
        if let Some(filter) = input.upgrade() {
            filter.set_text("");
            filter.grab_focus();
        }
    });
    let input = filter.downgrade();
    let manual = manual.downgrade();
    toggle.connect_toggled(move |toggle| {
        let Some(content) = content.upgrade() else { return };
        let active = toggle.is_active();
        content.set_visible(active);
        toggle.set_label(if active { "Hide" } else { "Browse" });
        if !active || requested.replace(true) {
            return;
        }
        let target = content.downgrade();
        let input = input.clone();
        let manual = manual.clone();
        start(Job::guide(), move |reply| {
            let (Some(content), Some(input), Some(manual)) =
                (target.upgrade(), input.upgrade(), manual.upgrade()) else { return };
            clear(&content);
            if !reply.ok {
                content.append(&label(
                    "Quick reference is unavailable. Check that the Nautical assistant is installed and up to date, then reopen the app.",
                    "muted",
                ));
            } else if let Some(topics) = data::parse(&reply.data) {
                browse(&content, &input, &manual, topics);
            } else {
                content.append(&label(
                    "This guide format is unsupported. Update the app and assistant together. The manual tools are separate.",
                    "muted",
                ));
            }
        });
    });
    let open = toggle.clone();
    filter.connect_activate(move |_| open.set_active(true));
    filter.connect_changed(move |input| {
        let query = input.text();
        reset.set_sensitive(!query.is_empty());
        if !query.trim().is_empty() {
            toggle.set_active(true);
        }
    });
    section
}

fn browse(content: &gtk::Box, filter: &gtk::Entry, manual: &gtk::Entry, topics: Vec<Topic>) {
    let nav = row(8);
    let pick = gtk::DropDown::from_strings(&[]);
    pick.update_property(&[gtk::accessible::Property::Label(
        "Matching quick reference topics",
    )]);
    pick.set_hexpand(true);
    let previous = icon_button("go-previous-symbolic", "Previous topic");
    let next = icon_button("go-next-symbolic", "Next topic");
    let count = label("", "pill");
    count.set_wrap(false);
    count.set_valign(gtk::Align::Center);
    nav.append(&pick);
    nav.append(&previous);
    nav.append(&count);
    nav.append(&next);
    content.append(&nav);
    let details = column(8);
    content.append(&details);
    let empty = row(8);
    let hint = label(
        "No topic matches all those words. Try a single term such as “pacman”.",
        "muted",
    );
    hint.set_hexpand(true);
    empty.append(&hint);
    let manuals = button("Manual search", "");
    manuals.set_tooltip_text(Some("Focus the separate local search field"));
    let target = manual.downgrade();
    manuals.connect_clicked(move |_| {
        if let Some(field) = target.upgrade() {
            field.grab_focus();
        }
    });
    empty.append(&manuals);
    content.append(&empty);

    let reader = Rc::new(Browser {
        topics,
        visible: RefCell::default(),
        replacing: Cell::new(false),
        nav,
        pick: pick.clone(),
        previous: previous.clone(),
        next: next.clone(),
        count,
        details,
        empty,
    });
    let observer = Rc::downgrade(&reader);
    pick.connect_selected_notify(move |_| {
        if let Some(reader) = observer.upgrade()
            && !reader.replacing.get()
        {
            reader.show();
        }
    });
    for (control, step) in [(previous, -1), (next, 1)] {
        let pick = pick.downgrade();
        control.connect_clicked(move |_| {
            if let Some(pick) = pick.upgrade() {
                pick.set_selected(pick.selected().saturating_add_signed(step));
            }
        });
    }
    // The user can keep typing during the one asynchronous catalog read.
    reader.filter(&filter.text());
    filter.connect_activate(move |_| {
        if pick.is_mapped() {
            pick.grab_focus();
        }
    });
    filter.connect_changed(move |input| reader.filter(&input.text()));
}

struct Browser {
    topics: Vec<Topic>,
    visible: RefCell<Vec<usize>>,
    replacing: Cell<bool>,
    nav: gtk::Box,
    pick: gtk::DropDown,
    previous: gtk::Button,
    next: gtk::Button,
    count: gtk::Label,
    details: gtk::Box,
    empty: gtk::Box,
}

const TITLE_LIMIT: usize = 30;

impl Browser {
    fn filter(&self, query: &str) {
        let current = self
            .visible
            .borrow()
            .get(self.pick.selected() as usize)
            .copied();
        let matches = data::matches(&self.topics, query);
        let position = current
            .filter(|_| query.trim().is_empty())
            .and_then(|old| matches.iter().position(|i| *i == old))
            .unwrap_or(0);
        let titles: Vec<_> = matches
            .iter()
            .map(|&i| {
                let full = &self.topics[i].title;
                if full.chars().count() > TITLE_LIMIT {
                    format!("{}…", full.chars().take(TITLE_LIMIT).collect::<String>())
                } else {
                    full.clone()
                }
            })
            .collect();
        let names: Vec<_> = titles.iter().map(String::as_str).collect();
        self.replacing.set(true);
        self.visible.replace(matches);
        self.pick.set_model(Some(&gtk::StringList::new(&names)));
        if !names.is_empty() {
            self.pick.set_selected(position as u32);
        }
        self.replacing.set(false);
        self.show();
    }

    fn show(&self) {
        clear(&self.details);
        let visible = self.visible.borrow();
        let position = self.pick.selected() as usize;
        let found = visible.get(position);
        self.nav.set_visible(found.is_some());
        self.details.set_visible(found.is_some());
        self.empty.set_visible(found.is_none());
        let Some(&index) = found else {
            return;
        };
        let topic = &self.topics[index];
        self.previous.set_sensitive(position > 0);
        self.next.set_sensitive(position + 1 < visible.len());
        self.count
            .set_text(&format!("{} of {}", position + 1, visible.len()));
        // Long titles must not force a wider window. Preserve the full title here.
        if topic.title.chars().count() > TITLE_LIMIT {
            self.details.append(&label(&topic.title, "suggestion-text"));
        }
        let append = |text: &str, code: bool| {
            if !text.is_empty() {
                let body = label(text, if code { "mono" } else { "" });
                if code {
                    body.add_css_class("report");
                }
                body.set_selectable(true);
                self.details.append(&body);
            }
        };
        if let Some((before, code, after)) = data::example(&topic.body) {
            append(before, false);
            append(code, true);
            append(after, false);
        } else {
            append(&topic.body, false);
        }
        let source = label(
            &format!("{}  ·  Source  ·  {}", topic.id, topic.source),
            "footnote",
        );
        source.set_selectable(true);
        self.details.append(&source);
    }
}
