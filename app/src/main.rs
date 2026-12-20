//! Nautical's local desktop. All backend work uses structured, non-shell operations.
mod bridge;
mod chat;
mod checks;
mod model_status;
mod pages;
mod reference;
mod state;
mod visual;
mod widgets;

use bridge::Job;
use gtk::{Align, gdk, gio, glib, prelude::*};
use state::{Paths, Settings};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
    time::Duration,
};
use widgets::*;

const USAGE: &str =
    "Usage: nautical-ui [--sidebar | --float | --voice | --welcome | --welcome-once |
                    --settings | --diagnostics | --models | --memory | --docs[=TOPIC] | --tools]
Without arguments, open the main assistant. Voice opens an eight-second local recording.
Ctrl+L focuses the message, Ctrl+Alt+V records while held (Super+Shift+A globally in Hyprland), Ctrl+, opens settings.";

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Main,
    Sidebar,
    Float,
}
impl Mode {
    fn id(self) -> &'static str {
        match self {
            Self::Main => "org.nautical.Assistant",
            Self::Float => "org.nautical.Float",
            Self::Sidebar => "org.nautical.Sidebar",
        }
    }
    fn dimensions(self) -> (i32, i32) {
        match self {
            Self::Main => (1050, 745),
            Self::Float => (610, 460),
            Self::Sidebar => (408, 770),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Page {
    Chat,
    Diagnostics,
    Tools,
    Models,
    Docs,
    Memory,
    Settings,
    Welcome,
}
impl Page {
    const ALL: [Self; 8] = [
        Self::Chat,
        Self::Diagnostics,
        Self::Tools,
        Self::Models,
        Self::Docs,
        Self::Memory,
        Self::Settings,
        Self::Welcome,
    ];
    fn info(self) -> (&'static str, &'static str, &'static str) {
        match self {
            Self::Chat => ("Assistant", "user-available-symbolic", "--chat"),
            Self::Diagnostics => (
                "Diagnostics",
                "power-profile-performance-symbolic",
                "--diagnostics",
            ),
            Self::Tools => ("Tools", "applications-utilities-symbolic", "--tools"),
            Self::Models => ("Models", "drive-harddisk-symbolic", "--models"),
            Self::Docs => ("Documentation", "accessories-dictionary-symbolic", "--docs"),
            Self::Memory => ("Memory", "view-list-symbolic", "--memory"),
            Self::Settings => ("Settings", "emblem-system-symbolic", "--settings"),
            Self::Welcome => ("Welcome", "help-about-symbolic", "--welcome"),
        }
    }
    fn name(self) -> &'static str {
        self.info().0
    }
    fn flag(self) -> &'static str {
        self.info().2
    }
    fn parse(arg: &str) -> Option<Self> {
        match arg {
            "" | "--voice" | "--float" | "--sidebar" => Some(Self::Chat),
            "--welcome-once" => Some(Self::Welcome),
            v if reference::flag_topic(v).is_some() => Some(Self::Docs),
            v => Self::ALL.into_iter().find(|p| p.flag() == v),
        }
    }
}

struct Ui {
    window: gtk::ApplicationWindow,
    paths: Paths,
    settings: RefCell<Settings>,
    mode: Mode,
    provider: gtk::CssProvider,
    stack: gtk::Stack,
    current: Cell<Page>,
    links: Vec<(Page, gtk::Button)>,
    project_name: gtk::Label,
    heading: gtk::Label,
    theme: gtk::Button,
    models_btn: gtk::Button,
    banner: gtk::Label,
    chat: chat::Chat,
    chat_only: glib::WeakRef<gtk::Switch>,
    guide_filter: glib::WeakRef<gtk::Entry>,
    welcome_art: glib::WeakRef<gtk::Box>,
    watches: RefCell<Vec<gio::FileMonitor>>,
}

