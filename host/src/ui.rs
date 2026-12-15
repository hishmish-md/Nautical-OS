mod common;
mod pages;
use crate::{Overview, commands::Link};
use common::*;
use gtk::{gio, glib, prelude::*};
use std::{
    cell::{Cell, RefCell},
    env, fs,
    path::{Path, PathBuf},
    rc::Rc,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Pane {
    Overview,
    Services,
    Containers,
    Development,
    Recovery,
}
impl Pane {
    const ALL: [Self; 5] = [
        Self::Overview,
        Self::Services,
        Self::Containers,
        Self::Development,
        Self::Recovery,
    ];
    fn title(self) -> &'static str {
        match self {
            Self::Overview => "Overview",
            Self::Services => "Services",
            Self::Containers => "Containers",
            Self::Development => "Developer tools",
            Self::Recovery => "Recovery",
        }
    }
}

struct Host {
    window: gtk::ApplicationWindow,
    content: gtk::Box,
    scroll: gtk::ScrolledWindow,
    busy: gtk::Spinner,
    refresh: gtk::Button,
    tabs: Vec<(Pane, gtk::Button)>,
    active: Cell<Pane>,
    data: RefCell<Option<Overview>>,
    timestamp: gtk::Label,
    message: gtk::Label,
    provider: gtk::CssProvider,
    dark: Cell<bool>,
    watch: RefCell<Option<gio::FileMonitor>>,
}

fn theme_path() -> Option<PathBuf> {
    env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .or_else(|| {
            env::var_os("HOME")
                .map(PathBuf::from)
                .filter(|p| p.is_absolute())
                .map(|p| p.join(".config"))
        })
        .map(|dir| dir.join("nautical/theme.toml"))
}
fn dark_theme(path: &Path) -> Option<bool> {
    let meta = fs::metadata(path).ok()?;
    if !meta.is_file() || meta.len() > 32 * 1024 {
        return None;
    }
    let cfg = fs::read_to_string(path)
        .ok()?
        .parse::<toml_edit::DocumentMut>()
        .ok()?;
    match cfg.get("active")?.as_str()? {
        "twilight" => Some(true),
        "light" => Some(false),
        _ => None,
    }
}
fn stylesheet(night: bool) -> String {
    let colors = if night {
        [
            "#0E1C30", "#152A43", "#EDF4FF", "#ADC2DB", "#294462", "#557598", "#203956", "#213F66",
            "#A7C8FB", "#C9DBFF", "#0C2038", "#9FE3D7", "#143D45", "#F5BD9C", "#483341",
        ]
    } else {
        [
            "#F5F8FC", "#FFFFFF", "#192D48", "#536882", "#DCE6F1", "#AEC2DE", "#EDF3FB", "#E3EDF9",
            "#345F99", "#244E85", "#FFFFFF", "#14665B", "#DFF3EF", "#963D27", "#FCEAE0",
        ]
    };
    let keys = [
        "@base",
        "@surface",
        "@ink",
        "@muted",
        "@edge",
        "@strong",
        "@over",
        "@selection",
        "@accent",
        "@focus",
        "@onaccent",
        "@green",
        "@softgreen",
        "@warning",
        "@softwarn",
    ];
    keys.into_iter()
        .zip(colors)
        .fold(include_str!("host.css").to_string(), |css, (key, value)| {
            css.replace(key, value)
        })
}

