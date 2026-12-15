//! Explicit, read-only discovery. Selecting an item only fills the existing
//! indexing field. The separate Index manual button remains the sole writer.
use crate::{
    bridge::{Job, MANUAL_LIMIT, MANUAL_PAGE, Reply, Stop},
    state,
    widgets::*,
};
use gtk::{glib, prelude::*};
use serde_json::Value;
use std::{
    cell::{Cell, RefCell},
    collections::HashSet,
    rc::Rc,
};

struct Manual {
    tool: String,
    section: String,
    summary: String,
    indexed: bool,
}

struct Listing {
    total: usize,
    offset: usize,
    truncated: bool,
    entries: Vec<Manual>,
}

impl Listing {
    fn parse(data: &Value, offset: usize) -> Option<Self> {
        if data["schema"].as_u64()? != 1
            || data["offset"].as_u64()? != offset as u64
            || data["limit"].as_u64()? != MANUAL_PAGE as u64
            || offset > MANUAL_LIMIT
            || !offset.is_multiple_of(MANUAL_PAGE)
        {
            return None;
        }
        let total = usize::try_from(data["total"].as_u64()?).ok()?;
        let truncated = data["truncated"].as_bool()?;
        let rows = data["entries"].as_array()?;
        if total > MANUAL_LIMIT || rows.len() != total.saturating_sub(offset).min(MANUAL_PAGE) {
            return None;
        }
        let mut seen = HashSet::new();
        let mut entries = Vec::with_capacity(rows.len());
        for row in rows {
            let tool = row["tool"].as_str()?;
            let section = row["section"].as_str()?;
            let summary = row["summary"].as_str()?;
            if !state::is_project(tool)
                || tool.starts_with('-')
                || tool.bytes().any(|c| c.is_ascii_uppercase())
                || !seen.insert(tool)
                || !matches!(section, "1" | "8" | "5" | "7")
                || summary.len() > 220
                || summary.chars().any(|c| {
                    c.is_control()
                        || matches!(c,
                            '\u{061c}' | '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' |
                            '\u{2060}'..='\u{206f}' | '\u{feff}'
                        )
                })
            {
                return None;
            }
            entries.push(Manual {
                tool: tool.into(),
                section: section.into(),
                summary: summary.into(),
                indexed: row["indexed"].as_bool()?,
            });
        }
        Some(Self {
            total,
            offset,
            truncated,
            entries,
        })
    }

    fn previous(&self) -> Option<usize> {
        // The user might have installed or removed packages since the last click.
        let last = self.total.checked_sub(1)? / MANUAL_PAGE * MANUAL_PAGE;
        self.offset
            .checked_sub(MANUAL_PAGE)
            .map(|offset| offset.min(last))
    }

    fn next(&self) -> Option<usize> {
        let offset = self.offset + MANUAL_PAGE;
        (offset < self.total).then_some(offset)
    }

    fn summary(&self, browse: bool) -> String {
        if browse && self.total == 0 {
            "No installed manuals found in sections 1, 5, 7 or 8.".into()
        } else if self.total == 0 {
            "No matches. Try another word or leave the search blank to browse.".into()
        } else if self.entries.is_empty() {
            "The list changed. Choose Find to start again.".into()
        } else {
            format!(
                "{}–{} of {} matches",
                self.offset + 1,
                self.offset + self.entries.len(),
                self.total
            )
        }
    }
}

struct Finder {
    section: glib::WeakRef<gtk::Expander>,
    tool: glib::WeakRef<gtk::Entry>,
    index_status: glib::WeakRef<gtk::Label>,
    query: gtk::Entry,
    find: gtk::Button,
    status: gtk::Box,
    spinner: gtk::Spinner,
    message: gtk::Label,
    previous: gtk::Button,
    next: gtk::Button,
    partial: gtk::Label,
    results: gtk::Box,
    scroll: gtk::ScrolledWindow,
    earlier: Cell<Option<usize>>,
    later: Cell<Option<usize>>,
    running: RefCell<Option<Stop>>,
}

impl Finder {
    fn reset(&self) {
        self.earlier.set(None);
        self.later.set(None);
        self.previous.set_visible(false);
        self.next.set_visible(false);
        self.status.set_visible(false);
        self.partial.set_visible(false);
        self.scroll.set_visible(false);
        clear(&self.results);
    }

    fn show(&self, text: &str, error: bool) {
        if error {
            self.message.add_css_class("error");
        } else {
            self.message.remove_css_class("error");
        }
        self.message.set_text(text);
        self.status.set_visible(true);
    }

    fn cancel(&self) {
        if let Some(job) = self.running.borrow().as_ref() {
            job.cancel();
            self.find.set_sensitive(false);
            self.show("Cancelling…", false);
        }
    }