// A tiled window may be narrower than the combined minimum widths of the
// navigation and content. Keep the same navigation and project controls in
// a menu below the breakpoint. The viewport also lets unusually wide
// third-party names scroll instead of pushing controls outside the window.
fn adaptive_shell(
    shell: &gtk::Box,
    rail: &gtk::ScrolledWindow,
    bar: &gtk::HeaderBar,
    links: &[(Page, gtk::Button)],
) -> gtk::ScrolledWindow {
    let viewport = gtk::ScrolledWindow::builder()
        .hscrollbar_policy(gtk::PolicyType::Automatic)
        .vscrollbar_policy(gtk::PolicyType::Never)
        .child(shell)
        .build();
    let panel = gtk::Popover::new();
    let menu = gtk::MenuButton::builder()
        .icon_name("open-menu-symbolic")
        .tooltip_text("Navigation and projects")
        .popover(&panel)
        .visible(false)
        .build();
    bar.pack_start(&menu);
    for (_, link) in links {
        let panel = panel.downgrade();
        link.connect_clicked(move |_| {
            if let Some(panel) = panel.upgrade() {
                panel.popdown();
            }
        });
    }

    let shell = shell.downgrade();
    let rail = rail.downgrade();
    let menu = menu.downgrade();
    let panel = panel.downgrade();
    viewport.hadjustment().connect_changed(move |adjustment| {
        let width = adjustment.page_size();
        if width <= 0.0
            || menu
                .upgrade()
                .is_none_or(|m| m.is_visible() == (width < 860.0))
        {
            return;
        }
        let (shell, rail, menu, panel, adjustment) = (
            shell.clone(),
            rail.clone(),
            menu.clone(),
            panel.clone(),
            adjustment.downgrade(),
        );
        // Reparent outside GTK's allocation pass. Recheck after a resize burst.
        glib::idle_add_local_once(move || {
            let (Some(shell), Some(rail), Some(menu), Some(panel), Some(adjustment)) = (
                shell.upgrade(),
                rail.upgrade(),
                menu.upgrade(),
                panel.upgrade(),
                adjustment.upgrade(),
            ) else {
                return;
            };
            let narrow = adjustment.page_size() < 860.0;
            if narrow == menu.is_visible() {
                return;
            }
            if narrow {
                shell.remove(&rail);
                rail.set_width_request(242);
                rail.set_min_content_height((shell.height() - 70).clamp(260, 590));
                panel.set_child(Some(&rail));
            } else {
                panel.popdown();
                panel.set_child(None::<&gtk::Widget>);
                rail.set_min_content_height(-1);
                rail.set_width_request(-1);
                shell.prepend(&rail);
            }
            menu.set_visible(narrow);
            adjustment.set_value(0.0);
        });
    });
    viewport
}

