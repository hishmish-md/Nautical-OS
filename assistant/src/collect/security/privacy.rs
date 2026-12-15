//! Fixed metadata targets only. No directory listing or content reads.
use serde_json::Value;
use std::path::Path;

#[cfg(target_os = "linux")]
mod linux {
    use super::*;
    use crate::host::euid;
    use serde_json::json;
    use std::{
        ffi::CString,
        fs::{File, Metadata},
        io,
        os::{
            fd::{AsRawFd, FromRawFd, RawFd},
            unix::{ffi::OsStrExt, fs::MetadataExt},
        },
        path::Component,
    };

    /// Pin the directory for subsequent lookups. Refuse symlinks in every
    /// component. O_PATH can inspect a FIFO or device without opening it for IO.
    fn pin(parent: Option<&File>, path: &Path) -> io::Result<File> {
        if parent.is_none()
            && (!path.is_absolute()
                || path.components().any(|c| c == Component::ParentDir)
                || path.as_os_str().len() > 4095)
        {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let name = CString::new(path.as_os_str().as_bytes())?;
        // SAFETY: Linux open_how consists of integer fields, all initially zero.
        let mut how: libc::open_how = unsafe { std::mem::zeroed() };
        how.flags = (libc::O_PATH | libc::O_CLOEXEC | libc::O_NOFOLLOW) as u64;
        how.resolve = libc::RESOLVE_NO_SYMLINKS;
        if parent.is_some() {
            how.resolve |= libc::RESOLVE_BENEATH | libc::RESOLVE_NO_XDEV;
        }
        let root = parent.map_or(libc::AT_FDCWD, AsRawFd::as_raw_fd);
        // SAFETY: Both the name and initialized open_how outlive this syscall.
        let fd = unsafe {
            libc::syscall(
                libc::SYS_openat2,
                root,
                name.as_ptr(),
                &how,
                std::mem::size_of_val(&how),
            )
        };
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        // SAFETY: A successful openat2 returns a new, owned descriptor.
        Ok(unsafe { File::from_raw_fd(fd as RawFd) })
    }

    fn expected(m: &Metadata, directory: bool) -> bool {
        m.uid() == euid()
            && if directory {
                m.is_dir()
            } else {
                m.is_file() && m.nlink() == 1
            }
    }

    pub fn check(path: &Path, files: &[&str]) -> Option<Value> {
        let directory = pin(None, path).ok()?;
        let root = directory.metadata().ok()?;
        let mut checked = 1;
        let mut broad = i32::from(root.mode() & 0o077 != 0);
        let mut unexpected = i32::from(!expected(&root, true));
        if unexpected == 0 {
            for file in files {
                let m = match pin(Some(&directory), Path::new(file)) {
                    Ok(item) => item.metadata().ok()?,
                    Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
                    Err(_) => return None,
                };
                checked += 1;
                unexpected += i32::from(!expected(&m, false));
                broad += i32::from(m.mode() & 0o077 != 0);
            }
        }
        Some(json!({"checked":checked,"group_or_other_bits":broad,
            "unexpected_owner_or_type":unexpected}))
    }

    // Saving through private_dir normally tightens a broad directory. Reject
    // that case here, so saving a review cannot also correct its findings.
    pub fn check_destination(path: &Path) -> anyhow::Result<()> {
        let safe = match pin(None, path) {
            Ok(dir) => {
                dir.metadata()
                    .is_ok_and(|m| expected(&m, true) && m.mode() & 0o077 == 0)
                    && match pin(Some(&dir), Path::new("diagnostics.json")) {
                        Ok(file) => file
                            .metadata()
                            .is_ok_and(|m| expected(&m, false) && m.mode() & 0o077 == 0),
                        Err(e) => e.kind() == io::ErrorKind::NotFound,
                    }
            }
            Err(e) => e.kind() == io::ErrorKind::NotFound,
        };
        anyhow::ensure!(
            safe,
            "Cannot safely save here. Review the Nautical data directory and saved report for ownership, access and links. Run without --save to see the checks."
        );
        Ok(())
    }
}
#[cfg(target_os = "linux")]
pub use linux::{check, check_destination};

#[cfg(not(target_os = "linux"))]
pub fn check(_: &Path, _: &[&str]) -> Option<Value> {
    None
}
#[cfg(not(target_os = "linux"))]
pub fn check_destination(_: &Path) -> anyhow::Result<()> {
    Ok(())
}

#[cfg(all(target_os = "linux", test))]
#[test]
fn metadata_prevents_link_traversal_and_rejects_unsafe_save_locations() -> anyhow::Result<()> {
    use std::{
        fs,
        os::unix::fs::{PermissionsExt, symlink},
    };
    let tmp = tempfile::tempdir()?;
    let root = tmp.path();
    let dir = root.join("private");
    fs::create_dir(&dir)?;
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o700))?;
    fs::write(dir.join("unlisted"), "private canary")?;
    let report = dir.join("diagnostics.json");
    let sample = || check(&dir, &["diagnostics.json", "nautical.sqlite3"]).unwrap();
    assert_eq!(sample()["checked"], 1);
    check_destination(&dir)?;
    fs::write(&report, "private canary")?;
    fs::set_permissions(&report, fs::Permissions::from_mode(0o644))?;
    let data = sample();
    assert_eq!(data["checked"], 2);
    assert_eq!(data["group_or_other_bits"], 1);
    assert!(!data.to_string().contains("canary"));
    assert!(check_destination(&dir).is_err());
    fs::set_permissions(&report, fs::Permissions::from_mode(0o600))?;
    check_destination(&dir)?;
    fs::hard_link(&report, root.join("copy"))?;
    assert_eq!(sample()["unexpected_owner_or_type"], 1);
    assert!(check_destination(&dir).is_err());
    fs::remove_file(&report)?;
    symlink(root.join("copy"), &report)?;
    assert_eq!(sample()["unexpected_owner_or_type"], 1);
    assert!(check_destination(&dir).is_err());
    let alias = root.join("alias");
    symlink(&dir, &alias)?;
    assert!(check(&alias.join("unlisted"), &[]).is_none());
    assert!(check_destination(&alias).is_err());
    assert_eq!(fs::read_to_string(root.join("copy"))?, "private canary");
    Ok(())
}
