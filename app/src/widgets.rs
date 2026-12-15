use crate::bridge::{Job, Reply, Stop};
use gtk::{Align, Orientation, gio, glib, prelude::*};

pub fn row(gap: i32) -> gtk::Box {
    gtk::Box::new(Orientation::Horizontal, gap)
}
pub fn column(gap: i32) -> gtk::Box {
    gtk::Box::new(Orientation::Vertical, gap)
}

pub fn margin(w: &impl IsA<gtk::Widget>, x: i32, y: i32) {
    w.set_margin_start(x);
    w.set_margin_end(x);
    w.set_margin_top(y);
    w.set_margin_bottom(y);
}

pub fn clear(b: &gtk::Box) {
    while let Some(child) = b.first_child() {
        b.remove(&child);
    }
}

pub fn label(text: &str, style: &str) -> gtk::Label {
    let label = gtk::Label::builder()
        .label(text)
        .xalign(0.)
        .wrap(true)
        .wrap_mode(gtk::pango::WrapMode::WordChar)
        .build();
    if !style.is_empty() {
        label.add_css_class(style);
    }
    label
}

pub fn guide_prose(raw: &str) -> gtk::Label {
    let (text, spans) = crate::reference::inline(raw).unwrap_or_else(|| (raw.to_owned(), vec![]));
    let body = label(&text, "");
    body.set_selectable(true);
    let attrs = gtk::pango::AttrList::new();
    attrs.insert(gtk::pango::AttrInt::new_insert_hyphens(false));
    for span in spans {
        let mut font = gtk::pango::AttrString::new_family("monospace");
        font.set_start_index(span.start);
        font.set_end_index(span.end);
        attrs.insert(font);
    }
    body.set_attributes(Some(&attrs));
    body
}

pub fn one_line(text: &str, style: &str) -> gtk::Label {
    let l = label(text, style);
    l.set_wrap(false);
    l.set_ellipsize(gtk::pango::EllipsizeMode::End);
    l
}

pub fn icon(name: &str) -> gtk::Image {
    let i = gtk::Image::from_icon_name(name);
    i.set_pixel_size(17);
    i
}
pub fn button(text: &str, style: &str) -> gtk::Button {
    let button = gtk::Button::with_label(text);
    button.set_valign(Align::Center);
    if !style.is_empty() {
        button.add_css_class(style);
    }
    button
}
pub fn icon_button(name: &str, tip: &str) -> gtk::Button {
    let b = gtk::Button::builder()
        .icon_name(name)
        .tooltip_text(tip)
        .valign(Align::Center)
        .build();
    b.add_css_class("icon-button");
    b.add_css_class("flat");
    b
}
pub fn action(name: &str, text: &str, style: &str) -> gtk::Button {
    let b = gtk::Button::new();
    let r = row(9);
    r.append(&icon(name));
    r.append(&gtk::Label::new(Some(text)));
    r.set_halign(Align::Center);
    b.set_child(Some(&r));
    b.set_valign(Align::Center);
    if !style.is_empty() {
        b.add_css_class(style);
    }
    b
}
pub fn entry(hint: &str) -> gtk::Entry {
    gtk::Entry::builder()
        .hexpand(true)
        .placeholder_text(hint)
        .build()
}
pub fn scroller(w: &impl IsA<gtk::Widget>) -> gtk::ScrolledWindow {
    gtk::ScrolledWindow::builder()
        .hscrollbar_policy(gtk::PolicyType::Never)
        .vscrollbar_policy(gtk::PolicyType::Automatic)
        .child(w)
        .vexpand(true)
        .hexpand(true)
        .build()
}
pub fn card() -> gtk::Box {
    let b = column(13);
    b.add_css_class("card");
    b
}
pub fn title(text: &str, detail: &str) -> gtk::Box {
    let b = column(5);
    b.append(&label(text, "heading"));
    if !detail.is_empty() {
        b.append(&label(detail, "muted"));
    }
    b.set_hexpand(true);
    b
}
pub fn page(head: &str, description: &str) -> (gtk::ScrolledWindow, gtk::Box) {
    page_with_action(head, description, None)
}
pub fn page_with_action(
    head: &str,
    description: &str,
    action: Option<&gtk::Button>,
) -> (gtk::ScrolledWindow, gtk::Box) {
    let outer = column(0);
    let inner = column(18);
    let title = title(head, description);
    title.first_child().unwrap().add_css_class("page-title");
    let header = if let Some(button) = action {
        let header = row(12);
        header.append(&title);
        header.append(button);
        header
    } else {
        title
    };
    header.set_margin_bottom(5);
    inner.append(&header);
    margin(&inner, 30, 28);
    outer.append(&inner);
    (scroller(&outer), inner)
}
pub fn toggle(text: &str, sub: &str, active: bool) -> (gtk::Box, gtk::Switch) {
    let line = row(22);
    let words = title(text, sub);
    words.first_child().unwrap().add_css_class("switch-title");
    line.append(&words);
    let check = gtk::Switch::builder()
        .active(active)
        .valign(Align::Center)
        .tooltip_text(text)
        .build();
    line.append(&check);
    (line, check)
}
pub fn info(text: &str) -> gtk::Label {
    let field = label(text, "report");
    field.set_selectable(true);
    field.set_visible(!text.is_empty());
    field
}
pub fn report(field: &gtk::Label, reply: &Reply) {
    let text = if reply.ok && reply.message.trim().is_empty() {
        "Done."
    } else {
        reply.message.trim()
    };
    field.set_text(text);
    field.set_visible(true);
    if reply.ok {
        field.remove_css_class("error");
    } else {
        field.add_css_class("error");
    }
}

