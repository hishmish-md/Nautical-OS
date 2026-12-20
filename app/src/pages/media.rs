//! Static, selectable terminal examples. The desktop never invokes the media
//! helper, opens an administrator session or mounts a device.
use super::tools::installed;
use crate::widgets::*;
use gtk::{Align, prelude::*};

const LIST: &str = "nautical-media list --media /mnt/complete";

#[derive(Clone, Copy)]
struct Example {
    title: &'static str,
    role: &'static str,
    detail: &'static str,
}

impl Example {
    fn command(self) -> String {
        format!("nautical-media add {} --media /mnt/complete", self.role)
    }
}

const CHOICES: [Example; 3] = [
    Example {
        title: "Light model",
        role: "light",
        detail: "A smaller model for lower VRAM use.",
    },
    Example {
        title: "Full model",
        role: "full",
        detail: "The larger model needs more VRAM. Check the listing for upstream Qwen.",
    },
    Example {
        title: "GPU runtime",
        role: "runtime",
        detail: "Add vLLM separately for Hugging Face models. Allow space for the archive and extracted files.",
    },
];

pub(super) fn guide() -> gtk::Expander {
    let expander = gtk::Expander::new(None);
    expander.add_css_class("media-guide");
    let caption = row(9);
    caption.append(&icon("media-optical-symbolic"));
    caption.append(&label("Legacy Complete ISO only", ""));
    expander.set_label_widget(Some(&caption));

    let content = column(10);
    content.set_margin_top(12);
    let unavailable = label(
        "The nautical-media utility is unavailable on this installation.",
        "error",
    );
    content.append(&unavailable);
    expander.connect_map(move |_| unavailable.set_visible(!installed("/usr/bin/nautical-media")));
    content.append(&label(concat!(
        "These examples run only in a terminal. Use the original Complete ISO already mounted read-only as ISO9660. ",
        "Replace /mnt/complete with its mount root. The Desktop ISO and extracted folders won’t work.",
    ), "muted"));
    content.append(&label(
        "1   List signed components and sizes",
        "suggestion-text",
    ));
    let listing = info(LIST);
    listing.add_css_class("mono");
    content.append(&listing);

    content.append(&label(
        "2   Preview one component in an administrator terminal",
        "suggestion-text",
    ));
    let details = row(12);
    let pick = gtk::DropDown::from_strings(&CHOICES.map(|c| c.title));
    pick.set_valign(Align::Center);
    pick.set_tooltip_text(Some("Change the example only"));
    let reason = label(CHOICES[0].detail, "muted");
    reason.set_hexpand(true);
    details.append(&pick);
    details.append(&reason);
    content.append(&details);
    let example = info(&CHOICES[0].command());
    example.add_css_class("mono");
    content.append(&example);
    pick.connect_selected_notify(move |item| {
        if let Some(choice) = CHOICES.get(item.selected() as usize) {
            reason.set_text(choice.detail);
            example.set_text(&choice.command());
        }
    });
    content.append(&label(
        concat!(
            "Check the destination and size. Allow at least 1 GiB of extra space. ",
            "Type the exact confirmation shown in the terminal only to install that component. ",
            "The helper verifies files before adding them.",
        ),
        "muted",
    ));
    content.append(&label(
        "3   Refresh Models and choose Check launch",
        "suggestion-text",
    ));
    content.append(&label(
        "Adding a component leaves preferences unchanged. Only Start model begins inference.",
        "muted",
    ));
    expander.set_child(Some(&content));
    expander
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn media_examples_match_the_installer() {
        assert_eq!(LIST, "nautical-media list --media /mnt/complete");
        assert_eq!(
            CHOICES.map(Example::command),
            [
                "nautical-media add light --media /mnt/complete",
                "nautical-media add full --media /mnt/complete",
                "nautical-media add runtime --media /mnt/complete",
            ]
        );
    }
}