impl Ui {
    fn new(app: &gtk::Application, paths: Paths, mode: Mode) -> Rc<Self> {
        let mut error = None;
        let settings = paths.settings().unwrap_or_else(|e| {
            error = Some(e.to_string());
            Settings::default()
        });
        let compact = mode != Mode::Main;
        let (width, height) = mode.dimensions();
        let window = gtk::ApplicationWindow::builder()
            .title("Nautical")
            .application(app)
            .default_width(width)
            .default_height(height)
            .build();
        window.set_icon_name(Some("org.nautical.Assistant"));
        window.add_css_class("nautical");
        let provider = gtk::CssProvider::new();
        gtk::style_context_add_provider_for_display(
            &gtk::prelude::WidgetExt::display(&window),
            &provider,
            gtk::STYLE_PROVIDER_PRIORITY_APPLICATION,
        );
        let bar = gtk::HeaderBar::new();
        bar.set_show_title_buttons(true);
        bar.set_decoration_layout(Some(if compact {
            ":close"
        } else {
            ":minimize,maximize,close"
        }));
        let heading = one_line("Nautical", "top-name");
        bar.set_title_widget(Some(&heading));
        let models_btn = icon_button(
            "drive-harddisk-symbolic",
            "Switch model, pull from Hugging Face, or connect local engine",
        );
        bar.pack_end(&models_btn);
        let theme = icon_button(
            "weather-clear-night-symbolic",
            "Switch light and twilight themes",
        );
        bar.pack_end(&theme);
        let pop = if compact {
            icon_button("view-fullscreen-symbolic", "Open main assistant")
        } else {
            icon_button("view-dual-symbolic", "Open sidebar")
        };
        bar.pack_start(&pop);
        let history = icon_button("document-open-recent-symbolic", "Show saved chat history");
        bar.pack_start(&history);
        let fresh = icon_button("list-add-symbolic", "New chat  ·  Ctrl+N");
        bar.pack_start(&fresh);
        let expand = icon_button("window-new-symbolic", "Open floating assistant");
        if !compact {
            bar.pack_start(&expand);
        }
        window.set_titlebar(Some(&bar));

        let shell = row(0);
        let rail = column(4);
        rail.set_width_request(184);
        rail.add_css_class("nav-pane");
        let brand = row(11);
        brand.add_css_class("brand-line");
        brand.append(&visual::emblem(34));
        let name = label("Nautical", "brand");
        name.set_wrap(false);
        brand.append(&name);
        rail.append(&brand);
        let mut links = Vec::new();
        for page in Page::ALL {
            if page == Page::Chat {
                rail.append(&label("WORKSPACE", "group"));
            }
            if page == Page::Models {
                rail.append(&label("RESOURCES", "group"));
            }
            if page == Page::Settings {
                let space = column(0);
                space.set_vexpand(true);
                rail.append(&space);
            }
            let item = row(12);
            let (name, glyph, _) = page.info();
            item.append(&icon(glyph));
            item.append(&gtk::Label::new(Some(name)));
            let btn = gtk::Button::new();
            btn.set_child(Some(&item));
            btn.add_css_class("nav");
            rail.append(&btn);
            links.push((page, btn));
        }
        let scope = gtk::MenuButton::new();
        scope.add_css_class("flat");
        let current = row(10);
        current.add_css_class("project");
        current.append(&icon("folder-symbolic"));
        let words = column(1);
        words.set_hexpand(true);
        words.append(&label("Active project", "project-title"));
        let project_name = one_line(&settings.project, "project-name");
        project_name.set_max_width_chars(14);
        words.append(&project_name);
        current.append(&words);
        current.append(&icon("pan-down-symbolic"));
        scope.set_child(Some(&current));
        scope.set_tooltip_text(Some("Switch project"));
        scope.set_margin_top(10);
        let side_scroll = if compact {
            scope.set_margin_top(0);
            scope.set_icon_name("folder-symbolic");
            scope.set_always_show_arrow(false);
            bar.pack_end(&scope);
            None
        } else {
            scope.set_direction(gtk::ArrowType::Up);
            rail.append(&scope);
            let side_scroll = scroller(&rail);
            side_scroll.set_hexpand(false);
            side_scroll.set_min_content_width(216);
            // Keep the project selector within reach on a 600px-tall desktop.
            // React only when the viewport crosses the threshold, never to
            // content size changes caused by applying the tighter spacing.
            let rail_ref = rail.downgrade();
            side_scroll
                .vadjustment()
                .connect_changed(move |adjustment| {
                    if let Some(rail) = rail_ref.upgrade() {
                        let short = adjustment.page_size() < 600.;
                        if short != rail.has_css_class("short") {
                            if short {
                                rail.add_css_class("short");
                            } else {
                                rail.remove_css_class("short");
                            }
                        }
                    }
                });
            shell.append(&side_scroll);
            Some(side_scroll)
        };
        let stack = gtk::Stack::builder()
            .hexpand(true)
            .vexpand(true)
            .hhomogeneous(false)
            .vhomogeneous(false)
            .build();
        let layered = gtk::Overlay::new();
        layered.set_child(Some(&stack));
        let banner = label("", "notice");
        banner.set_visible(false);
        banner.set_can_target(false);
        banner.set_halign(Align::Center);
        banner.set_valign(Align::End);
        banner.set_max_width_chars(if compact { 34 } else { 68 });
        margin(&banner, 12, 16);
        layered.add_overlay(&banner);
        shell.append(&layered);
        if let Some(rail) = side_scroll {
            window.set_child(Some(&adaptive_shell(&shell, &rail, &bar, &links)));
        } else {
            window.set_child(Some(&shell));
        }
        let chat = chat::Chat::new(mode);
        stack.add_named(&chat.root, Some(Page::Chat.flag()));
        let ui = Rc::new(Self {
            window,
            mode,
            paths,
            provider,
            settings: RefCell::new(settings),
            stack,
            current: Cell::new(Page::Chat),
            links,
            project_name,
            heading,
            theme,
            models_btn,
            banner,
            chat,
            chat_only: glib::WeakRef::new(),
            guide_filter: glib::WeakRef::new(),
            welcome_art: glib::WeakRef::new(),
            watches: RefCell::new(Vec::new()),
        });
        ui.apply_theme();
        ui.refresh_engine_badge();
        ui.follow_theme();
        ui.follow_preferences();
        ui.chat.connect(&ui);
        ui.click(&ui.theme, Self::toggle_theme);
        ui.click(&ui.models_btn, |u| u.goto(Page::Models));
        ui.click(&history, Self::show_history);
        ui.click(&fresh, Self::new_chat);
        pop.connect_clicked(move |_| launch(if compact { "--chat" } else { "--sidebar" }));
        expand.connect_clicked(|_| launch("--float"));
        for (page, btn) in &ui.links {
            let target = *page;
            ui.click(btn, move |u| u.goto(target));
        }
        let weak = Rc::downgrade(&ui);
        scope.set_create_popup_func(move |b| {
            if let Some(u) = weak.upgrade() {
                u.project_menu(b);
            }
        });
        ui.keybindings();
        if let Some(text) = error {
            ui.toast(&text);
        }
        ui
    }

