mod message;

use crate::{
    Mode, Page, Ui,
    bridge::{Job, Preview, Recovery, Reply, Stop},
    state::{self, Exchange},
    visual,
    widgets::*,
};
use gtk::{Align, gdk, glib, prelude::*};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
    time::Duration,
};

pub struct Chat {
    pub root: gtk::Box,
    empty: gtk::Box,
    messages: gtk::Box,
    area: gtk::ScrolledWindow,
    pub entry: gtk::TextView,
    send: gtk::Button,
    mic: gtk::Button,
    wake: gtk::Button,
    note: gtk::Label,
    voice_row: gtk::Box,
    voice_msg: gtk::Label,
    cancel_voice: gtk::Button,
    rows: RefCell<Vec<Exchange>>,
    request: RefCell<Option<Stop>>,
    pub recording: RefCell<Option<(&'static str, Stop)>>,
    discard: Cell<bool>,
    playback: RefCell<Option<(u64, Stop)>>,
    playback_seq: Cell<u64>,
}

impl Chat {
    pub fn new(mode: Mode) -> Self {
        // Keyboard traversal must not select entire replies into PRIMARY.
        if let Some(settings) = gtk::Settings::default() {
            settings.set_gtk_label_select_on_focus(false);
        }
        let compact = mode != Mode::Main;
        let root = column(0);
        let empty = column(if compact { 12 } else { 22 });
        let messages = column(16);
        let feed = column(0);
        feed.append(&empty);
        feed.append(&messages);
        let x = if compact { 15 } else { 30 };
        margin(&feed, x, if compact { 14 } else { 27 });
        let area = scroller(&feed);
        root.append(&area);
        let footer = column(9);
        margin(&footer, x, if compact { 12 } else { 18 });
        footer.set_margin_top(5);
        let voice_row = row(8);
        voice_row.add_css_class("listening");
        voice_row.append(&icon("audio-input-microphone-symbolic"));
        let voice_msg = label("Listening…", "");
        voice_msg.set_hexpand(true);
        let cancel_voice = icon_button("window-close-symbolic", "Cancel recording");
        voice_row.append(&voice_msg);
        voice_row.append(&cancel_voice);
        voice_row.set_visible(false);
        footer.append(&voice_row);
        let input = row(4);
        input.add_css_class("prompt");
        let entry = gtk::TextView::builder()
            .wrap_mode(gtk::WrapMode::WordChar)
            .accepts_tab(false)
            .left_margin(4)
            .right_margin(4)
            .top_margin(9)
            .bottom_margin(7)
            .build();
        entry.set_tooltip_text(Some("Enter to send. Shift+Enter for a new line."));
        let inner = gtk::ScrolledWindow::builder()
            .child(&entry)
            .hexpand(true)
            .min_content_height(37)
            .max_content_height(118)
            .propagate_natural_height(true)
            .hscrollbar_policy(gtk::PolicyType::Never)
            .vscrollbar_policy(gtk::PolicyType::Automatic)
            .build();
        let placeholder = one_line(
            if compact {
                "Type a message…"
            } else {
                "Ask about your system or a project…"
            },
            "muted",
        );
        placeholder.set_can_target(false);
        placeholder.set_margin_start(5);
        placeholder.set_valign(Align::Center);
        let overlay = gtk::Overlay::new();
        overlay.set_child(Some(&inner));
        overlay.add_overlay(&placeholder);
        entry
            .buffer()
            .connect_changed(move |buffer| placeholder.set_visible(buffer.char_count() == 0));
        input.append(&overlay);
        let wake = icon_button(
            "audio-volume-high-symbolic",
            "Listen for “Hey Nautical” for up to 29 minutes",
        );
        let mic = icon_button(
            "audio-input-microphone-symbolic",
            "Record up to 8 seconds, or hold Ctrl+Alt+V (Super+Shift+A globally)",
        );
        let send = icon_button("go-up-symbolic", "Send message  ·  Enter");
        send.remove_css_class("flat");
        send.add_css_class("primary");
        send.add_css_class("send");
        input.append(&wake);
        input.append(&mic);
        input.append(&send);
        footer.append(&input);
        let note = label("", "footnote");
        note.set_halign(Align::Center);
        footer.append(&note);
        root.append(&footer);
        Self {
            root,
            empty,
            messages,
            area,
            entry,
            send,
            mic,
            wake,
            note,
            voice_row,
            voice_msg,
            cancel_voice,
            rows: RefCell::new(Vec::new()),
            request: RefCell::new(None),
            recording: RefCell::new(None),
            discard: Cell::new(false),
            playback: RefCell::new(None),
            playback_seq: Cell::new(0),
        }
    }

