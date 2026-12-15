//! Directory-only Linux traversal. Pin each component by file descriptor so a
//! concurrent rename or symlink swap cannot redirect subsequent lookups.
use super::Inventory;
use anyhow::{Result, ensure};
use std::{
    collections::BTreeSet,
    ffi::{CStr, CString},
    fs::File,
    io,
    os::{
        fd::{AsRawFd, FromRawFd, IntoRawFd, RawFd},
        unix::{ffi::OsStrExt, fs::MetadataExt},
    },
    path::{Component, Path, PathBuf},
};

const ROOT_ENTRIES: usize = 512;
const CHILD_ENTRIES: usize = 128;
const TOTAL_ENTRIES: usize = 2048;
const MAX_DIRS: usize = 32;
type Identity = (u64, u64);

fn identity(dir: &File) -> io::Result<Identity> {
    let m = dir.metadata()?;
    Ok((m.dev(), m.ino()))
}

fn open_child(parent: RawFd, name: &CStr, traverse: bool) -> io::Result<File> {
    // One literal component per call. Traversal below the explicitly chosen
    // directory also blocks mounts (including bind mounts on the same device).
    // SAFETY: open_how contains only integers. Linux requires zeroed extension fields.
    let mut how: libc::open_how = unsafe { std::mem::zeroed() };
    how.flags = (libc::O_DIRECTORY
        | libc::O_CLOEXEC
        | libc::O_NOFOLLOW
        | if traverse {
            libc::O_RDONLY | libc::O_NONBLOCK
        } else {
            libc::O_PATH
        }) as u64;
    how.resolve = libc::RESOLVE_BENEATH | libc::RESOLVE_NO_SYMLINKS;
    if traverse {
        how.resolve |= libc::RESOLVE_NO_XDEV;
    }
    // SAFETY: The name is a live NUL-terminated component. The kernel reads a
    // properly initialized open_how of the supplied size, returning an owned fd.
    let fd = unsafe {
        libc::syscall(
            libc::SYS_openat2,
            parent,
            name.as_ptr(),
            &how,
            std::mem::size_of_val(&how),
        )
    };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: The successful openat2 returned a new descriptor.
    Ok(unsafe { File::from_raw_fd(fd as RawFd) })
}

fn pin(path: &Path, ancestors: &mut BTreeSet<Identity>) -> io::Result<File> {
    let mut dir = File::open("/")?;
    ancestors.insert(identity(&dir)?);
    for component in path.components() {
        if let Component::Normal(raw) = component {
            let name = CString::new(raw.as_bytes())?;
            dir = open_child(dir.as_raw_fd(), &name, false)?;
            ancestors.insert(identity(&dir)?);
        }
    }
    Ok(dir)
}

fn private(name: &[u8]) -> bool {
    matches!(
        name,
        b"secrets"
            | b"secret"
            | b"credentials"
            | b"keys"
            | b"private"
            | b"backups"
            | b"passwords"
            | b"vault"
    ) || name.starts_with(b".")
}

fn normalize(path: &Path) -> Option<PathBuf> {
    let bytes = path.as_os_str().as_bytes();
    if bytes.is_empty() || bytes.len() > 4095 || bytes.iter().any(u8::is_ascii_control) {
        return None;
    }
    let full = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir().ok()?.join(path)
    };
    if full.as_os_str().as_bytes().len() > 4095 {
        return None;
    }
    let mut parts = Vec::new();
    for c in full.components() {
        match c {
            Component::RootDir | Component::CurDir => {}
            Component::Normal(n) => {
                if parts.len() == 48 {
                    return None;
                }
                parts.push(n.as_bytes().to_ascii_lowercase());
            }
            _ => return None,
        }
    }
    if parts.len() < 2 {
        return None;
    }
    // A temporary workspace may be created below a private mktemp directory.
    // Descendants still face the same policy as any selected project.
    if parts.iter().enumerate().any(|(index, p)| {
        private(p)
            && !(index == 1 && parts[0] == b"tmp" && parts.len() > 2 && p.starts_with(b".tmp"))
    }) {
        return None;
    }
    if matches!(
        &parts[0][..],
        b"proc"
            | b"sys"
            | b"dev"
            | b"run"
            | b"usr"
            | b"etc"
            | b"boot"
            | b"var"
            | b"bin"
            | b"sbin"
            | b"lib"
            | b"lib64"
            | b"efi"
    ) || parts[0] == b"home" && parts.len() < 3
        || parts.len() <= 4 && parts.iter().any(|p| p == b"users")
    {
        return None;
    }
    Some(full.components().collect())
}

