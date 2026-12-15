//! One local read, followed by in-memory filtering and navigation only.
mod data;

use crate::{bridge::Job, widgets::*};
use data::Topic;
use gtk::prelude::*;
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

pub(super) fn panel() -> gtk::Expander {
    let section = gtk::Expander::new(None);
    section.add_css_class("media-guide");
    let caption = row(9);
    caption.append(&icon("help-browser-symbolic"));
    caption.append(&label("Quick reference", "suggestion-text"));
    caption.append(&label("Offline", "pill"));
    section.set_label_widget(Some(&caption));
    let content = column(10);
    content.set_margin_top(12);
    content.append(&label("Opening built-in topics…", "muted"));
    section.set_child(Some(&content));

    let requested = Cell::new(false);
    let content = content.downgrade();
    section.connect_expanded_notify(move |section| {
        if !section.is_expanded() || requested.replace(true) {
            return;
        }
        let target = content.clone();
        start(Job::guide(), move |reply| {
            let Some(content) = target.upgrade() else { return };
            clear(&content);
            if !reply.ok {
                content.append(&label(
                    "Quick reference is unavailable. Check that the Nautical assistant is installed and up to date, then reopen the app.",
                    "muted",
                ));
            } else if let Some(topics) = data::parse(&reply.data) {
                browse(&content, topics);
            } else {
                content.append(&label(
                    "This guide format is unsupported. Update the app and assistant together. The manual tools are separate.",
                    "muted",
                ));
            }
        });
    });
    section
}

fn browse(content: &gtk::Box, topics: Vec<Topic>) {
    let filters = row(8);
    let filter = entry("Filter topics by word or phrase");
    filter.set_max_length(120);
    let reset = button("Clear", "");
    reset.set_sensitive(false);
    filters.append(&filter);
    filters.append(&reset);
    content.append(&filters);

    let nav = row(8);
    let pick = gtk::DropDown::from_strings(&[]);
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
    let input = filter.downgrade();
    reset.connect_clicked(move |_| {
        if let Some(filter) = input.upgrade() {
            filter.set_text("");
            filter.grab_focus();
        }
    });
    reader.filter("");
    filter.connect_activate(move |_| {
        if pick.is_mapped() {
            pick.grab_focus();
        }
    });
    filter.connect_changed(move |input| {
        let query = input.text();
        reset.set_sensitive(!query.is_empty());
        reader.filter(&query);
    });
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
}

const TITLE_LIMIT: usize = 40;

impl Browser {
    fn filter(&self, query: &str) {
        let current = self
            .visible
            .borrow()
            .get(self.pick.selected() as usize)
            .copied();
        let matches = data::matches(&self.topics, query);
        let position = current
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
        let Some(&index) = visible.get(position) else {
            self.nav.set_visible(false);
            self.details.append(&label(
                "No matching topics. Try one word or clear the filter.",
                "muted",
            ));
            return;
        };
        let topic = &self.topics[index];
        self.nav.set_visible(true);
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
        let source = label(&format!("Source  ·  {}", topic.source), "footnote");
        source.set_selectable(true);
        self.details.append(&source);
    }
}
