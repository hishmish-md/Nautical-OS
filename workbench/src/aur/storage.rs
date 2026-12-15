//! Private, create-only AUR state. All callers use fixed names below the user's config root.
use std::fs::{self, Metadata, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Component, Path, PathBuf};

#[cfg(target_os = "linux")]
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};

fn unsafe_path() -> io::Error {
    io::Error::new(io::ErrorKind::PermissionDenied, "unsafe AUR storage")
}

fn check_directory(info: &Metadata, leaf: bool, private: bool) -> io::Result<()> {
    if !info.is_dir() || linked(info) {
        return Err(unsafe_path());
    }
    #[cfg(target_os = "linux")]
    {
        let ours = info.uid() == super::effective_uid();
        // A root-owned sticky ancestor permits isolated test directories in /tmp.
        let sticky = !leaf && info.uid() == 0 && info.mode() & 0o1000 != 0;
        if !(ours || (!leaf && info.uid() == 0))
            || (!sticky && info.mode() & 0o022 != 0)
            || (leaf && private && info.mode() & 0o7777 != 0o700)
        {
            return Err(unsafe_path());
        }
    }
    #[cfg(not(target_os = "linux"))]
    let _ = (leaf, private);
    Ok(())
}

fn linked(info: &Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        info.file_attributes() & 0x400 != 0 // Also reject junctions.
    }
    #[cfg(not(windows))]
    info.is_symlink()
}

fn check_file(info: &Metadata, private: bool, cap: usize) -> io::Result<()> {
    if !info.is_file() || linked(info) || info.len() > cap as u64 {
        return Err(unsafe_path());
    }
    #[cfg(target_os = "linux")]
    {
        let mode = info.mode() & 0o7777;
        // Earlier Workbench versions created opt-in markers with the user's umask.
        let legacy = !private && matches!(mode, 0o640 | 0o644);
        if info.uid() != super::effective_uid() || info.nlink() != 1 || (mode != 0o600 && !legacy) {
            return Err(unsafe_path());
        }
    }
    #[cfg(not(target_os = "linux"))]
    let _ = private;
    Ok(())
}

struct Target {
    path: PathBuf,
    // Every Linux operation stays relative to a pinned parent even if it is renamed.
    #[cfg(target_os = "linux")]
    _parent: fs::File,
}

fn target(path: &Path, create: bool, private: bool) -> io::Result<Target> {
    let parent = path.parent().ok_or_else(unsafe_path)?;
    if !path.is_absolute()
        || parent.parent().is_none()
        || path.components().any(|c| c == Component::ParentDir)
    {
        return Err(unsafe_path());
    }
    let mut current = PathBuf::new();
    #[cfg(target_os = "linux")]
    let mut anchor = None;
    let mut parts = parent.components().peekable();
    while let Some(part) = parts.next() {
        current.push(part.as_os_str());
        if !matches!(part, Component::Normal(_)) {
            continue;
        }
        if create
            && fs::symlink_metadata(&current).is_err_and(|e| e.kind() == io::ErrorKind::NotFound)
        {
            #[cfg(target_os = "linux")]
            let creation = fs::DirBuilder::new().mode(0o700).create(&current);
            #[cfg(not(target_os = "linux"))]
            let creation = fs::create_dir(&current);
            match creation {
                Ok(()) => {}
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
                Err(e) => return Err(e),
            }
        }
        #[cfg(target_os = "linux")]
        {
            use std::os::fd::AsRawFd;
            // Linux x86_64 O_PATH | O_DIRECTORY | O_NOFOLLOW.
            let dir = OpenOptions::new()
                .read(true)
                .custom_flags(0o10000000 | 0o200000 | 0o400000)
                .open(&current)?;
            check_directory(&dir.metadata()?, parts.peek().is_none(), private)?;
            current = PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()));
            anchor = Some(dir);
        }
        #[cfg(not(target_os = "linux"))]
        check_directory(
            &fs::symlink_metadata(&current)?,
            parts.peek().is_none(),
            private,
        )?;
    }
    Ok(Target {
        path: current.join(path.file_name().ok_or_else(unsafe_path)?),
        #[cfg(target_os = "linux")]
        _parent: anchor.ok_or_else(unsafe_path)?,
    })
}

fn read_existing(file: &Target, private: bool, cap: usize) -> io::Result<Vec<u8>> {
    let before = fs::symlink_metadata(&file.path)?;
    check_file(&before, private, cap)?;
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(target_os = "linux")]
    options.custom_flags(0o400000 | 0o4000 | 0o400); // O_NOFOLLOW | O_NONBLOCK | O_NOCTTY
    let input = options.open(&file.path)?;
    let opened = input.metadata()?;
    check_file(&opened, private, cap)?;
    #[cfg(target_os = "linux")]
    if (before.dev(), before.ino()) != (opened.dev(), opened.ino()) {
        return Err(unsafe_path());
    }
    let mut data = Vec::new();
    input.take(cap as u64 + 1).read_to_end(&mut data)?;
    if data.len() as u64 != opened.len() || data.len() > cap {
        return Err(unsafe_path());
    }
    Ok(data)
}

pub(super) fn read(path: &Path, private: bool, cap: usize) -> Result<Option<Vec<u8>>, String> {
    match target(path, false, private).and_then(|file| read_existing(&file, private, cap)) {
        Ok(data) => Ok(Some(data)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!("Refusing unsafe or inaccessible AUR state. Check ownership, permissions and links ({e}).")),
    }
}

pub(super) fn publish(path: &Path, private: bool, data: &[u8]) -> Result<(), String> {
    // The real baseline store relies on the Linux permission and descriptor checks above.
    #[cfg(not(any(target_os = "linux", test)))]
    if private {
        return Err("Private AUR baselines require Nautical Linux.".into());
    }
    let dest = target(path, true, private)
        .map_err(|e| format!("Cannot open a private AUR directory ({e})."))?;
    let temp = dest
        .path
        .with_file_name(format!(".pending-{}", std::process::id()));
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(target_os = "linux")]
    options.mode(0o600);
    let mut file = options
        .open(&temp)
        .map_err(|e| format!("Cannot create private AUR staging file ({e})."))?;
    let action = || -> io::Result<()> {
        check_file(&file.metadata()?, true, 0)?;
        file.write_all(data)?;
        file.sync_all()?;
        drop(file);
        // Link only a complete file. This fails atomically if the destination exists.
        fs::hard_link(&temp, &dest.path)
    };
    let result = action();
    fs::remove_file(&temp)
        .map_err(|_| "AUR staging cleanup failed. Inspect the private directory.")?;
    result.map_err(|e| {
        format!("AUR file could not be saved. Existing files are never replaced ({e}).")
    })
}

pub(super) fn remove_opt_in(path: &Path) -> Result<bool, String> {
    let Some(data) = read(path, false, 4096)? else {
        return Ok(false);
    };
    if !super::known_marker(&data) {
        return Err(
            "Unrecognized opt-in marker. Review is disabled. The file was left untouched.".into(),
        );
    }
    let dest = target(path, false, false).map_err(|_| "Unsafe opt-in path.")?;
    fs::remove_file(dest.path).map_err(|_| "Could not remove the opt-in marker.")?;
    Ok(true)
}
