//! Private project folder selection. Do not add choices to a recent-files
//! database or resolve symlinks through a file-manager portal.
use crate::widgets::*;
use gtk::{gdk, gio, glib, prelude::*};
use std::{
    cell::RefCell,
    fs::{self, File, OpenOptions},
    io,
    os::{fd::AsRawFd, unix::fs::OpenOptionsExt},
    path::{Component, Path, PathBuf},
    rc::Rc,
};

fn usable(text: &str) -> bool {
    !text
        .chars()
        .any(|c| c.is_control() || matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'))
}

fn handle(file: &File) -> PathBuf {
    Path::new("/proc/self/fd").join(file.as_raw_fd().to_string())
}

fn directories(path: &Path) -> io::Result<(Vec<String>, bool)> {
    if !path.is_absolute() || !path.to_str().is_some_and(|s| s.len() < 4096 && usable(s)) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    // Anchor each name to a directory already opened without following a
    // link. A concurrent rename cannot redirect the next lookup via a link.
    let mut folder = File::open("/")?;
    for part in path.components() {
        let name = match part {
            Component::RootDir => continue,
            Component::Normal(name) => name,
            _ => return Err(io::ErrorKind::InvalidInput.into()),
        };
        folder = OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_PATH | libc::O_DIRECTORY | libc::O_NOFOLLOW)
            .open(handle(&folder).join(name))?;
    }
    let mut names = Vec::new();
    let mut partial = false;
    for (index, item) in fs::read_dir(handle(&folder))?.enumerate() {
        if index == 4096 || names.len() == 200 {
            partial = true;
            break;
        }
        let Ok(item) = item else { continue };
        if !item.file_type().is_ok_and(|ty| ty.is_dir()) {
            continue;
        }
        if let Ok(name) = item.file_name().into_string()
            && !name.starts_with('.')
            && usable(&name)
        {
            names.push(name);
        }
    }
    names.sort_by_cached_key(|s| s.to_lowercase());
    Ok((names, partial))
}

struct Picker {
    home: PathBuf,
    path: glib::WeakRef<gtk::Entry>,
    location: RefCell<Option<PathBuf>>,
    folders: glib::WeakRef<gtk::Box>,
    hint: gtk::Label,
    preview: glib::WeakRef<gtk::Button>,
}

impl Picker {
    fn browse(self: &Rc<Self>, folder: PathBuf) {
        let (Some(list), Some(input), Some(confirm)) = (
            self.folders.upgrade(),
            self.path.upgrade(),
            self.preview.upgrade(),
        ) else {
            return;
        };
        if !input.is_editable() {
            return;
        }
        self.location.take();
        input.set_editable(false);
        confirm.set_sensitive(false);
        clear(&list);
        input.set_text(folder.to_str().unwrap_or_default());
        input.set_position(-1);
        self.hint.set_text("Listing folders…");
        let view = self.clone();
        glib::spawn_future_local(async move {
            let path = folder.clone();
            let result = gio::spawn_blocking(move || directories(&path)).await;
            input.set_editable(true);
            let Ok(Ok((names, partial))) = result else {
                view.hint.set_text(
                    "Cannot open this folder. Enter an absolute local path without symbolic links.",
                );
                return;
            };
            let selectable = folder != view.home && folder.parent().is_some();
            view.hint.set_text(if partial {
                "Some folders are hidden. Enter an absolute path to go directly to your project."
            } else if !selectable {
                "Open a project folder below. Home and the filesystem root cannot be selected."
            } else {
                "Preview the current folder or open a subfolder. Hidden folders and links are omitted."
            });
            confirm.set_sensitive(selectable);
            if selectable {
                view.location.replace(Some(folder.clone()));
            }
            if names.is_empty() {
                list.append(&label("No visible subfolders.", "muted"));
            }
            for name in names {
                let item = button("", "flat");
                let content = row(10);
                content.append(&icon("folder-symbolic"));
                let label = one_line(&name, "");
                label.set_hexpand(true);
                content.append(&label);
                content.append(&icon("go-next-symbolic"));
                item.set_child(Some(&content));
                let next = folder.join(name);
                let view = view.clone();
                item.connect_clicked(move |_| view.browse(next.clone()));
                list.append(&item);
            }
            if let Some(view) = list
                .ancestor(gtk::ScrolledWindow::static_type())
                .and_downcast::<gtk::ScrolledWindow>()
            {
                view.vadjustment().set_value(0.);
            }
        });
    }
}