    fn click(self: &Rc<Self>, button: &gtk::Button, action: impl Fn(&Rc<Self>) + 'static) {
        let ui = Rc::downgrade(self);
        button.connect_clicked(move |_| {
            if let Some(u) = ui.upgrade() {
                action(&u);
            }
        });
    }
    fn toast(&self, text: &str) {
        self.banner
            .set_text(&text.chars().take(420).collect::<String>());
        self.banner.set_visible(true);
        let b = self.banner.downgrade();
        let current = self.banner.text();
        glib::timeout_add_local_once(Duration::from_secs(5), move || {
            if let Some(w) = b.upgrade()
                && w.text() == current
            {
                w.set_visible(false);
            }
        });
    }
    fn goto(self: &Rc<Self>, page: Page) {
        if self.mode != Mode::Main && page != Page::Chat {
            launch(page.flag());
            return;
        }
        if page != Page::Chat {
            self.chat.stop_recording(true);
        }
        if self.stack.child_by_name(page.flag()).is_none() {
            let body = pages::build(self, page);
            self.stack.add_named(&body, Some(page.flag()));
        }
        self.current.set(page);
        self.stack.set_visible_child_name(page.flag());
        self.refresh_heading();
        for (p, b) in &self.links {
            if *p == page {
                b.add_css_class("chosen");
            } else {
                b.remove_css_class("chosen");
            }
        }
        if page == Page::Chat {
            self.chat.entry.grab_focus();
        }
        if page == Page::Welcome && !self.settings.borrow().welcome_seen {
            self.settings.borrow_mut().welcome_seen = true;
            if let Err(e) = self.paths.patch_ui(|s| s.welcome_seen = true) {
                self.toast(&e.to_string());
            }
        }
    }
    fn open_topic(self: &Rc<Self>, id: &str) {
        // Only the built-in topic identifier crosses into the full window.
        if self.mode != Mode::Main {
            launch(&format!("--docs={id}"));
            return;
        }
        self.goto(Page::Docs);
        if let Some(field) = self.guide_filter.upgrade() {
            field.set_text(id);
            field.emit_activate();
            field.grab_focus();
            field.select_region(0, -1);
        }
    }
    fn rebuild(self: &Rc<Self>, page: Page) {
        if page == Page::Chat {
            return;
        }
        if let Some(child) = self.stack.child_by_name(page.flag()) {
            self.stack.remove(&child);
        }
        if self.current.get() == page {
            self.goto(page);
        }
    }
    fn refresh_heading(&self) {
        let s = self.settings.borrow();
        self.project_name.set_text(&s.project);
        self.project_name.set_tooltip_text(Some(&s.project));
        let title = if self.mode == Mode::Main {
            self.current.get().name()
        } else {
            &s.assistant_name
        };
        self.heading.set_text(&format!("{title}  ·  {}", s.project));
        self.heading
            .set_max_width_chars(if self.mode == Mode::Sidebar { 15 } else { 45 });
    }
    fn refresh_engine_badge(&self) {
        let s = self.settings.borrow();
        let tip = if s.endpoint == state::DEFAULT_ENDPOINT
            && s.model_alias == state::DEFAULT_MODEL_ALIAS
        {
            "Switch model, pull from Hugging Face, or configure local engine".to_owned()
        } else {
            format!(
                "Switch model or engine · Active: {} ({})",
                s.model_alias, s.endpoint
            )
        };
        self.models_btn.set_tooltip_text(Some(&tip));
    }
    fn project(&self) -> String {
        self.settings.borrow().project.clone()
    }
    fn project_menu(self: &Rc<Self>, menu: &gtk::MenuButton) {
        let pop = gtk::Popover::new();
        let layout = column(7);
        margin(&layout, 8, 8);
        layout.set_width_request(212);
        layout.append(&label("Choose a project", "heading"));
        let list = column(2);
        let scroll = scroller(&list);
        scroll.set_max_content_height(240);
        scroll.set_propagate_natural_height(true);
        for project in self.paths.projects().unwrap_or_default() {
            let b = button("", "flat");
            let name = one_line(&project, "");
            name.set_max_width_chars(22);
            b.set_child(Some(&name));
            b.set_tooltip_text(Some(&project));
            let pop = pop.downgrade();
            self.click(&b, move |u| {
                if let Some(p) = pop.upgrade() {
                    p.popdown();
                }
                u.set_project(&project);
            });
            list.append(&b);
        }
        layout.append(&scroll);
        let form = row(5);
        let field = entry("New project");
        field.set_max_length(64);
        field.set_width_chars(12);
        let add = icon_button("list-add-symbolic", "Create project");
        form.append(&field);
        form.append(&add);
        let f = field.downgrade();
        let p = pop.downgrade();
        self.click(&add, move |u| {
            if let Some(f) = f.upgrade() {
                if let Some(p) = p.upgrade() {
                    p.popdown();
                }
                u.set_project(f.text().trim());
            }
        });
        field.connect_activate(move |_| add.emit_clicked());
        layout.append(&form);
        pop.set_child(Some(&layout));
        menu.set_popover(Some(&pop));
        let weak = menu.downgrade();
        pop.connect_closed(move |_| {
            let weak = weak.clone();
            glib::idle_add_local_once(move || {
                if let Some(m) = weak.upgrade() {
                    m.set_popover(None::<&gtk::Popover>);
                }
            });
        });
    }
    fn set_project(self: &Rc<Self>, project: &str) {
        if !state::is_project(project) {
            self.toast("Use 1–64 letters, numbers, dots, dashes or underscores.");
            return;
        }
        if self.chat.busy() {
            self.toast("Finish the current request or voice recording before switching projects.");
            return;
        }
        if let Err(e) = self.paths.patch_ui(|s| s.project = project.into()) {
            self.toast(&e.to_string());
            return;
        }
        if self.project() == project {
            return;
        }
        self.settings.borrow_mut().project = project.into();
        self.chat.reset();
        self.refresh_heading();
        self.rebuild(Page::Memory);
        self.toast(&format!("Active project changed to {project}."));
    }
    fn keybindings(self: &Rc<Self>) {
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = Rc::downgrade(self);
        keys.connect_key_pressed(move |_, k, _, mods| {
            let Some(u) = weak.upgrade() else {
                return glib::Propagation::Proceed;
            };
            if mods.contains(gdk::ModifierType::CONTROL_MASK)
                && !mods.contains(gdk::ModifierType::ALT_MASK)
                && !mods.contains(gdk::ModifierType::SUPER_MASK)
            {
                match k {
                    gdk::Key::l => u.goto(Page::Chat),
                    gdk::Key::n => u.new_chat(),
                    gdk::Key::comma => u.goto(Page::Settings),
                    _ => return glib::Propagation::Proceed,
                }
                return glib::Propagation::Stop;
            }
            if u.current.get() == Page::Chat
                && ((mods.contains(gdk::ModifierType::CONTROL_MASK)
                    && mods.contains(gdk::ModifierType::ALT_MASK)
                    && !mods.contains(gdk::ModifierType::SHIFT_MASK)
                    && matches!(k, gdk::Key::v | gdk::Key::V))
                    || (mods.contains(gdk::ModifierType::SUPER_MASK)
                        && mods.contains(gdk::ModifierType::SHIFT_MASK)
                        && matches!(k, gdk::Key::a | gdk::Key::A)))
            {
                u.capture("hold");
                return glib::Propagation::Stop;
            }
            if k == gdk::Key::Escape {
                if u.chat.recording.borrow().is_some() {
                    u.chat.stop_recording(true);
                    return glib::Propagation::Stop;
                }
                if u.mode != Mode::Main {
                    u.window.close();
                    return glib::Propagation::Stop;
                }
            }
            glib::Propagation::Proceed
        });
        let weak = Rc::downgrade(self);
        keys.connect_key_released(move |_, k, _, _| {
            if matches!(
                k,
                gdk::Key::v
                    | gdk::Key::V
                    | gdk::Key::a
                    | gdk::Key::A
                    | gdk::Key::Control_L
                    | gdk::Key::Control_R
                    | gdk::Key::Alt_L
                    | gdk::Key::Alt_R
                    | gdk::Key::Super_L
                    | gdk::Key::Super_R
            ) && let Some(u) = weak.upgrade()
            {
                u.chat.release_hold();
            }
        });
        self.window.add_controller(keys);
        let weak = Rc::downgrade(self);
        self.window.connect_close_request(move |_| {
            if let Some(u) = weak.upgrade() {
                u.chat.shutdown();
            }
            glib::Propagation::Proceed
        });
        let weak = Rc::downgrade(self);
        self.window.connect_is_active_notify(move |w| {
            if !w.is_active()
                && let Some(u) = weak.upgrade()
            {
                u.chat.release_hold();
            }
        });
    }