    pub fn connect(&self, ui: &Rc<Ui>) {
        ui.click(&self.send, |u| {
            if let Some(stop) = u.chat.request.borrow().as_ref() {
                stop.cancel();
                return;
            }
            u.ask();
        });
        ui.click(&self.mic, |u| {
            if u.chat.recording.borrow().is_some() {
                u.chat.stop_recording(false);
            } else {
                u.capture("listen");
            }
        });
        ui.click(&self.wake, |u| u.capture("wake"));
        ui.click(&self.cancel_voice, |u| u.chat.stop_recording(true));
        let input = gtk::EventControllerKey::new();
        input.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = Rc::downgrade(ui);
        input.connect_key_pressed(move |_, k, _, mods| {
            if matches!(k, gdk::Key::Return | gdk::Key::KP_Enter)
                && !mods.contains(gdk::ModifierType::SHIFT_MASK)
            {
                if let Some(u) = weak.upgrade() {
                    u.ask();
                }
                return glib::Propagation::Stop;
            }
            glib::Propagation::Proceed
        });
        self.entry.add_controller(input);
        self.welcome(ui);
    }

    pub fn welcome(&self, ui: &Rc<Ui>) {
        let s = ui.settings.borrow();
        let compact = ui.mode != Mode::Main;
        self.wake.set_visible(s.wake_enabled);
        self.note.set_text(match (compact, s.keep_history) {
            (true, true) => "History saved on this device",
            (true, false) => "Local chat  ·  History off",
            (false, true) => "History is on. Keep passwords and tokens out of chat. Review changes before approving.",
            (false, false) => "History is off. Keep passwords and tokens out of chat. Review changes before approving.",
        });
        clear(&self.empty);
        let title = if compact {
            "Ask Nautical".into()
        } else {
            format!("Ask {}", s.assistant_name)
        };
        let subtitle = if compact {
            "Local assistant"
        } else {
            "Linux help on this device"
        };
        self.empty
            .append(&visual::banner(&title, subtitle, s.dark, compact));
        if ui.mode == Mode::Float {
            let direct = row(8);
            direct.set_homogeneous(true);
            for (p, name) in [
                (Page::Diagnostics, "Diagnostics"),
                (Page::Models, "Models"),
                (Page::Settings, "Settings"),
            ] {
                let btn = button(name, "");
                ui.click(&btn, move |u| u.goto(p));
                direct.append(&btn);
            }
            self.empty.append(&direct);
            return;
        }
        let choices = column(11);
        let header = row(5);
        let text = label("Quick actions", "heading");
        text.set_hexpand(true);
        header.append(&text);
        choices.append(&header);
        let options = if compact { column(9) } else { row(12) };
        options.set_homogeneous(true);
        for (p, head, sub) in [
            (
                Page::Diagnostics,
                "Check this system",
                "Check disk and services.",
            ),
            (
                Page::Docs,
                "Quick reference",
                "Try “free space” or browse manuals.",
            ),
            (Page::Models, "Choose a model", "Manage local inference."),
        ] {
            let b = gtk::Button::new();
            b.add_css_class("suggestion");
            let item = if compact { row(10) } else { column(12) };
            let top = row(4);
            let badge = icon(p.info().1);
            badge.add_css_class("badge");
            top.append(&badge);
            let arrow = icon("go-next-symbolic");
            arrow.add_css_class("arrow");
            arrow.set_halign(Align::End);
            arrow.set_hexpand(true);
            if !compact {
                top.append(&arrow);
            }
            item.append(&top);
            let words = column(5);
            words.set_hexpand(true);
            words.append(&label(head, "suggestion-text"));
            let d = label(sub, "muted");
            d.set_max_width_chars(22);
            words.append(&d);
            item.append(&words);
            if compact {
                item.append(&arrow);
            }
            b.set_child(Some(&item));
            ui.click(&b, move |u| u.goto(p));
            options.append(&b);
        }
        choices.append(&options);
        self.empty.append(&choices);
        if !compact {
            let quick = gtk::FlowBox::builder()
                .min_children_per_line(1)
                .max_children_per_line(2)
                .selection_mode(gtk::SelectionMode::None)
                .column_spacing(6)
                .build();
            for text in [
                "How much disk space is free in /var?",
                "What is a systemd unit?",
            ] {
                let b = action("edit-paste-symbolic", text, "flat");
                ui.click(&b, move |u| {
                    u.chat.entry.buffer().set_text(text);
                    u.chat.entry.grab_focus();
                });
                quick.append(&b);
            }
            self.empty.append(&quick);
        }
    }
    pub fn reset(&self) {
        self.stop_playback();
        self.rows.borrow_mut().clear();
        clear(&self.messages);
        self.empty.set_visible(true);
        self.entry.buffer().set_text("");
    }
    pub fn busy(&self) -> bool {
        self.request.borrow().is_some() || self.recording.borrow().is_some()
    }
    pub fn shutdown(&self) {
        if let Some(stop) = self.request.borrow().as_ref() {
            stop.cancel();
        }
        self.stop_recording(true);
        self.stop_playback();
    }
    pub fn release_hold(&self) {
        if self
            .recording
            .borrow()
            .as_ref()
            .is_some_and(|(m, _)| *m == "hold")
        {
            self.stop_recording(false);
        }
    }
    pub fn stop_recording(&self, discard: bool) {
        if let Some((_, signal)) = self.recording.borrow().as_ref() {
            self.discard.set(self.discard.get() || discard);
            self.voice_msg.set_text(if discard {
                "Stopping…"
            } else {
                "Transcribing locally…"
            });
            if discard {
                signal.abort();
            } else {
                signal.cancel();
            }
        }
    }
    fn stop_playback(&self) {
        if let Some((_, stop)) = self.playback.borrow_mut().take() {
            stop.cancel();
        }
    }
    fn reveal(&self, block: &impl IsA<gtk::Widget>, follow: bool) {
        let adj = self.area.vadjustment();
        // Leave the reader in place if they scrolled up while waiting.
        if follow && adj.upper() - adj.page_size() - adj.value() > 48. {
            return;
        }
        let area = self.area.downgrade();
        block.add_tick_callback(move |block, _| {
            let target = block.as_ref().downgrade();
            let area = area.clone();
            glib::idle_add_local_once(move || {
                if let (Some(block), Some(area)) = (target.upgrade(), area.upgrade())
                    && block.is_mapped()
                    && let Some(bounds) = block.compute_bounds(&area)
                {
                    let adj = area.vadjustment();
                    let start = adj.value() + f64::from(bounds.y()) - 10.;
                    // Short answers show the end of the conversation. Longer
                    // answers start at the author and the copy controls.
                    adj.set_value(start.min(adj.upper() - adj.page_size()));
                }
            });
            glib::ControlFlow::Break
        });
    }
    fn bubble(&self, ui: &Ui, q: &str) {
        self.empty.set_visible(false);
        let msg = message::text_view(ui, q, false, false);
        msg.add_css_class("question");
        if let Some(label) = msg.downcast_ref::<gtk::Label>() {
            label.set_max_width_chars(64);
            label.set_halign(Align::End);
        }
        msg.set_margin_start(32);
        self.messages.append(&msg);
    }
    fn pending(&self) -> gtk::Box {
        let pending = row(8);
        let spinner = gtk::Spinner::new();
        spinner.start();
        pending.append(&spinner);
        pending.append(&label("Working locally…", "muted"));
        self.messages.append(&pending);
        self.send.set_icon_name("media-playback-stop-symbolic");
        self.send.set_tooltip_text(Some("Stop this request"));
        self.mic.set_sensitive(false);
        self.wake.set_sensitive(false);
        self.reveal(&pending, false);
        pending
    }
    fn finish(&self, pending: &gtk::Box) {
        self.request.replace(None);
        self.messages.remove(pending);
        self.send.set_icon_name("go-up-symbolic");
        self.send.set_tooltip_text(Some("Send message  ·  Enter"));
        self.mic.set_sensitive(true);
        self.wake.set_sensitive(true);
    }
}
impl Ui {
    pub fn new_chat(self: &Rc<Self>) {
        if self.chat.busy() {
            self.toast("Finish the current request or recording first.");
            return;
        }
        self.chat.reset();
        self.goto(Page::Chat);
    }
    pub fn show_history(self: &Rc<Self>) {
        if self.chat.busy() {
            self.toast("Finish the current request or recording first.");
            return;
        }
        if !self.settings.borrow().keep_history {
            self.toast("Chat history is off. You can enable it under Settings.");
            return;
        }
        let rows = match self.paths.history(&self.project()) {
            Ok(v) => v,
            Err(e) => {
                self.toast(&e.to_string());
                return;
            }
        };
        if rows.is_empty() {
            self.toast("No saved messages in this project.");
            return;
        }
        self.chat.reset();
        self.goto(Page::Chat);
        for item in &rows {
            self.chat.bubble(self, &item.question);
            self.answer(&item.answer, true, None);
        }
        self.chat.rows.replace(rows);
        if let Some(last) = self.chat.messages.last_child() {
            self.chat.reveal(&last, false);
        }
    }
    fn ask(self: &Rc<Self>) {
        if self.chat.busy() {
            return;
        }
        let buffer = self.chat.entry.buffer();
        let text = buffer
            .text(&buffer.start_iter(), &buffer.end_iter(), false)
            .trim()
            .to_string();
        if text.is_empty() {
            self.chat.entry.grab_focus();
            return;
        }
        if text.len() > 16 * 1024 {
            self.toast("Keep each message under 16 KiB.");
            return;
        }
        let project = self.project();
        let job = Job::ask(&project, &text, &self.chat.rows.borrow());
        buffer.set_text("");
        self.chat.bubble(self, &text);
        let pending = self.chat.pending();
        let weak = Rc::downgrade(self);
        let signal = start(job, move |reply| {
            let Some(u) = weak.upgrade() else {
                return;
            };
            u.chat.finish(&pending);
            let block = if let Some(preview) = reply.preview() {
                u.review(&preview)
            } else {
                let block = u.answer(&reply.message, reply.ok, reply.guide_id());
                u.references(&block, &reply);
                block
            };
            if reply.retainable() {
                let row = Exchange {
                    question: text,
                    answer: reply.message,
                    when: state::now(),
                };
                if state::shareable(&row) {
                    if u.settings.borrow().keep_history
                        && let Err(e) = u.paths.append(&project, &row)
                    {
                        u.toast(&e.to_string());
                    }
                    let mut history = u.chat.rows.borrow_mut();
                    history.push(row);
                    if history.len() > 40 {
                        history.remove(0);
                    }
                }
            }
            u.chat.reveal(&block, true);
        });
        self.chat.request.replace(Some(signal));
    }
    fn answer(self: &Rc<Self>, text: &str, ok: bool, topic: Option<&str>) -> gtk::Box {
        let block = column(8);
        block.add_css_class("reply");
        let top = row(7);
        top.append(&visual::emblem(22));
        let name = one_line(&self.settings.borrow().assistant_name, "author");
        name.set_hexpand(true);
        top.append(&name);
        let source = Rc::<str>::from(text);
        top.append(&message::answer_copy(self, &source));
        if ok && !message::has_controls(&source) {
            let speak = icon_button("audio-volume-high-symbolic", "Read this reply aloud");
            let message = source.clone();
            let weak = speak.downgrade();
            self.click(&speak, move |u| {
                if let Some(button) = weak.upgrade() {
                    u.play(&button, &message);
                }
            });
            top.append(&speak);
        }
        block.append(&top);
        message::render(self, &block, &source, ok, topic.is_some());
        if let Some(id) = topic {
            let open = action("help-browser-symbolic", "Open in Quick reference", "");
            open.set_halign(Align::Start);
            let id = id.to_owned();
            self.click(&open, move |u| u.open_topic(&id));
            block.append(&open);
        }
        self.chat.messages.append(&block);
        block
    }
    fn references(self: &Rc<Self>, block: &gtk::Box, reply: &Reply) {
        if reply.guide_id().is_none()
            && let Some(recovery) = reply.recovery()
        {
            let guides = if self.mode == Mode::Sidebar {
                "Guides"
            } else {
                "Quick reference"
            };
            let destinations: &[(Page, &str)] = match recovery {
                Recovery::LocalTools => &[
                    (Page::Models, "Models"),
                    (Page::Docs, guides),
                    (Page::Diagnostics, "Diagnostics"),
                ],
                Recovery::Manuals => &[(Page::Docs, "Open Documentation")],
            };
            let links = row(6);
            for &(page, title) in destinations {
                let link = button(title, "");
                link.set_tooltip_text(Some(page.name()));
                self.click(&link, move |u| u.goto(page));
                links.append(&link);
            }
            block.append(&links);
        }
        if reply.ok
            && let Some(ids) = reply.data["sources"].as_array()
            && !ids.is_empty()
        {
            let section = gtk::Expander::new(Some("Local references"));
            let references = column(6);
            references.set_margin_top(6);
            for id in ids
                .iter()
                .filter_map(|v| v.as_str())
                .filter(|id| state::is_project(id))
                .take(8)
            {
                let b = button(id, "flat");
                b.set_halign(Align::Start);
                let field = info("");
                references.append(&b);
                references.append(&field);
                let control = b.downgrade();
                let id = id.to_owned();
                self.click(&b, move |_| {
                    if let Some(c) = control.upgrade() {
                        if field.is_visible() {
                            field.set_visible(false);
                        } else {
                            wait(
                                &c,
                                &field,
                                "Opening reference…",
                                Job::docs_read(&id),
                                |_| {},
                            );
                        }
                    }
                });
            }
            section.set_child(Some(&references));
            self.chat.messages.append(&section);
        }
    }
    fn review(self: &Rc<Self>, preview: &Preview) -> gtk::Box {
        let panel = card();
        panel.add_css_class("approval-card");
        let action_lower = preview.action.to_ascii_lowercase();
        let high_risk = [
            "remove", "delete", "erase", "format", "stop", "restart", "disable", "kill",
            "rollback", "upgrade", "install",
        ]
        .iter()
        .any(|kw| action_lower.contains(kw));
        if high_risk {
            panel.add_css_class("high-risk");
        }
        panel.append(&label(
            if high_risk {
                "HIGH-IMPACT SAFETY POLICY · EXPLICIT APPROVAL REQUIRED"
            } else {
                "SAFETY POLICY · REVIEW & APPROVAL REQUIRED"
            },
            "approval-badge",
        ));
        panel.append(&title("Review proposed action", &preview.description));
        let detail = label(
            &format!("{}  ·  {}", preview.action, preview.target),
            "mono",
        );
        detail.set_selectable(true);
        panel.append(&detail);
        let sep = gtk::Separator::new(gtk::Orientation::Horizontal);
        sep.add_css_class("divider");
        panel.append(&sep);
        if preview.may_approve(state::now()) {
            panel.append(&label(
                "No change yet. Approval expires in five minutes.",
                "muted",
            ));
            let controls = row(8);
            let yes = button("Review and approve", "primary");
            let no = button("Dismiss", "");
            controls.append(&yes);
            controls.append(&no);
            panel.append(&controls);
            let p = preview.clone();
            let buttons = controls.downgrade();
            self.click(&yes, move |u| {
                let p = p.clone();
                let buttons = buttons.clone();
                let weak = Rc::downgrade(u);
                let text = format!("{}\n\n{}  ·  {}", p.description, p.action, p.target);
                confirm(
                    &u.window,
                    "Approve this action?",
                    &text,
                    "Approve",
                    move || {
                        if let (Some(u), Some(b)) = (weak.upgrade(), buttons.upgrade()) {
                            u.decide(&p, true, &b);
                        }
                    },
                );
            });
            let p = preview.clone();
            let buttons = controls.downgrade();
            self.click(&no, move |u| {
                if let Some(b) = buttons.upgrade() {
                    u.decide(&p, false, &b);
                }
            });
            let controls = controls.downgrade();
            let seconds = preview.expires_at.saturating_sub(state::now()).min(86400);
            glib::timeout_add_local_once(Duration::from_secs(seconds), move || {
                if let Some(b) = controls.upgrade()
                    && b.is_sensitive()
                {
                    clear(&b);
                    b.append(&label("This proposal expired.", "muted"));
                }
            });
        } else {
            panel.append(&label(
                "Preview only. This proposal cannot be approved here.",
                "muted",
            ));
        }
        self.chat.messages.append(&panel);
        panel
    }
    fn decide(self: &Rc<Self>, preview: &Preview, approve: bool, controls: &gtk::Box) {
        if self.chat.busy() {
            self.toast("Finish the current request first.");
            return;
        }
        if !preview.may_approve(state::now()) {
            self.toast("This proposal expired.");
            return;
        }
        controls.set_sensitive(false);
        let pending = self.chat.pending();
        let weak = Rc::downgrade(self);
        let job = Job::decide(&self.project(), &preview.id, approve);
        let signal = start(job, move |r| {
            if let Some(u) = weak.upgrade() {
                u.chat.finish(&pending);
                let block = u.answer(&r.message, r.ok, None);
                u.chat.reveal(&block, true);
            }
        });
        self.chat.request.replace(Some(signal));
    }
    pub fn capture(self: &Rc<Self>, mode: &'static str) {
        if self.chat.busy() {
            return;
        }
        self.chat.stop_playback();
        self.chat.discard.set(false);
        self.chat.send.set_sensitive(false);
        self.chat.wake.set_sensitive(false);
        self.chat.voice_row.set_visible(true);
        self.chat.mic.set_icon_name("media-playback-stop-symbolic");
        self.chat.mic.set_tooltip_text(Some("Finish recording"));
        self.chat.voice_msg.set_text(match mode {
            "hold" => "Listening… Release Ctrl+Alt+V to finish.",
            "wake" => "Listening for “Hey Nautical”…",
            _ => "Listening locally for 8 seconds…",
        });
        let weak = Rc::downgrade(self);
        let signal = start(Job::voice(mode), move |reply| {
            let Some(u) = weak.upgrade() else {
                return;
            };
            u.chat.recording.replace(None);
            u.chat.voice_row.set_visible(false);
            u.chat.send.set_sensitive(true);
            u.chat.wake.set_sensitive(true);
            u.chat.mic.set_icon_name("audio-input-microphone-symbolic");
            u.chat.mic.set_tooltip_text(Some(
                "Record up to 8 seconds, or hold Ctrl+Alt+V (Super+Shift+A globally)",
            ));
            if u.chat.discard.get() {
                return;
            }
            if reply.ok && !reply.message.trim().is_empty() {
                let b = u.chat.entry.buffer();
                if b.char_count() > 0 {
                    b.insert_at_cursor(" ");
                }
                b.insert_at_cursor(reply.message.trim());
                u.chat.entry.grab_focus();
            } else {
                u.toast(&reply.message);
            }
        });
        self.chat.recording.replace(Some((mode, signal)));
    }
    fn play(self: &Rc<Self>, button: &gtk::Button, text: &str) {
        let was_active = button.icon_name().as_deref() == Some("media-playback-stop-symbolic");
        self.chat.stop_playback();
        if was_active {
            return;
        }
        if self.chat.recording.borrow().is_some() {
            self.toast("Finish voice recording before playback.");
            return;
        }
        button.set_icon_name("media-playback-stop-symbolic");
        button.set_tooltip_text(Some("Stop reading"));
        let weak = Rc::downgrade(self);
        let b = button.downgrade();
        let seq = self.chat.playback_seq.get() + 1;
        self.chat.playback_seq.set(seq);
        let signal = start(Job::speak(text), move |reply: Reply| {
            if let Some(b) = b.upgrade() {
                b.set_icon_name("audio-volume-high-symbolic");
                b.set_tooltip_text(Some("Read this reply aloud"));
            }
            if let Some(u) = weak.upgrade()
                && u.chat
                    .playback
                    .borrow()
                    .as_ref()
                    .is_some_and(|(n, _)| *n == seq)
            {
                u.chat.playback.replace(None);
                if !reply.ok {
                    u.toast(&reply.message);
                }
            }
        });
        self.chat.playback.replace(Some((seq, signal)));
    }
}
