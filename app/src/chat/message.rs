//! Replies are literal, selectable text. Fences affect layout only. Copy
//! actions share the original string and slice it only on an explicit click.
use crate::{Mode, Ui, widgets::*};
use gtk::{gdk, prelude::*};
use std::{borrow::Cow, fmt::Write, ops::Range, rc::Rc};

const MAX_SNIPPETS: usize = 16;

#[derive(Debug, PartialEq)]
enum Part<'a> {
    Plain(&'a str),
    Code {
        language: &'a str,
        body: Range<usize>,
    },
}

fn without_eol(text: &str) -> &str {
    text.strip_suffix("\r\n")
        .or_else(|| text.strip_suffix('\n'))
        .unwrap_or(text)
}

fn fence(line: &str) -> Option<(u8, usize, &str)> {
    let rest = line.trim_start_matches(' ');
    if line.len() - rest.len() > 3 {
        return None;
    }
    let marker = *rest.as_bytes().first()?;
    if !matches!(marker, b'`' | b'~') {
        return None;
    }
    let count = rest.bytes().take_while(|b| *b == marker).count();
    (count >= 3).then(|| {
        (
            marker,
            count,
            without_eol(&rest[count..]).trim_matches([' ', '\t']),
        )
    })
}

fn language(info: &str) -> &str {
    info.split_ascii_whitespace()
        .next()
        .filter(|tag| {
            tag.len() <= 24
                && tag
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"._+#-".contains(&b))
        })
        .unwrap_or("")
}

// One pass, even for an unmatched opening line. Extra blocks remain literal
// after the per-reply widget budget, so a large history stays inexpensive.
fn parts(text: &str) -> Vec<Part<'_>> {
    let mut parts = Vec::new();
    let mut lines = text.split_inclusive('\n');
    let (mut offset, mut start, mut snippets) = (0, 0, 0);
    while let Some(line) = lines.next() {
        let opening = offset;
        offset += line.len();
        let Some((mark, size, info)) = fence(line) else {
            continue;
        };
        if mark == b'`' && info.contains('`') {
            continue;
        }
        let from = offset;
        for line in lines.by_ref() {
            let end = offset;
            offset += line.len();
            if let Some((ch, n, "")) = fence(line)
                && mark == ch
                && n >= size
            {
                if opening > start {
                    parts.push(Part::Plain(&text[start..opening]));
                }
                // Preserve indentation, whitespace and internal line endings.
                // A single separator before the closing fence is structural.
                let to = from + without_eol(&text[from..end]).len();
                parts.push(Part::Code {
                    language: language(info),
                    body: from..to,
                });
                start = offset;
                snippets += 1;
                break;
            }
        }
        if snippets == MAX_SNIPPETS {
            break;
        }
    }
    if start < text.len() {
        parts.push(Part::Plain(&text[start..]));
    }
    parts
}

fn hidden(text: &str, offset: usize, c: char) -> bool {
    match c {
        '\t' | '\n' => false,
        '\r' if text.as_bytes().get(offset + 1) == Some(&b'\n') => false,
        '\u{061c}'
        | '\u{200b}'
        | '\u{200e}'
        | '\u{200f}'
        | '\u{2028}'..='\u{202e}'
        | '\u{2060}'..='\u{206f}'
        | '\u{feff}' => true,
        _ => c.is_control(),
    }
}

pub(super) fn has_controls(text: &str) -> bool {
    text.char_indices().any(|(i, ch)| hidden(text, i, ch))
}

// Never pass NULs to a GLib string or silently remove terminal controls.
fn visible(text: &str) -> Cow<'_, str> {
    let mut out = String::new();
    let mut start = 0;
    for (i, ch) in text.char_indices().filter(|(i, ch)| hidden(text, *i, *ch)) {
        out.push_str(&text[start..i]);
        let _ = write!(out, "⟦U+{:04X}⟧", ch as u32);
        start = i + ch.len_utf8();
    }
    if start == 0 {
        return Cow::Borrowed(text);
    }
    out.push_str(&text[start..]);
    Cow::Owned(out)
}

