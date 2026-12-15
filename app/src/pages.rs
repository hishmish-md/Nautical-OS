use crate::{Page, Ui};
use gtk::glib;
use std::rc::Rc;

mod check;
mod diagnostics;
mod docs;
mod folder;
mod inventory;
mod media;
mod memory;
mod models;
mod settings;
mod tools;
mod updates;
mod welcome;

pub fn build(ui: &Rc<Ui>, p: Page) -> gtk::ScrolledWindow {
    match p {
        Page::Diagnostics => diagnostics::build(ui),
        Page::Tools => tools::build(ui),
        Page::Models => models::build(ui),
        Page::Memory => memory::build(ui),
        Page::Docs => docs::build(ui),
        Page::Settings => settings::build(ui),
        Page::Welcome => welcome::build(ui),
        Page::Chat => unreachable!(),
    }
}

fn date(value: &serde_json::Value) -> String {
    value
        .as_i64()
        .and_then(|t| glib::DateTime::from_unix_local(t).ok())
        .and_then(|d| d.format("%d %b %Y, %H:%M").ok())
        .map(|v| v.to_string())
        .unwrap_or_else(|| "—".into())
}
fn value<'a>(v: &'a serde_json::Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or("—")
}