pub(super) fn pick(parent: &gtk::ApplicationWindow, chosen: impl FnOnce(PathBuf) + 'static) {
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .unwrap_or_else(|| PathBuf::from("/"));
    let window = gtk::Window::builder()
        .title("Project folder")
        .transient_for(parent)
        .modal(true)
        .destroy_with_parent(true)
        .default_width(560)
        .default_height(430)
        .build();
    window.add_css_class("nautical");
    let header = gtk::HeaderBar::new();
    header.set_show_title_buttons(false);
    let cancel = button("Cancel", "");
    let preview = button("Preview this folder", "primary");
    header.pack_start(&cancel);
    header.pack_end(&preview);
    window.set_titlebar(Some(&header));
    let body = column(12);
    margin(&body, 18, 18);
    let location = row(8);
    let start = icon_button("user-home-symbolic", "Home folder");
    let up = icon_button("go-up-symbolic", "Parent folder");
    let path = entry("Absolute folder path");
    path.set_input_hints(gtk::InputHints::PRIVATE | gtk::InputHints::NO_SPELLCHECK);
    let go = button("Go", "");
    for button in [&start, &up, &go] {
        path.bind_property("editable", button, "sensitive")
            .sync_create()
            .build();
    }
    location.append(&start);
    location.append(&up);
    location.append(&path);
    location.append(&go);
    let folders = column(3);
    let scroll = scroller(&folders);
    scroll.add_css_class("master");
    let hint = label("", "muted");
    body.append(&location);
    body.append(&hint);
    body.append(&scroll);
    window.set_child(Some(&body));
    let picker = Rc::new(Picker {
        home: home.clone(),
        path: path.downgrade(),
        location: RefCell::new(None),
        folders: folders.downgrade(),
        hint,
        preview: preview.downgrade(),
    });
    let view = picker.clone();
    start.connect_clicked(move |_| view.browse(view.home.clone()));
    let view = picker.clone();
    let field = path.downgrade();
    up.connect_clicked(move |_| {
        if let Some(field) = field.upgrade()
            && let Some(parent) = Path::new(field.text().as_str()).parent()
        {
            view.browse(parent.to_path_buf());
        }
    });
    let view = picker.clone();
    path.connect_changed(move |_| {
        view.location.take();
        if let Some(b) = view.preview.upgrade() {
            b.set_sensitive(false);
        }
        view.hint.set_text("Press Enter or Go to open this folder.");
    });
    let field = path.downgrade();
    go.connect_clicked(move |_| {
        if let Some(field) = field.upgrade() {
            field.emit_activate();
        }
    });
    let view = picker.clone();
    path.connect_activate(move |field| view.browse(PathBuf::from(field.text().as_str())));
    let weak = window.downgrade();
    cancel.connect_clicked(move |_| {
        if let Some(window) = weak.upgrade() {
            window.close();
        }
    });
    let view = picker.clone();
    let weak = window.downgrade();
    let callback = RefCell::new(Some(chosen));
    preview.connect_clicked(move |_| {
        if let Some(path) = view.location.take()
            && let Some(chosen) = callback.take()
        {
            if let Some(window) = weak.upgrade() {
                window.close();
            }
            chosen(path);
        }
    });
    let keys = gtk::EventControllerKey::new();
    let weak = window.downgrade();
    keys.connect_key_pressed(move |_, key, _, _| {
        if key == gdk::Key::Escape
            && let Some(window) = weak.upgrade()
        {
            window.close();
            return glib::Propagation::Stop;
        }
        glib::Propagation::Proceed
    });
    window.add_controller(keys);
    window.present();
    picker.browse(home);
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    #[test]
    fn picker_omits_links_and_never_traverses_their_children() {
        let base = tempfile::tempdir().unwrap();
        let folder = base.path();
        fs::create_dir_all(folder.join("Workspace/Child")).unwrap();
        fs::create_dir(folder.join(".private")).unwrap();
        fs::write(folder.join("ordinary-file"), "irrelevant").unwrap();
        symlink(folder.join("Workspace"), folder.join("alias")).unwrap();
        assert_eq!(
            directories(folder).unwrap(),
            (vec!["Workspace".to_string()], false)
        );
        assert!(directories(&folder.join("alias")).is_err());
        assert!(directories(&folder.join("alias/Child")).is_err());
        assert!(directories(&folder.join("Workspace/../Workspace")).is_err());
        assert!(directories(Path::new("relative")).is_err());
        assert!(
            directories(&folder.join("Workspace/Child"))
                .unwrap()
                .0
                .is_empty()
        );
    }
}