fn copy_button(
    ui: &Rc<Ui>,
    source: Rc<str>,
    range: Range<usize>,
    snippet: Option<usize>,
) -> gtk::Button {
    let caption = if snippet.is_some() {
        "Copy code"
    } else {
        "Copy answer"
    };
    let button = action("edit-copy-symbolic", caption, "copy-text");
    let text = &source[range.clone()];
    let blocked = has_controls(text);
    let hint = if blocked {
        "Copy disabled because this text contains hidden control characters."
    } else if text.is_empty() {
        "Nothing to copy."
    } else if snippet.is_some() {
        "Copy the entire snippet, including all parts. Clipboard history may keep it."
    } else {
        "Copy the entire answer, including code fences. Clipboard history may keep it."
    };
    button.set_tooltip_text(Some(hint));
    let name = snippet
        .map(|n| format!("Copy code block {n}"))
        .unwrap_or_else(|| caption.to_owned());
    button.update_property(&[
        gtk::accessible::Property::Label(&name),
        gtk::accessible::Property::Description(hint),
    ]);
    if blocked || text.is_empty() {
        button.set_sensitive(false);
        return button;
    }
    ui.click(&button, move |ui| {
        let content = gdk::ContentProvider::for_value(&source[range.clone()].to_value());
        let copied = ui.window.clipboard().set_content(Some(&content)).is_ok();
        ui.toast(if !copied {
            "Could not write to the clipboard."
        } else if snippet.is_some() {
            "Code copied. Review it before pasting in a terminal."
        } else {
            "Answer copied as plain text."
        });
    });
    button
}

pub(super) fn answer_copy(ui: &Rc<Ui>, source: &Rc<str>) -> gtk::Button {
    copy_button(ui, source.clone(), 0..source.len(), None)
}

// A single very long line can make even GtkTextView spend seconds wrapping
// a paragraph. Bound each layout and keep the unmodified original for Copy.
const PART_BYTES: usize = 2048;

fn page_ranges(text: &str) -> Vec<Range<usize>> {
    let mut ranges = Vec::new();
    let mut start = 0;
    while start < text.len() {
        let mut end = (start + PART_BYTES).min(text.len());
        while !text.is_char_boundary(end) {
            end -= 1;
        }
        if end < text.len() {
            if let Some(n) = text[start..end].rfind('\n')
                && n >= PART_BYTES / 2
            {
                end = start + n + 1;
            } else if text[start..end].ends_with('\r') && text.as_bytes()[end] == b'\n' {
                end -= 1;
            }
        }
        ranges.push(start..end);
        start = end;
    }
    ranges
}

// Avoid visual hyphens and programming ligatures that are absent in the
// source. GtkTextBuffer drops range tags when replacing a displayed part.
fn fill(buffer: &gtk::TextBuffer, text: &str) {
    buffer.set_text(text);
    buffer.apply_tag_by_name("literal", &buffer.start_iter(), &buffer.end_iter());
}

fn paged(text: String, buffer: gtk::TextBuffer, scroll: &gtk::ScrolledWindow) -> gtk::Widget {
    let ranges = page_ranges(&text);
    let panel = column(6);
    let controls = row(8);
    let previous = icon_button("go-previous-symbolic", "Previous part");
    let next = icon_button("go-next-symbolic", "Next part");
    let status = label("", "muted");
    status.set_hexpand(true);
    status.set_xalign(0.5);
    controls.append(&previous);
    controls.append(&status);
    controls.append(&next);
    panel.append(&controls);
    panel.append(scroll);

    let at = gtk::Adjustment::new(0., 0., (ranges.len() - 1) as f64, 1., 1., 0.);
    let position = at.clone();
    previous.connect_clicked(move |_| position.set_value(position.value() - 1.));
    let position = at.clone();
    next.connect_clicked(move |_| position.set_value(position.value() + 1.));
    let (prev, next) = (previous.downgrade(), next.downgrade());
    let adjustment = scroll.vadjustment();
    let refresh = move |at: &gtk::Adjustment| {
        let index = at.value() as usize;
        if let (Some(prev), Some(next)) = (prev.upgrade(), next.upgrade()) {
            prev.set_sensitive(index != 0);
            next.set_sensitive(index + 1 < ranges.len());
        }
        status.set_text(&format!("Part {} of {}", index + 1, ranges.len()));
        fill(&buffer, &text[ranges[index].clone()]);
        adjustment.set_value(0.);
    };
    refresh(&at);
    at.connect_value_changed(refresh);
    panel.upcast()
}