    fn apply_theme(&self) {
        let s = self.settings.borrow();
        let (
            ink,
            muted,
            base,
            surface,
            edge,
            strong,
            hover,
            selected,
            accent,
            focus,
            on_accent,
            warn,
            amber,
            amber_bg,
            coral,
            coral_bg,
        ) = if s.dark {
            (
                "#e6eef8",
                "#8b9bb4",
                "#080d16",
                "#0f1726",
                "#1e2b42",
                "#2e405e",
                "#162135",
                "#162945",
                "#8ec5ff",
                "#b5daff",
                "#080d16",
                "#ef4444",
                "#f59e0b",
                "rgba(15, 23, 38, 0.96)",
                "#ef4444",
                "rgba(15, 23, 38, 0.96)",
            )
        } else {
            (
                "#0e1726", "#4f607a", "#f3f6fa", "#ffffff", "#d2dceb", "#adc1db", "#eef3fa",
                "#dcebfa", "#1d63b8", "#164e93", "#ffffff", "#dc2626", "#d97706", "#fef6e7",
                "#dc2626", "#feecec",
            )
        };
        let bar = if s.dark { "#0c1320" } else { "#ffffff" };
        let opacity = if s.opaque || !gtk::prelude::WidgetExt::display(&self.window).is_composited()
        {
            "1"
        } else {
            "0.96"
        };
        // Named colors are replaced directly so newer GTK releases do not need
        // deprecated theme syntax.
        let mut css = include_str!("app.css").to_owned();
        let base = format!("alpha({base}, {opacity})");
        let bar = format!("alpha({bar}, {opacity})");
        for (key, value) in [
            ("@amber_bg", amber_bg),
            ("@coral_bg", coral_bg),
            ("@amber", amber),
            ("@coral", coral),
            ("@ink", ink),
            ("@muted", muted),
            ("@surface", surface),
            ("@base", &base),
            ("@bar", &bar),
            ("@edge", edge),
            ("@strong", strong),
            ("@hover", hover),
            ("@selected", selected),
            ("@accent", accent),
            ("@focus", focus),
            ("@on_accent", on_accent),
            ("@warn", warn),
        ] {
            css = css.replace(key, value);
        }
        if s.reduced_motion {
            css.push_str("\n.nautical * { transition-duration: 0s; animation-duration: 0s; }\n");
        }
        self.provider.load_from_string(&css);
        self.theme.set_icon_name(if s.dark {
            "weather-clear-symbolic"
        } else {
            "weather-clear-night-symbolic"
        });
        self.stack.set_transition_type(if s.reduced_motion {
            gtk::StackTransitionType::None
        } else {
            gtk::StackTransitionType::Crossfade
        });
        self.stack.set_transition_duration(110);
    }
    fn refresh_appearance(self: &Rc<Self>) {
        self.apply_theme();
        self.refresh_heading();
        self.refresh_engine_badge();
        self.chat.welcome(self);
        self.refresh_welcome_art();
    }
    fn refresh_welcome_art(&self) {
        // Replacing the whole Welcome page would detach the live Cancel button.
        if let Some(art) = self.welcome_art.upgrade() {
            clear(&art);
            art.append(&visual::banner(
                "Welcome aboard",
                "Your Nautical desktop is ready",
                self.settings.borrow().dark,
                false,
            ));
        }
    }
    fn toggle_theme(self: &Rc<Self>) {
        let dark = !self.settings.borrow().dark;
        self.settings.borrow_mut().dark = dark;
        self.refresh_appearance();
        if let Err(e) = self.paths.patch_ui(|s| s.dark = dark) {
            self.toast(&e.to_string());
        }
        self.theme.set_sensitive(false);
        let weak = Rc::downgrade(self);
        start(Job::theme(dark), move |reply| {
            if let Some(u) = weak.upgrade() {
                u.theme.set_sensitive(true);
                if !reply.ok {
                    u.toast(&reply.message);
                }
            }
        });
    }
    fn follow_theme(self: &Rc<Self>) {
        let path = self.paths.ui.with_file_name("theme.toml");
        let file = gio::File::for_path(&path);
        let Ok(watch) = file.monitor_file(gio::FileMonitorFlags::NONE, None::<&gio::Cancellable>)
        else {
            return;
        };
        let weak = Rc::downgrade(self);
        watch.connect_changed(move |_, _, _, _| {
            if let Some(u) = weak.upgrade()
                && let Some(dark) = u.paths.theme()
                && u.settings.borrow().dark != dark
            {
                u.settings.borrow_mut().dark = dark;
                u.refresh_appearance();
            }
        });
        self.watches.borrow_mut().push(watch);
    }

