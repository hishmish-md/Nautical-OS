use crate::{Page, Ui, model_status::Install, visual, widgets::*};
use gtk::prelude::*;
use std::rc::Rc;

pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let welcome = column(18);
    margin(&welcome, 30, 28);
    let art = visual::banner(
        "Welcome aboard",
        "Your Nautical desktop is ready",
        ui.settings.borrow().dark,
        false,
    );
    welcome.append(&art);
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
        "Hold Alt+Shift+A to dictate a draft (or press Super+Shift+A anywhere in Hyprland). You review it before sending.",
        "muted",
    );
    text.set_hexpand(true);
    let start = action("go-next-symbolic", "Open assistant", "primary");
    ui.click(&start, |u| u.goto(Page::Chat));
    bottom.append(&text);
    bottom.append(&start);
    welcome.append(&bottom);
    scroller(&welcome)
}