pub(super) fn text_view(ui: &Ui, raw: &str, code: bool, error: bool) -> gtk::Widget {
    let text = visible(raw);
    // Avoid an enormous Pango label for generated files and long listings.
    let paginate = text.len() > 65536 || text.lines().any(|line| line.len() > PART_BYTES);
    if paginate || text.len() > 8192 || text.lines().nth(if code { 30 } else { 120 }).is_some() {
        let view = gtk::TextView::builder()
            .editable(false)
            .accepts_tab(false)
            .monospace(code)
            .wrap_mode(gtk::WrapMode::WordChar)
            .build();
        let tag = gtk::TextTag::builder()
            .name("literal")
            .insert_hyphens(false)
            .build();
        if code {
            tag.set_font_features(Some("liga=0,calt=0"));
        }
        view.buffer().tag_table().add(&tag);
        view.add_css_class("long-answer");
        let scroll = gtk::ScrolledWindow::builder()
            .child(&view)
            .min_content_height(if ui.mode == Mode::Main { 280 } else { 162 })
            .hscrollbar_policy(gtk::PolicyType::Never)
            .vscrollbar_policy(gtk::PolicyType::Automatic)
            .build();
        if error {
            view.add_css_class("error");
        }
        if code {
            view.add_css_class("mono");
        }
        if paginate {
            return paged(text.into_owned(), view.buffer(), &scroll);
        }
        fill(&view.buffer(), &text);
        scroll.upcast()
    } else {
        let body = label(&text, if error { "error" } else { "" });
        body.set_selectable(true);
        let attributes = gtk::pango::AttrList::new();
        attributes.insert(gtk::pango::AttrInt::new_insert_hyphens(false));
        if code {
            body.add_css_class("mono");
            attributes.insert(gtk::pango::AttrFontFeatures::new("liga=0,calt=0"));
        }
        body.set_attributes(Some(&attributes));
        body.upcast()
    }
}

