use super::*;
use crate::aur::{opt_in, opt_out, SOURCE};
use std::fs;
use std::sync::atomic::{AtomicUsize, Ordering};

const PKG: &str = "nautical-example";
const SAMPLE: &[u8] = include_bytes!("../../../tests/fixtures/sample_pkgbuild.txt");
const CONFIRM: &[u8] = b"SAVE nautical-example\n";

// This directory and all mock "network" responses belong to this process.
struct Fixture(PathBuf, AurContext);

impl Fixture {
    fn new() -> Self {
        static ID: AtomicUsize = AtomicUsize::new(0);
        let root = std::env::temp_dir().join(format!(
            "workbench-aur-{}-{}",
            std::process::id(),
            ID.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&root).unwrap();
        let state_file = root.join("config/nautical-workbench/aur-opt-in");
        Self(
            root,
            AurContext {
                is_root: false,
                is_local_tty: true,
                state_file,
            },
        )
    }

    fn path(&self) -> PathBuf {
        location(&self.1, PKG).unwrap()
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn mock_fetch(url: &str) -> Result<Vec<u8>, String> {
    assert_eq!(url, format!("{SOURCE}{PKG}"));
    Ok(SAMPLE.to_vec())
}

fn forbidden(_: &str) -> Result<Vec<u8>, String> {
    panic!("Invalid request must fail before a fetch")
}

#[test]
fn aur_save_and_diff_preserve_reviewed_file_and_opt_in_choice() {
    let f = Fixture::new();
    let mut shown = Vec::new();
    save_with(&f.1, PKG, true, mock_fetch, CONFIRM, &mut shown).unwrap();
    let shown = String::from_utf8(shown).unwrap();
    assert!(shown.find("pkgver=1.2.3").unwrap() < shown.find("Type SAVE").unwrap());
    assert!(!f.1.state_file.exists());
    let saved = fs::read(f.path()).unwrap();
    assert!(saved.ends_with(SAMPLE));
    assert!(save_with(&f.1, PKG, true, forbidden, CONFIRM, io::sink()).is_err());
    assert!(compare_with(&f.1, PKG, false, forbidden).is_err());
    opt_in(&f.1).unwrap();
    let same = compare_with(&f.1, PKG, false, mock_fetch).unwrap();
    assert!(same.contains("No changes") && same.contains("cannot verify"));
    let report = compare_with(&f.1, PKG, false, |url| {
        let text = String::from_utf8(mock_fetch(url)?).unwrap();
        Ok(text
            .replace("pkgver=1.2.3", "pkgver=1.2.4\n# Added comment")
            .into_bytes())
    })
    .unwrap();
    assert!(report.contains("-     3 | pkgver=1.2.3"));
    assert!(report.contains("+     3 | pkgver=1.2.4"));
    assert!(report.contains("+     4 | # Added comment"));
    assert!(!report.contains("pkgrel=1"));
    opt_out(&f.1).unwrap();
    assert_eq!(fs::read(f.path()).unwrap(), saved);
}

#[test]
fn aur_guards_apply_before_disk_or_network() {
    let f = Fixture::new();
    for (root, tty, opt, pkg) in [
        (true, true, true, PKG),
        (false, false, true, PKG),
        (false, true, false, PKG),
        (false, true, true, "../pkg"),
        (false, true, true, "\x1b[1m"),
    ] {
        let ctx = AurContext {
            is_root: root,
            is_local_tty: tty,
            ..f.1.clone()
        };
        let err = save_with(&ctx, pkg, opt, forbidden, CONFIRM, io::sink()).unwrap_err();
        assert!(!err.contains('\x1b'));
        assert!(compare_with(&ctx, pkg, opt, forbidden).is_err());
    }
    assert!(compare_with(&f.1, PKG, true, forbidden).is_err());
    assert!(!f.0.join("config").exists());
}

#[test]
fn aur_cancellation_and_invalid_input_never_publish() {
    let f = Fixture::new();
    for answer in [
        &b"\n"[..],
        b"SAVE wrong\n",
        b"SAVE nautical-example",
        &[b'z'; 200],
    ] {
        assert!(save_with(&f.1, PKG, true, mock_fetch, answer, io::sink()).is_err());
    }
    for data in [
        vec![],
        vec![0xff],
        b"ab\0cd".to_vec(),
        b"<!DOCTYPE html>".to_vec(),
        vec![b'x'; MAX_PKGBUILD_BYTES + 1],
        b"x\n".repeat(MAX_LINES + 1),
    ] {
        assert!(save_with(&f.1, PKG, true, |_| Ok(data), CONFIRM, io::sink()).is_err());
    }
    assert!(!f.0.join("config").exists());
}

#[test]
fn aur_injected_controls_and_newline_changes_remain_distinct() {
    let f = Fixture::new();
    let before = "pkgname=demo\n# \x1b[31m\t\u{202e}\r\u{2028}\n";
    save_with(
        &f.1,
        PKG,
        true,
        |_| Ok(before.as_bytes().to_vec()),
        CONFIRM,
        io::sink(),
    )
    .unwrap();
    let stored = fs::read_to_string(f.path()).unwrap();
    assert!(stored
        .bytes()
        .all(|b| b == b'\n' || b.is_ascii_graphic() || b == b' '));
    let after = before.replace('\x1b', "\\x1b");
    let diff = compare_with(&f.1, PKG, true, |_| Ok(after.into_bytes())).unwrap();
    assert!(diff.contains("-     2 | # \\x1b") && diff.contains("+     2 | # \\\\x1b"));
    assert!(!diff.contains('\x1b') && !diff.contains('\u{202e}') && !diff.contains('\r'));
    let mut rendered = String::new();
    compare_lines("line\n", "line", &mut rendered);
    assert!(rendered.contains("+       | [No final newline]"));
}

#[test]
fn aur_rejects_damaged_oversize_or_wrong_package_baselines_before_fetch() {
    let f = Fixture::new();
    save_with(&f.1, PKG, true, mock_fetch, CONFIRM, io::sink()).unwrap();
    for body in [
        vec![b'a'; MAX_BASELINE + 1],
        b"bad-header\nx".to_vec(),
        format!("{}\na", header("other", 1)).into_bytes(),
        format!("{}\n\x1b", header(PKG, 1)).into_bytes(),
        format!("{}\na", header(PKG, 2)).into_bytes(),
    ] {
        fs::write(f.path(), &body).unwrap();
        assert!(compare_with(&f.1, PKG, true, forbidden).is_err());
        assert!(save_with(&f.1, PKG, true, forbidden, CONFIRM, io::sink()).is_err());
        assert_eq!(fs::read(f.path()).unwrap(), body);
    }
}

#[test]
fn aur_atomic_creation_cannot_replace_a_competing_baseline() {
    let f = Fixture::new();
    let result = save_with(
        &f.1,
        PKG,
        true,
        |url| {
            storage::publish(&f.path(), true, b"first writer").unwrap();
            mock_fetch(url)
        },
        CONFIRM,
        io::sink(),
    );
    assert!(result.is_err());
    assert_eq!(fs::read(f.path()).unwrap(), b"first writer");
}

#[test]
fn aur_unknown_consent_marker_is_neither_authorization_nor_disposable() {
    let f = Fixture::new();
    let original = b"user file\nopted_in=true\n";
    storage::publish(&f.1.state_file, false, original).unwrap();
    assert!(save_with(&f.1, PKG, false, forbidden, CONFIRM, io::sink()).is_err());
    assert!(opt_in(&f.1).is_err());
    assert!(opt_out(&f.1).is_err());
    assert_eq!(fs::read(&f.1.state_file).unwrap(), original);
}

#[test]
fn aur_diff_refuses_a_concurrently_changed_comparison_copy() {
    let f = Fixture::new();
    save_with(&f.1, PKG, true, mock_fetch, CONFIRM, io::sink()).unwrap();
    let changed = fs::read_to_string(f.path())
        .unwrap()
        .replace("1.2.3", "1.2.4");
    let result = compare_with(&f.1, PKG, true, |url| {
        fs::write(f.path(), &changed).unwrap();
        mock_fetch(url)
    });
    assert!(result.unwrap_err().contains("changed during"));
}

#[test]
fn aur_diff_bounds_complexity_without_losing_lines() {
    let mut out = String::new();
    compare_lines("same\none\nsame\n", "same\nsame\n", &mut out);
    assert_eq!(out, "-     2 | one\n");
    out.clear();
    compare_lines(
        &"old\n".repeat(MAX_LINES),
        &"new\n".repeat(MAX_LINES),
        &mut out,
    );
    assert!(out.starts_with("Large change"));
    assert_eq!(out.lines().count(), 2 * MAX_LINES + 1);
    assert!(out.ends_with("+ 16384 | new\n"));
}

#[cfg(target_os = "linux")]
#[test]
fn aur_linux_rejects_links_special_files_and_unsafe_permissions() {
    use std::os::unix::fs::{symlink, MetadataExt, PermissionsExt};
    use std::os::unix::net::UnixListener;
    let f = Fixture::new();
    save_with(&f.1, PKG, true, mock_fetch, CONFIRM, io::sink()).unwrap();
    let path = f.path();
    let parent = path.parent().unwrap();
    assert_eq!(fs::metadata(&path).unwrap().mode() & 0o7777, 0o600);
    assert_eq!(fs::metadata(parent).unwrap().mode() & 0o7777, 0o700);
    for (file, mode, restore) in [
        (path.as_path(), 0o644, 0o600),
        (&path, 0o700, 0o600),
        (parent, 0o755, 0o700),
    ] {
        fs::set_permissions(file, fs::Permissions::from_mode(mode)).unwrap();
        assert!(compare_with(&f.1, PKG, true, forbidden).is_err());
        fs::set_permissions(file, fs::Permissions::from_mode(restore)).unwrap();
    }
    let link = f.0.join("original");
    fs::hard_link(&path, &link).unwrap();
    assert!(compare_with(&f.1, PKG, true, forbidden).is_err());
    fs::remove_file(&path).unwrap();
    symlink(&link, &path).unwrap();
    assert!(compare_with(&f.1, PKG, true, forbidden).is_err());
    assert!(save_with(&f.1, PKG, true, forbidden, CONFIRM, io::sink()).is_err());
    fs::remove_file(&path).unwrap();
    let socket = f.0.join("socket");
    let listener = UnixListener::bind(&socket).unwrap();
    fs::rename(socket, &path).unwrap();
    assert!(compare_with(&f.1, PKG, true, forbidden).is_err());
    drop(listener);
    fs::remove_file(&path).unwrap();
    fs::remove_dir(parent).unwrap();
    symlink(&f.0, parent).unwrap();
    assert!(save_with(&f.1, PKG, true, forbidden, CONFIRM, io::sink()).is_err());
    symlink(&link, &f.1.state_file).unwrap();
    assert!(opt_in(&f.1).is_err());
    assert!(opt_out(&f.1).is_err());
    assert!(fs::read(link).unwrap().ends_with(SAMPLE));
}
