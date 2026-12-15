use crate::{Page, Ui, visual, widgets::*};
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
    let actions = card();
    actions.append(&title(
        "Make it yours",
        "All three steps are optional. You can revisit this guide from the sidebar.",
    ));
    for (page, name, detail) in [
        (
            Page::Models,
            "Choose a local model",
            "Start Light, Full or a custom model, or leave inference off.",
        ),
        (
            Page::Settings,
            "Personalize your assistant",
            "Set the name, tone, master prompt, privacy and voice options.",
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
        "Hold Ctrl+Space to dictate a draft. You review it before sending.",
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
