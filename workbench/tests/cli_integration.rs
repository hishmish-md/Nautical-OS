use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

use nautical_workbench::aur::{self, AurContext};

fn unique_temp_dir(label: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = env::temp_dir().join(format!(
        "nautical_workbench_test_{label}_{}_{nanos}",
        std::process::id()
    ));
    dir
}

#[test]
fn cli_binary_help_status_and_catalog_work_offline() {
    let bin = env!("CARGO_BIN_EXE_nautical-workbench");

    let help = Command::new(bin).arg("help").output().unwrap();
    assert!(help.status.success());
    let help_text = String::from_utf8_lossy(&help.stdout);
    assert!(help_text.contains("nautical-workbench"));
    assert!(help_text.contains("aur status|opt-in|opt-out|review"));

    let status = Command::new(bin).args(["status", "--json"]).output().unwrap();
    assert!(status.status.success());
    let status_json = String::from_utf8_lossy(&status.stdout);
    assert!(status_json.contains("\"offline\": true"));
    assert!(status_json.contains("\"rust\""));
    assert!(status_json.contains("\"cargo\""));
    assert!(status_json.contains("\"nftables\""));
    assert!(status_json.contains("\"ufw\""));

    let catalog = Command::new(bin)
        .args(["catalog", "--profile", "hosting", "--json"])
        .output()
        .unwrap();
    assert!(catalog.status.success());
    let catalog_json = String::from_utf8_lossy(&catalog.stdout);
    assert!(catalog_json.contains("\"hosting\""));
    assert!(catalog_json.contains("root-equivalent"));
}

#[test]
fn cli_binary_blocks_aur_review_without_local_tty() {
    let bin = env!("CARGO_BIN_EXE_nautical-workbench");
    // Command::output() uses pipes (not a TTY), so `aur review` MUST refuse.
    let out = Command::new(bin)
        .args(["aur", "review", "--opt-in", "ripgrep-git"])
        .output()
        .unwrap();
    assert!(!out.status.success());
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(stderr.contains("local TTY") || stderr.contains("BLOCKED"));
}

#[test]
fn create_templates_scaffold_into_new_or_empty_dirs_and_reject_non_empty() {
    let bin = env!("CARGO_BIN_EXE_nautical-workbench");

    for (tpl, expected_file, expected_marker) in [
        ("rust", "src/main.rs", "127.0.0.1:8080"),
        ("python", "pyproject.toml", "requires-python"),
        ("web", "index.html", "127.0.0.1:8080"),
        ("compose", "compose.yaml", "127.0.0.1:8080:8080"),
    ] {
        let dir = unique_temp_dir(tpl);
        let out = Command::new(bin)
            .args(["create", "--template", tpl, dir.to_str().unwrap()])
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "create {tpl} failed: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        let content = fs::read_to_string(dir.join(expected_file)).unwrap();
        assert!(content.contains(expected_marker));

        // Second attempt into same (now non-empty) directory MUST fail.
        let retry = Command::new(bin)
            .args(["create", "--template", tpl, dir.to_str().unwrap()])
            .output()
            .unwrap();
        assert!(!retry.status.success());
        let err = String::from_utf8_lossy(&retry.stderr);
        assert!(err.contains("non-empty"));

        let _ = fs::remove_dir_all(&dir);
    }

    // Existing empty directory is allowed.
    let empty_dir = unique_temp_dir("empty_ok");
    fs::create_dir_all(&empty_dir).unwrap();
    let out = Command::new(bin)
        .args(["create", "--template", "rust", empty_dir.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(out.status.success());
    let _ = fs::remove_dir_all(&empty_dir);
}

#[test]
fn aur_opt_in_state_and_fixture_review_work_safely() {
    let temp = unique_temp_dir("aur_state");
    let state_file = temp.join("aur-opt-in");

    let ctx = AurContext {
        is_root: false,
        is_local_tty: true,
        state_file: state_file.clone(),
    };

    assert!(!aur::is_opted_in_at(&state_file));
    aur::opt_in(&ctx).unwrap();
    assert!(aur::is_opted_in_at(&state_file));

    let clean_fixture =
        fs::read(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/sample_pkgbuild.txt"))
            .unwrap();
    let report = aur::review_with_fetcher(&ctx, "nautical-example", false, |url| {
        assert_eq!(
            url,
            "https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=nautical-example"
        );
        Ok(clean_fixture.clone())
    })
    .unwrap();
    assert!(report.contains("UNTRUSTED CODE WARNING"));
    assert!(report.contains("git log -p -n 5"));
    assert!(report.contains("makepkg -s"));
    assert!(report.contains("pkgname=nautical-example"));

    let mut malicious_fixture = fs::read(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/malicious_control_chars.txt"),
    )
    .unwrap();
    malicious_fixture.extend_from_slice("\x1b[31mSPOOF\x1b[0m\r# fake\u{202E}\n".as_bytes());

    let mal_report =
        aur::review_with_fetcher(&ctx, "spoofed-pkg", false, |_| Ok(malicious_fixture.clone()))
            .unwrap();
    assert!(mal_report.contains("Neutralized"));
    assert!(mal_report.contains("ADVISORY PATTERNS DETECTED"));
    assert!(mal_report.contains("pipes data directly into `sh`"));
    assert!(!mal_report.contains('\x1b'));
    assert!(!mal_report.contains('\u{202E}'));

    aur::opt_out(&ctx).unwrap();
    assert!(!aur::is_opted_in_at(&state_file));
    let _ = fs::remove_dir_all(&temp);
}
