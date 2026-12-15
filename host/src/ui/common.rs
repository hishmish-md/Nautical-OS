use super::Host;
use crate::commands::Link;
use gtk::{Align, Orientation, prelude::*};
use std::rc::Rc;
pub fn row(gap: i32) -> gtk::Box {
    gtk::Box::new(Orientation::Horizontal, gap)
}
pub fn column(gap: i32) -> gtk::Box {
    gtk::Box::new(Orientation::Vertical, gap)
}
pub fn clear(layout: &gtk::Box) {
    while let Some(child) = layout.first_child() {
        layout.remove(&child);
    }
}
pub fn label(text: &str, class: &str) -> gtk::Label {
    let l = gtk::Label::builder()
        .label(text)
        .xalign(0.)
        .wrap(true)
        .wrap_mode(gtk::pango::WrapMode::WordChar)
        .build();
    if !class.is_empty() {
        l.add_css_class(class);
    }
    l
}
pub fn icon(name: &str, class: &str) -> gtk::Image {
    let i = gtk::Image::from_icon_name(name);
    i.set_pixel_size(17);
    i.set_valign(Align::Center);
    if !class.is_empty() {
        i.add_css_class(class);
    }
    i
}
pub fn button(name: &str, class: &str) -> gtk::Button {
    let b = gtk::Button::with_label(name);
    b.set_valign(Align::Center);
    if !class.is_empty() {
        b.add_css_class(class);
    }
    b
}
pub fn action(image: &str, name: &str, class: &str) -> gtk::Button {
    let b = gtk::Button::new();
    b.set_valign(Align::Center);
    let item = row(8);
    item.append(&icon(image, ""));
    item.append(&gtk::Label::new(Some(name)));
    item.set_halign(Align::Center);
    b.set_child(Some(&item));
    if !class.is_empty() {
        b.add_css_class(class);
    }
    b
}
pub fn tile() -> gtk::Box {
    let tile = column(10);
    tile.add_css_class("tile");
    tile
}
pub fn heading(name: &str, sub: &str) -> gtk::Box {
    let layout = column(5);
    layout.set_hexpand(true);
    layout.append(&label(name, "heading"));
    if !sub.is_empty() {
        layout.append(&label(sub, "muted"));
    }
    layout
}
pub fn pill(text: &str, style: &str) -> gtk::Label {
    let badge = gtk::Label::new(Some(text));
    badge.set_valign(Align::Center);
    badge.add_css_class("pill");
    if !style.is_empty() {
        badge.add_css_class(style);
    }
    badge
}
pub fn stripe(text: &str) -> gtk::Label {
    let l = label(text, "muted");
    l.add_css_class("stripe");
    l
}
pub fn pair(a: &impl IsA<gtk::Widget>, b: &impl IsA<gtk::Widget>) -> gtk::Box {
    let layout = row(12);
    layout.set_homogeneous(true);
    layout.append(a);
    layout.append(b);
    layout
}
pub fn launch(host: &Rc<Host>, link: Link, title: &str, style: &str) -> gtk::Button {
    let b = button(title, style);
    if !link.available() {
        b.set_sensitive(false);
        b.set_tooltip_text(Some("The corresponding Nautical package is unavailable."));
    }
    host.connect(&b, move |h| h.open(link));
    b
}
pub fn page_title(name: &str, detail: &str, action: Option<&gtk::Button>) -> gtk::Box {
    let header = row(16);
    let words = column(6);
    words.set_hexpand(true);
    words.append(&label(name, "title"));
    words.append(&label(detail, "muted"));
    header.append(&words);
    if let Some(b) = action {
        header.append(b);
    }
    header
}
pub fn expandable(text: &str, items: &gtk::Box) -> gtk::Expander {
    let expander = gtk::Expander::new(Some(text));
    expander.set_child(Some(items));
    expander
}