    // Each open conversation stays in its own project. Compact windows also
    // honor changes to voice consent, retention and style from the main app.
    fn follow_preferences(self: &Rc<Self>) {
        if self.mode == Mode::Main {
            return;
        }
        let file = gio::File::for_path(&self.paths.ui);
        let Ok(watch) = file.monitor_file(gio::FileMonitorFlags::NONE, None::<&gio::Cancellable>)
        else {
            return;
        };
        let weak = Rc::downgrade(self);
        watch.connect_changed(move |_, _, _, _| {
            let Some(ui) = weak.upgrade() else {
                return;
            };
            let Ok(mut next) = ui.paths.settings() else {
                return;
            };
            next.project = ui.project();
            if !next.wake_enabled
                && ui
                    .chat
                    .recording
                    .borrow()
                    .as_ref()
                    .is_some_and(|(mode, _)| *mode == "wake")
            {
                ui.chat.stop_recording(true);
            }
            ui.settings.replace(next);
            ui.refresh_appearance();
        });
        self.watches.borrow_mut().push(watch);
    }
}

fn launch(flag: &str) {
    if let Ok(exe) = std::env::current_exe() {
        let flag = flag.to_owned();
        std::thread::spawn(move || {
            if let Err(e) = std::process::Command::new(exe).arg(flag).status() {
                eprintln!("Could not open Nautical. {e}");
            }
        });
    }
}