pub(super) fn render(ui: &Rc<Ui>, block: &gtk::Box, source: &Rc<str>, ok: bool, guide: bool) {
    let controls = has_controls(source);
    if controls {
        block.append(&label(
            "Hidden control characters are shown as ⟦U+…⟧. Copy is off for affected text.",
            "error",
        ));
    }
    if !ok {
        block.append(&text_view(ui, source, false, true));
        return;
    }

    let mut index = 0;
    let sections = parts(source);
    let count = sections.len();
    for (position, part) in sections.into_iter().enumerate() {
        match part {
            Part::Plain(text) => {
                // The card already supplies the gap around a fenced block.
                let mut prose = text;
                if position > 0 {
                    prose = prose
                        .strip_prefix("\r\n")
                        .or_else(|| prose.strip_prefix('\n'))
                        .unwrap_or(prose);
                }
                if position + 1 < count {
                    prose = without_eol(without_eol(prose));
                }
                if guide && !controls && source.len() <= 2048 && !prose.is_empty() {
                    block.append(&guide_prose(prose));
                } else if !prose.is_empty() {
                    block.append(&text_view(ui, prose, false, false));
                }
            }
            Part::Code { language, body } => {
                index += 1;
                let card = column(9);
                card.add_css_class("snippet");
                let header = row(8);
                let title = if language.is_empty() {
                    "Code".to_owned()
                } else {
                    format!("Code  ·  {language}")
                };
                let caption = one_line(&title, "author");
                caption.set_hexpand(true);
                header.append(&caption);
                header.append(&copy_button(ui, source.clone(), body.clone(), Some(index)));
                card.append(&header);
                if body.is_empty() {
                    card.append(&label("Empty code block", "muted"));
                } else {
                    card.append(&text_view(ui, &source[body], true, false));
                }
                block.append(&card);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn code(text: &str) -> Vec<(&str, &str)> {
        parts(text)
            .into_iter()
            .filter_map(|part| match part {
                Part::Code { language, body } => Some((language, &text[body])),
                Part::Plain(_) => None,
            })
            .collect()
    }

    #[test]
    fn copy_slices_keep_literal_text_and_strip_only_the_closing_separator() {
        let text = "Guide 🌊\r\n  ```sh notes\r\n\tprintf '<tag>&'  \r\n  echo café\r\n  ```\r\n\n~~~c++\n a();\n\n~~~";
        assert_eq!(
            code(text),
            [
                ("sh", "\tprintf '<tag>&'  \r\n  echo café"),
                ("c++", " a();\n"),
            ]
        );
        assert_eq!(parts(text)[0], Part::Plain("Guide 🌊\r\n"));
        assert!(matches!(visible(text), Cow::Borrowed(s) if s == text));
    }

    #[test]
    fn prose_links_and_unclosed_or_mismatched_fences_remain_literal() {
        for text in [
            "[Click](https://example.invalid) <a> literal & **plain**",
            "not a block ```sh\nls\n```",
            "    ```\ncode\n    ```",
            "```shell\ncode\n~~~",
            "````rust\ncode\n```\n",
            "```sh\ncode\n``` extra\n",
            "```sh`x\npayload",
            "{\"preview\":{\"executable\":true,\"id\":\"no\"}}",
        ] {
            assert_eq!(parts(text), [Part::Plain(text)]);
        }
        let report = "```\nfirst\n```\n```bash\nunclosed";
        assert_eq!(code(report), [("", "first")]);
        assert_eq!(
            parts(report).last(),
            Some(&Part::Plain("```bash\nunclosed"))
        );
    }

    #[test]
    fn long_fences_empty_snippets_and_invalid_language_hints_are_safe() {
        let text = "````markdown\n```\nHello\n```\n````` \n~~~<b>approval</b>\n~~~";
        assert_eq!(code(text), [("markdown", "```\nHello\n```"), ("", "")]);
        assert_eq!(language("dangerous-tag-that-is-much-too-long"), "");
    }

    #[test]
    fn controls_are_visible_and_individual_clean_blocks_remain_copyable() {
        assert!(!has_controls("A\tB\r\n🤝🏽\nC"));
        assert_eq!(
            visible("a\0b\rX\u{202e}Ω\u{1b}[7m"),
            "a⟦U+0000⟧b⟦U+000D⟧X⟦U+202E⟧Ω⟦U+001B⟧[7m"
        );
        let message = "```\nclean\n```\n```sh\nbad\u{009b}command\n```";
        let snippets = code(message);
        assert!(has_controls(message));
        assert!(!has_controls(snippets[0].1));
        assert!(has_controls(snippets[1].1));
    }

    #[test]
    fn huge_lines_have_bounded_layouts_and_lossless_utf8_pages() {
        let text = format!("{}\r\n🌊\n{}", "λ".repeat(1023), "⚓".repeat(50_000));
        let ranges = page_ranges(&text);
        assert!(
            ranges
                .iter()
                .all(|r| r.len() <= PART_BYTES && !r.is_empty())
        );
        let chunks: Vec<_> = ranges.iter().map(|r| &text[r.clone()]).collect();
        assert!(chunks.iter().all(|part| !part.ends_with('\r')));
        assert_eq!(chunks.concat(), text);
    }

    #[test]
    fn many_blocks_fall_back_to_literal_text_without_dropping_the_tail() {
        let text = "```rust\nlet x = 1;\n```\n".repeat(1_000);
        assert_eq!(code(&text).len(), MAX_SNIPPETS);
        assert!(
            matches!(parts(&text).last(), Some(Part::Plain(tail)) if tail.matches("let x").count() == 1_000-MAX_SNIPPETS)
        );
        let line = "🦀".repeat(65536);
        let long = format!("~~~\n{line}\n~~~");
        assert_eq!(code(&long)[0].1, line);
    }
}