impl Host {
    fn new(app: &gtk::Application) -> Rc<Self> {
        let window = gtk::ApplicationWindow::builder()
            .title("Nautical Host")
            .default_width(946)
            .default_height(704)
            .application(app)
            .build();
        window.add_css_class("host");
        window.set_icon_name(Some("org.nautical.Host"));
        let provider = gtk::CssProvider::new();
        let theme = theme_path();
        let dark = theme.as_deref().and_then(dark_theme).unwrap_or(false);
        provider.load_from_string(&stylesheet(dark));
        gtk::style_context_add_provider_for_display(
            &gtk::prelude::WidgetExt::display(&window),
            &provider,
            gtk::STYLE_PROVIDER_PRIORITY_APPLICATION,
        );
        let header = gtk::HeaderBar::new();
        header.set_decoration_layout(Some(":minimize,maximize,close"));
        let title = gtk::Label::new(Some("Nautical Host"));
        title.add_css_class("strong");
        header.set_title_widget(Some(&title));
        let manual = action("accessories-dictionary-symbolic", "Handbook", "flat");
        manual.set_sensitive(Link::Handbook.available());
        if !manual.is_sensitive() {
            manual.set_tooltip_text(Some(
                "Install the Nautical handbook to read the local guide.",
            ));
        }
        header.pack_start(&manual);
        let refresh = action("view-refresh-symbolic", "Refresh", "flat");
        refresh.set_tooltip_text(Some(
            "Read local status again. Docker counts require a separate click.",
        ));
        let busy = gtk::Spinner::new();
        header.pack_end(&refresh);
        header.pack_end(&busy);
        window.set_titlebar(Some(&header));
        let shell = column(0);
        let nav = row(4);
        nav.add_css_class("tabs");
        let tabs = Pane::ALL
            .into_iter()
            .map(|p| {
                let b = button(p.title(), "tab");
                nav.append(&b);
                (p, b)
            })
            .collect::<Vec<_>>();
        let spacer = column(0);
        spacer.set_hexpand(true);
        nav.append(&spacer);
        let timestamp = gtk::Label::new(None);
        timestamp.add_css_class("status");
        timestamp.set_ellipsize(gtk::pango::EllipsizeMode::End);
        nav.append(&timestamp);
        shell.append(&nav);
        let message = label("", "message");
        message.set_visible(false);
        shell.append(&message);
        let content = column(14);
        content.set_margin_start(23);
        content.set_margin_end(23);
        content.set_margin_top(20);
        content.set_margin_bottom(23);
        let scroll = gtk::ScrolledWindow::builder()
            .vexpand(true)
            .hexpand(true)
            .hscrollbar_policy(gtk::PolicyType::Never)
            .child(&content)
            .build();
        shell.append(&scroll);
        window.set_child(Some(&shell));
        let host = Rc::new(Self {
            window,
            content,
            scroll,
            busy,
            refresh,
            tabs,
            active: Cell::new(Pane::Overview),
            data: RefCell::new(None),
            timestamp,
            message,
            provider,
            dark: Cell::new(dark),
            watch: RefCell::new(None),
        });
        host.connect(&host.refresh, Self::update);
        host.connect(&manual, |h| h.open(Link::Handbook));
        for (p, b) in &host.tabs {
            let target = *p;
            host.connect(b, move |h| h.show(target));
        }
        if let Some(path) = theme {
            host.follow_theme(path);
        }
        let keys = gtk::EventControllerKey::new();
        let weak = Rc::downgrade(&host);
        keys.connect_key_pressed(move |_, k, _, mods| {
            if let Some(host) = weak.upgrade() {
                if k == gtk::gdk::Key::F5
                    || (k == gtk::gdk::Key::r
                        && mods.contains(gtk::gdk::ModifierType::CONTROL_MASK))
                {
                    host.update();
                    return glib::Propagation::Stop;
                }
                if k == gtk::gdk::Key::F1 {
                    host.open(Link::Handbook);
                    return glib::Propagation::Stop;
                }
            }
            glib::Propagation::Proceed
        });
        host.window.add_controller(keys);
        host.show(Pane::Overview);
        host.update();
        host
    }
    fn connect(self: &Rc<Self>, button: &gtk::Button, f: impl Fn(&Rc<Self>) + 'static) {
        let weak = Rc::downgrade(self);
        button.connect_clicked(move |_| {
            if let Some(host) = weak.upgrade() {
                f(&host);
            }
        });
    }
    fn open(&self, link: Link) {
        self.message.set_visible(false);
        if link.launch().is_err() {
            self.message.set_text("The requested local launcher is unavailable. Check the corresponding Nautical package.");
            self.message.set_visible(true);
        }
    }
    fn follow_theme(self: &Rc<Self>, path: PathBuf) {
        let Ok(watch) = gio::File::for_path(&path)
            .monitor_file(gio::FileMonitorFlags::NONE, None::<&gio::Cancellable>)
        else {
            return;
        };
        let weak = Rc::downgrade(self);
        watch.connect_changed(move |_, _, _, _| {
            if let Some(host) = weak.upgrade()
                && let Some(dark) = dark_theme(&path)
                && host.dark.replace(dark) != dark
            {
                host.provider.load_from_string(&stylesheet(dark));
                if host.active.get() == Pane::Overview {
                    host.show(Pane::Overview);
                }
            }
        });
        self.watch.replace(Some(watch));
    }
    fn update(self: &Rc<Self>) {
        if !self.refresh.is_sensitive() {
            return;
        }
        self.refresh.set_sensitive(false);
        self.busy.start();
        self.message.set_visible(false);
        self.timestamp.set_text("Refreshing…");
        let weak = Rc::downgrade(self);
        glib::spawn_future_local(async move {
            let result = gio::spawn_blocking(Overview::collect).await;
            let Some(host) = weak.upgrade() else {
                return;
            };
            host.busy.stop();
            host.refresh.set_sensitive(true);
            if let Ok(data) = result {
                let stamp = glib::DateTime::now_local()
                    .ok()
                    .and_then(|dt| dt.format("%H:%M:%S").ok())
                    .map(|s| s.to_string())
                    .unwrap_or_default();
                if stamp.is_empty() {
                    host.timestamp.set_text("Updated");
                } else {
                    host.timestamp.set_text(&format!("As of {stamp}"));
                }
                host.data.replace(Some(data));
                host.show(host.active.get());
            } else {
                host.timestamp.set_text("Refresh failed");
                host.data.replace(None);
                clear(&host.content);
                host.content
                    .append(&stripe("The local check did not finish. Refresh to retry."));
            }
        });
    }
    fn show(self: &Rc<Self>, selected: Pane) {
        self.active.set(selected);
        self.message.set_visible(false);
        for (page, button) in &self.tabs {
            if selected == *page {
                button.add_css_class("current");
            } else {
                button.remove_css_class("current");
            }
        }
        clear(&self.content);
        let data = self.data.borrow();
        if let Some(data) = data.as_ref() {
            pages::render(self, data, selected);
        } else {
            self.content.append(&crate::art::banner(
                "Reading local status…",
                self.dark.get(),
            ));
            self.content.append(&stripe("Checking resource use and installed services. Docker containers are read only by request."));
        }
        self.scroll.vadjustment().set_value(0.);
    }
}

pub fn run() -> glib::ExitCode {
    glib::set_application_name("Nautical Host");
    glib::set_prgname(Some("org.nautical.Host"));
    let app = gtk::Application::builder()
        .application_id("org.nautical.Host")
        .build();
    let live: RefCell<Option<Rc<Host>>> = RefCell::new(None);
    app.connect_activate(move |app| {
        let mut live = live.borrow_mut();
        let host = live.get_or_insert_with(|| Host::new(app));
        host.window.present();
    });
    app.run_with_args(&["nautical-host"])
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn supported_session_themes() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("theme.toml");
        for (value, expected) in [
            ("light", Some(false)),
            ("twilight", Some(true)),
            ("invalid", None),
        ] {
            fs::write(&path, format!("active = '{value}'")).unwrap();
            assert_eq!(dark_theme(&path), expected);
        }
        assert!(!stylesheet(false).contains('@'));
        assert!(!stylesheet(true).contains('@'));
    }
}