pub(super) fn inspect(path: &Path, home: &Path) -> Result<(Inventory, Identity)> {
    let chosen = normalize(path).ok_or_else(|| {
        anyhow::anyhow!("Choose a specific project directory outside system or private folders. Avoid parent traversal")
    })?;
    ensure!(
        home.is_absolute()
            && home.components().count() <= 50
            && !home.components().any(|c| c == Component::ParentDir),
        "Home directory unavailable"
    );
    ensure!(
        !home.starts_with(&chosen),
        "Select one project, outside the home root and its ancestors"
    );
    if let Ok(relative) = chosen.strip_prefix(home)
        && relative.components().count() == 1
        && matches!(
            relative
                .as_os_str()
                .as_bytes()
                .to_ascii_lowercase()
                .as_slice(),
            b"downloads"
                | b"documents"
                | b"desktop"
                | b"pictures"
                | b"music"
                | b"videos"
                | b"public"
                | b"projects"
                | b"workspace"
                | b"repos"
        )
    {
        anyhow::bail!("Choose a single project within this collection");
    }
    let mut scan = Scan {
        seen: BTreeSet::new(),
        dirs_left: MAX_DIRS,
        entries_left: TOTAL_ENTRIES,
        result: Inventory::default(),
    };
    let unavailable = |_: io::Error| {
        anyhow::anyhow!(
            "Cannot open this directory safely. Select a readable local directory without symlinks"
        )
    };
    pin(home, &mut scan.seen).map_err(unavailable)?;
    let root = pin(&chosen, &mut BTreeSet::new()).map_err(unavailable)?;
    let id = identity(&root).map_err(unavailable)?;
    ensure!(
        scan.seen.insert(id),
        "Choose a project separate from the home root and its ancestors"
    );
    let dir = open_child(root.as_raw_fd(), c".", true).map_err(unavailable)?;
    scan.visit(dir, Kind::Root).map_err(unavailable)?;
    Ok((scan.result, id))
}

// fdopendir owns its descriptor until closedir. No path lookups through /proc.
struct Entries(*mut libc::DIR);
impl Entries {
    fn open(dir: File) -> io::Result<Self> {
        let fd = dir.into_raw_fd();
        // SAFETY: fd is a live, exclusively owned, readable directory.
        let stream = unsafe { libc::fdopendir(fd) };
        if stream.is_null() {
            let err = io::Error::last_os_error();
            // SAFETY: fdopendir did not take ownership on failure.
            drop(unsafe { File::from_raw_fd(fd) });
            return Err(err);
        }
        Ok(Self(stream))
    }
    fn next(&mut self) -> io::Result<Option<(&CStr, u8)>> {
        // SAFETY: the stream remains live and exclusively borrowed until the
        // returned name is dropped. readdir names are NUL-terminated on Linux.
        unsafe {
            *libc::__errno_location() = 0;
            let entry = libc::readdir(self.0);
            if entry.is_null() {
                let err = io::Error::last_os_error();
                return if err.raw_os_error() == Some(0) {
                    Ok(None)
                } else {
                    Err(err)
                };
            }
            Ok(Some((
                CStr::from_ptr((*entry).d_name.as_ptr()),
                (*entry).d_type,
            )))
        }
    }
}
impl Drop for Entries {
    fn drop(&mut self) {
        // SAFETY: fdopendir succeeded and this is the stream's sole owner.
        unsafe {
            libc::closedir(self.0);
        }
    }
}

#[derive(Clone, Copy, Eq, Ord, PartialEq, PartialOrd)]
enum Kind {
    Root,
    Github,
    Circle,
    Buildkite,
    Component,
    Group,
}

fn branch(kind: Kind, name: &str) -> Option<Kind> {
    match kind {
        Kind::Root => match name {
            ".github" => Some(Kind::Github),
            ".circleci" => Some(Kind::Circle),
            ".buildkite" => Some(Kind::Buildkite),
            "apps" | "services" | "crates" | "packages" | "modules" | "libs" => Some(Kind::Group),
            "src" | "app" | "assistant" | "runtime" | "training" | "server" | "backend"
            | "frontend" | "client" | "web" | "api" | "cli" | "core" | "tools" | "infra"
            | "deploy" | "deployment" | "packaging" | "tests" | "test" | "docs" | "docker"
            | "k8s" | "helm" => Some(Kind::Component),
            _ => None,
        },
        Kind::Group
            if name.len() <= 64
                && !private(name.as_bytes())
                && name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
                && !matches!(
                    name,
                    "node_modules"
                        | "vendor"
                        | "cache"
                        | "build"
                        | "dist"
                        | "target"
                        | "out"
                        | "generated"
                        | "venv"
                        | "__pycache__"
                ) =>
        {
            Some(Kind::Component)
        }
        _ => None,
    }
}

struct Scan {
    seen: BTreeSet<Identity>,
    dirs_left: usize,
    entries_left: usize,
    result: Inventory,
}