    fn request(self: &Rc<Self>, offset: usize) {
        if self.running.borrow().is_some()
            || !self
                .section
                .upgrade()
                .is_some_and(|s| s.is_expanded() && s.is_mapped())
        {
            return;
        }
        self.reset();
        let job = match Job::docs_discover(self.query.text().trim(), offset) {
            Ok(job) => job,
            Err(reason) => {
                self.show(reason, true);
                return;
            }
        };
        self.query.set_sensitive(false);
        self.find.set_label("Cancel");
        self.find.grab_focus();
        self.spinner.set_visible(true);
        self.spinner.start();
        self.show("Looking through installed manuals…", false);
        let weak = Rc::downgrade(self);
        let token = start(job, move |reply| {
            if let Some(view) = weak.upgrade() {
                view.complete(reply, offset);
            }
        });
        self.running.replace(Some(token));
    }

    fn complete(self: &Rc<Self>, reply: Reply, offset: usize) {
        self.spinner.stop();
        self.spinner.set_visible(false);
        self.query.set_sensitive(true);
        self.find.set_label("Find");
        self.find.set_sensitive(true);
        if self.running.take().is_none_or(|job| job.cancelled()) {
            self.show("Search cancelled.", false);
            return;
        }
        if !reply.ok {
            self.show(match reply.message.as_str() {
                "Local manual discovery requires documentation search and reading" =>
                    "The local policy must allow documentation search and reading to find manuals.",
                "The request timed out. Check its status before retrying." =>
                    "The search timed out. Try again when the system is less busy.",
                _ => "Manual discovery is unavailable. Check the assistant version or enter a tool name above.",
            }, true);
            return;
        }
        let Some(listing) = Listing::parse(&reply.data, offset) else {
            self.show(
                "Unexpected manual list. Check that the app and assistant are up to date.",
                true,
            );
            return;
        };
        self.show(&listing.summary(self.query.text().trim().is_empty()), false);
        self.partial.set_visible(listing.truncated);
        self.earlier.set(listing.previous());
        self.later.set(listing.next());
        let paged = self.earlier.get().is_some() || self.later.get().is_some();
        self.previous.set_visible(paged);
        self.previous.set_sensitive(self.earlier.get().is_some());
        self.next.set_visible(paged);
        self.next.set_sensitive(self.later.get().is_some());
        for entry in listing.entries {
            self.add(entry);
        }
        self.scroll
            .set_visible(self.results.first_child().is_some());
        self.scroll.vadjustment().set_value(0.);
    }

    fn add(self: &Rc<Self>, manual: Manual) {
        let line = row(12);
        line.add_css_class("report");
        let text = column(3);
        text.set_hexpand(true);
        let heading = row(8);
        let name = label(
            &format!("{}({})", manual.tool, manual.section),
            "suggestion-text",
        );
        name.set_selectable(true);
        heading.append(&name);
        if manual.indexed {
            heading.append(&label("Indexed", "pill"));
        }
        text.append(&heading);
        if !manual.summary.is_empty() {
            let summary = label(&manual.summary, "muted");
            summary.set_selectable(true);
            text.append(&summary);
        }
        line.append(&text);
        let use_tool = button("Use", "");
        use_tool.set_tooltip_text(Some(&format!("Fill the tool field with {}", manual.tool)));
        let weak = Rc::downgrade(self);
        use_tool.connect_clicked(move |_| {
            let Some(view) = weak.upgrade() else { return };
            let Some(field) = view.tool.upgrade() else {
                return;
            };
            if !field.is_sensitive() {
                view.show("Wait for the current indexing task to finish.", false);
                return;
            }
            field.set_text(&manual.tool);
            if let Some(status) = view.index_status.upgrade() {
                status.set_visible(false);
            }
            if let Some(section) = view.section.upgrade() {
                section.set_expanded(false);
            }
            field.grab_focus();
            field.set_position(-1);
        });
        line.append(&use_tool);
        self.results.append(&line);
    }
}