fn desktop_allowed(name: &str) -> bool {
    name.split([':', ';']).any(|piece| {
        matches!(
            piece.trim().to_ascii_lowercase().as_str(),
            "hyprland" | "openbox"
        )
    })
}

fn main() -> glib::ExitCode {
    let args = std::env::args().skip(1).collect::<Vec<String>>();
    let mut flag = args.first().map(String::as_str).unwrap_or("");
    if flag == "--session-welcome" {
        if ![
            "XDG_CURRENT_DESKTOP",
            "XDG_SESSION_DESKTOP",
            "DESKTOP_SESSION",
        ]
        .iter()
        .filter_map(|k| std::env::var(k).ok())
        .any(|v| desktop_allowed(&v))
        {
            return glib::ExitCode::SUCCESS;
        }
        flag = "--welcome-once";
    }
    if flag == "--help" || flag == "-h" {
        println!("{USAGE}");
        return glib::ExitCode::SUCCESS;
    }
    if flag == "--version" {
        println!("Nautical UI {}", env!("CARGO_PKG_VERSION"));
        return glib::ExitCode::SUCCESS;
    }
    if args.len() > 1 || Page::parse(flag).is_none() {
        eprintln!("{USAGE}");
        return glib::ExitCode::from(2);
    }
    let paths = match Paths::from_env() {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{e}");
            return glib::ExitCode::FAILURE;
        }
    };
    if flag == "--welcome-once" && paths.settings().is_ok_and(|s| s.welcome_seen) {
        return glib::ExitCode::SUCCESS;
    }
    let mode = match flag {
        "--float" | "--voice" => Mode::Float,
        "--sidebar" => Mode::Sidebar,
        _ => Mode::Main,
    };
    glib::set_application_name("Nautical");
    glib::set_prgname(Some(mode.id()));
    let app = gtk::Application::builder()
        .application_id(mode.id())
        .flags(gio::ApplicationFlags::HANDLES_COMMAND_LINE)
        .build();
    let primary: RefCell<Option<Rc<Ui>>> = RefCell::new(None);
    app.connect_command_line(move |app, cmd| {
        let arg = cmd
            .arguments()
            .get(1)
            .and_then(|v| v.to_str())
            .unwrap_or_default()
            .to_owned();
        let arg = if arg.is_empty() {
            arg
        } else {
            format!("--{arg}")
        };
        let Some(page) = Page::parse(&arg) else {
            return glib::ExitCode::from(2);
        };
        if arg == "--welcome-once" && paths.settings().is_ok_and(|s| s.welcome_seen) {
            return glib::ExitCode::SUCCESS;
        }
        let ui = primary
            .borrow_mut()
            .get_or_insert_with(|| Ui::new(app, paths.clone(), mode))
            .clone();
        if let Some(id) = reference::flag_topic(&arg) {
            ui.open_topic(id);
        } else {
            ui.goto(page);
        }
        ui.window.present();
        if arg == "--voice" {
            ui.capture("listen");
        }
        glib::ExitCode::SUCCESS
    });
    // Forward the selected mode as a positional argument, so GApplication won't
    // treat it as a GTK option before delivering it to the running instance.
    app.run_with_args(&["nautical-ui", flag.trim_start_matches("--")])
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn desktop_gate() {
        for s in ["Hyprland", "linux:Hyprland", "openbox", "Openbox;"] {
            assert!(desktop_allowed(s));
        }
        for s in ["", "GNOME", "fake-hyprland", "Xfce:KDE"] {
            assert!(!desktop_allowed(s));
        }
    }
    #[test]
    fn page_flags() {
        for p in Page::ALL {
            assert_eq!(Page::parse(p.flag()), Some(p));
        }
        assert!(Page::parse("--invalid").is_none());
        assert_eq!(Page::parse("--docs=cargo-lockfile"), Some(Page::Docs));
        assert!(Page::parse("--docs=../guide").is_none());
    }
}