pub fn start(job: Job, done: impl FnOnce(Reply) + 'static) -> Stop {
    let stop = Stop::default();
    let copy = stop.clone();
    glib::spawn_future_local(async move {
        let result = gio::spawn_blocking(move || job.run(copy))
            .await
            .unwrap_or_else(|_| Reply::error("The local worker stopped. Try again."));
        done(result);
    });
    stop
}

pub fn wait(
    controls: &impl IsA<gtk::Widget>,
    status: &gtk::Label,
    text: &str,
    job: Job,
    done: impl FnOnce(Reply) + 'static,
) {
    let controls = controls.as_ref().downgrade();
    if let Some(w) = controls.upgrade() {
        w.set_sensitive(false);
    }
    let result = status.downgrade();
    status.set_visible(true);
    status.set_text(text);
    status.remove_css_class("error");
    start(job, move |reply| {
        if let Some(w) = controls.upgrade() {
            w.set_sensitive(true);
        }
        if let Some(w) = result.upgrade() {
            report(&w, &reply);
        }
        done(reply);
    });
}

pub fn confirm(
    window: &gtk::ApplicationWindow,
    heading: &str,
    detail: &str,
    accept: &str,
    yes: impl FnOnce() + 'static,
) {
    let dialog = gtk::AlertDialog::builder()
        .message(heading)
        .detail(detail)
        .buttons(["Cancel", accept])
        .cancel_button(0)
        .default_button(0)
        .modal(true)
        .build();
    let owner = window.clone();
    glib::spawn_future_local(async move {
        if let Ok(1) = dialog.choose_future(Some(&owner)).await {
            yes();
        }
    });
}

pub fn chooser(window: &gtk::ApplicationWindow, target: &gtk::Entry, dir: bool) {
    let dialog = gtk::FileDialog::builder()
        .title(if dir {
            "Select a model directory"
        } else {
            "Select a local file"
        })
        .build();
    let owner = window.clone();
    let field = target.downgrade();
    glib::spawn_future_local(async move {
        let result = if dir {
            dialog.select_folder_future(Some(&owner)).await
        } else {
            dialog.open_future(Some(&owner)).await
        };
        if let (Ok(file), Some(field)) = (result, field.upgrade())
            && let Some(path) = file.path().and_then(|p| p.to_str().map(str::to_owned))
        {
            field.set_text(&path);
        }
    });
}