pub(super) fn panel(tool: &gtk::Entry, index_status: &gtk::Label) -> gtk::Expander {
    let section = gtk::Expander::new(None);
    section.add_css_class("media-guide");
    let caption = row(9);
    caption.append(&icon("system-search-symbolic"));
    caption.append(&label("Find installed manuals", "suggestion-text"));
    section.set_label_widget(Some(&caption));
    let content = column(8);
    content.set_margin_top(10);
    content.append(&label(
        "Search by purpose or leave blank to browse. Choose Use to fill the tool name above without indexing.",
        "muted",
    ));
    let form = row(8);
    let query = entry("Name or purpose, e.g. compress");
    let find = button("Find", "");
    form.append(&query);
    form.append(&find);
    content.append(&form);

    let status = row(8);
    let spinner = gtk::Spinner::new();
    let message = label("", "muted");
    message.set_hexpand(true);
    let previous = button("Previous", "");
    let next = button("Next", "");
    status.append(&spinner);
    status.append(&message);
    status.append(&previous);
    status.append(&next);
    content.append(&status);
    let partial = label(
        "Scan incomplete. Some installed manuals may be missing.",
        "muted",
    );
    content.append(&partial);
    let results = column(6);
    let scroll = scroller(&results);
    scroll.set_vexpand(false);
    scroll.set_max_content_height(238);
    scroll.set_propagate_natural_height(true);
    content.append(&scroll);
    section.set_child(Some(&content));

    let finder = Rc::new(Finder {
        section: section.downgrade(),
        tool: tool.downgrade(),
        index_status: index_status.downgrade(),
        query: query.clone(),
        find: find.clone(),
        status,
        spinner,
        message,
        previous: previous.clone(),
        next: next.clone(),
        partial,
        results,
        scroll,
        earlier: Cell::new(None),
        later: Cell::new(None),
        running: RefCell::default(),
    });
    finder.reset();
    let view = Rc::downgrade(&finder);
    find.connect_clicked(move |_| {
        if let Some(view) = view.upgrade() {
            if view.running.borrow().is_some() {
                view.cancel();
            } else {
                view.request(0);
            }
        }
    });
    let view = Rc::downgrade(&finder);
    query.connect_activate(move |_| {
        if let Some(view) = view.upgrade() {
            view.request(0);
        }
    });
    let view = Rc::downgrade(&finder);
    query.connect_changed(move |_| {
        if let Some(view) = view.upgrade() {
            view.cancel();
            view.reset();
        }
    });
    for (control, forward) in [(previous, false), (next, true)] {
        let view = Rc::downgrade(&finder);
        control.connect_clicked(move |_| {
            let Some(view) = view.upgrade() else { return };
            let offset = if forward {
                view.later.get()
            } else {
                view.earlier.get()
            };
            if let Some(offset) = offset {
                view.request(offset);
            }
        });
    }
    content.connect_unmap(move |_| finder.cancel());
    section
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn page(total: usize, offset: usize) -> Value {
        let entries = (offset..total).take(MANUAL_PAGE).map(|n| json!({
            "tool":format!("tool-{n}"), "section":(["1","8","5","7"][n % 4]),
            "summary":if n==0 { "" } else { "Read <command> & display details" }, "indexed":n==1
        })).collect::<Vec<_>>();
        json!({"schema":1,"total":total,"offset":offset,"limit":8,"truncated":false,"entries":entries})
    }

    #[test]
    fn pages_are_bounded_and_index_status_is_only_a_hint() {
        let first = Listing::parse(&page(17, 0), 0).unwrap();
        assert_eq!(first.previous(), None);
        assert_eq!(first.next(), Some(8));
        assert_eq!(first.summary(false), "1–8 of 17 matches");
        assert!(first.entries[0].summary.is_empty());
        assert!(first.entries[1].indexed);
        assert_eq!(first.entries[2].summary, "Read <command> & display details");
        let middle = Listing::parse(&page(17, 8), 8).unwrap();
        assert_eq!(middle.previous(), Some(0));
        assert_eq!(middle.next(), Some(16));
        let last = Listing::parse(&page(17, 16), 16).unwrap();
        assert_eq!(last.previous(), Some(8));
        assert_eq!(last.next(), None);
        assert_eq!(last.entries.len(), 1);
        assert_eq!(Listing::parse(&page(8, 0), 0).unwrap().next(), None);
    }

    #[test]
    fn empty_truncated_and_changed_lists_do_not_offer_stale_rows() {
        let mut data = page(0, 0);
        data["truncated"] = json!(true);
        let empty = Listing::parse(&data, 0).unwrap();
        assert!(empty.truncated);
        assert_ne!(empty.summary(true), empty.summary(false));
        assert!(empty.next().is_none() && empty.previous().is_none());
        let changed = Listing::parse(&page(2, 24), 24).unwrap();
        assert_eq!(changed.previous(), Some(0));
        assert_eq!(changed.next(), None);
        assert!(changed.entries.is_empty());
    }

    #[test]
    fn inconsistent_pages_never_produce_a_selection() {
        for (key, bad) in [
            ("schema", json!(2)),
            ("limit", json!(9)),
            ("total", json!(12_001)),
            ("total", json!(-1)),
            ("offset", json!(8)),
            ("truncated", json!(0)),
            ("entries", json!([])),
            ("entries", json!([{}])),
        ] {
            let mut data = page(2, 0);
            data[key] = bad;
            assert!(Listing::parse(&data, 0).is_none());
        }
        let mut oversized = page(9, 0);
        let extra = oversized["entries"][0].clone();
        oversized["entries"].as_array_mut().unwrap().push(extra);
        assert!(Listing::parse(&oversized, 0).is_none());
        assert!(Listing::parse(&page(9, 8), 0).is_none());
        assert!(Listing::parse(&page(1, 9), 9).is_none());
    }

    #[test]
    fn validate_every_tool_section_and_plain_description() {
        for (key, bad) in [
            ("tool", json!("--option")),
            ("tool", json!("bad/name")),
            ("tool", json!("a".repeat(65))),
            ("tool", json!("tool-1")),
            ("tool", json!("..")),
            ("section", json!(1)),
            ("section", json!("3")),
            ("summary", json!("x".repeat(221))),
            ("summary", json!("bad\ntext")),
            ("summary", json!("a\u{202e}b")),
            ("summary", json!("\u{1b}[31m")),
            ("indexed", json!("true")),
        ] {
            let mut data = page(2, 0);
            data["entries"][0][key] = bad;
            assert!(Listing::parse(&data, 0).is_none());
        }
    }
}