impl Scan {
    fn visit(&mut self, dir: File, kind: Kind) -> io::Result<()> {
        self.dirs_left -= 1;
        let fd = dir.as_raw_fd();
        let mut stream = Entries::open(dir)?;
        let mut local = if kind == Kind::Root {
            ROOT_ENTRIES
        } else {
            CHILD_ENTRIES
        };
        let mut children = Vec::new();
        while let Some((entry, ty)) = stream.next()? {
            let raw = entry.to_bytes();
            if matches!(raw, b"." | b"..") {
                continue;
            }
            if self.entries_left == 0 || local == 0 {
                self.result.truncated = true;
                break;
            }
            local -= 1;
            self.entries_left -= 1;
            if !raw.is_ascii() || raw.iter().any(u8::is_ascii_control) {
                continue;
            }
            let name = entry.to_str().expect("ASCII entry").to_ascii_lowercase();
            match (ty, kind, name.as_str()) {
                (libc::DT_UNKNOWN, _, _) => self.result.truncated = true,
                (libc::DT_DIR, Kind::Github, "workflows") => {
                    self.result.ci.insert("GitHub Actions");
                }
                (libc::DT_REG, Kind::Circle, "config.yml" | "config.yaml") => {
                    self.result.ci.insert("CircleCI");
                }
                (libc::DT_REG, Kind::Buildkite, "pipeline.yml" | "pipeline.yaml") => {
                    self.result.ci.insert("Buildkite");
                }
                (libc::DT_REG, Kind::Root | Kind::Component | Kind::Group, name) => {
                    if !name.starts_with('.')
                        || matches!(name, ".gitlab-ci.yml" | ".gitlab-ci.yaml" | ".travis.yml")
                    {
                        self.result.file(name);
                    }
                }
                (libc::DT_DIR, Kind::Root | Kind::Component | Kind::Group, name) => {
                    self.result.directory(name);
                    if let Some(child) = branch(kind, name) {
                        children.push((child, entry.to_owned()));
                    }
                }
                _ => {} // Symlinks, sockets, pipes, device nodes and unrelated entries.
            }
        }
        children.sort_unstable();
        for (child, name) in children {
            if self.entries_left == 0 || self.dirs_left == 0 {
                self.result.truncated = true;
                break;
            }
            let mut visit = || -> io::Result<()> {
                let dir = open_child(fd, &name, true)?;
                if self.seen.insert(identity(&dir)?) {
                    self.visit(dir, child)?;
                }
                Ok(())
            };
            if visit().is_err() {
                self.result.truncated = true;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn root_limit_marks_partial_only_when_another_entry_exists() -> Result<()> {
        let home = tempfile::tempdir()?;
        let dir = home.path().join("bounded");
        fs::create_dir(&dir)?;
        for n in 0..ROOT_ENTRIES {
            fs::write(dir.join(format!("item{n}")), "")?;
        }
        assert!(!inspect(&dir, home.path())?.0.truncated);
        fs::write(dir.join("one_more"), "")?;
        assert!(inspect(&dir, home.path())?.0.truncated);
        Ok(())
    }

    #[test]
    fn aggregate_entry_and_directory_limits_stop_in_workspace_groups() -> Result<()> {
        let home = tempfile::tempdir()?;
        let dir = home.path().join("bounded");
        let packages = dir.join("packages");
        for n in 0..MAX_DIRS {
            fs::create_dir_all(packages.join(format!("member{n}")))?;
        }
        fs::create_dir_all(packages.join("z-last"))?;
        fs::write(packages.join("z-last/Cargo.toml"), "")?;
        let result = inspect(&dir, home.path())?.0;
        assert!(result.truncated);
        assert!(result.manifests.is_empty());
        let mut scan = Scan {
            seen: BTreeSet::new(),
            dirs_left: MAX_DIRS,
            entries_left: 2,
            result: Inventory::default(),
        };
        scan.visit(File::open(&dir)?, Kind::Root)?;
        assert!(scan.result.truncated);
        assert_eq!(scan.entries_left, 0);
        assert_eq!(scan.dirs_left, MAX_DIRS - 2);
        Ok(())
    }

    #[test]
    fn deny_unsafe_or_impractical_selections_before_opening() {
        for path in [
            "/",
            "/tmp",
            "/home/example",
            "/home/example/../other",
            "/tmp/projects/.ssh",
            "/run/user/project",
            "/dev/test",
            "/etc/systemd",
            "/home/example/credentials",
            "/proc/self/fd",
            "/tmp/root/control\n",
            &format!("/tmp/{}", "a/".repeat(49)),
        ] {
            assert!(normalize(Path::new(path)).is_none());
        }
        assert!(normalize(Path::new("/home/example/Projects/one")).is_some());
    }
}
