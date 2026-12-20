use super::*;
use crate::{
    actions,
    cli::{Cli, Cmd},
    config::{Paths, Policy, Prefs},
    host::fixture::Fake,
};
use clap::Parser;

fn fixture() -> Fake {
    Fake::default()
        .file_with(
            "/proc/meminfo",
            "MemTotal: 2097152 kB\nMemAvailable: 1048576 kB",
        )
        .file_with("/proc/loadavg", "0.21 0.01 0.10")
        .with("systemctl", "")
        .with(
            "df -B1 --output=fstype,pcent,avail -- /",
            "Type Use% Avail\next4 12% 10737418240",
        )
        .with(
            "df --output=itotal,iused,iavail,ipcent -- /",
            "Inodes IUsed IFree IUse%\n1000 40 960 4%",
        )
        .with("findmnt", "/")
}

fn invoke(dir: &Path, host: &Fake, args: &str, policy: &Policy) -> Result<Reply> {
    let cli = Cli::try_parse_from(
        ["nautical", "diagnose"]
            .into_iter()
            .chain(args.split_whitespace()),
    )?;
    let Cmd::Diagnose(opts) = cli.command else {
        unreachable!()
    };
    let paths = Paths {
        config: dir.join("config"),
        data: dir.join("data"),
        ui_state: dir.join("ui"),
    };
    actions::diagnose(opts, &paths, host, &Prefs::default(), policy)
}

#[test]
fn comparison_preserves_the_saved_report_and_omits_old_text() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let root = tmp.path();
    let file = root.join("data/diagnostics.json");
    let policy = Policy::default();
    let before = fixture().with("systemctl", "private-identifier.service loaded failed");
    invoke(root, &before, "--quick --save", &policy)?;
    let original = std::fs::read(&file)?;
    let after = fixture().with(
        "df -B1 --output=fstype,pcent,avail -- /",
        "Type Use% Avail\next4 91% 123",
    );
    let (text, data) = invoke(root, &after, "--quick --compare", &policy)?;
    let diff = &data["comparison"];
    assert_eq!(diff["counts"]["new_attention"], 1);
    assert_eq!(diff["counts"]["no_longer_flagged"], 2);
    assert_eq!(diff["counts"]["unchanged"], 2);
    assert_eq!(diff["current_timestamp"], data["timestamp"]);
    assert!(diff["age_seconds"].as_i64().unwrap() >= 0);
    assert!(text.contains("12% → 91%"));
    assert!(!text.contains("private-identifier"));
    assert!(!data.to_string().contains("private-identifier"));
    assert_eq!(original, std::fs::read(file)?);
    assert_eq!(std::fs::read_dir(root.join("data"))?.count(), 1);
    Ok(())
}

fn comparison_for(mode: &str, old: &Fake, new: &Fake) -> Result<Value> {
    let tmp = tempfile::tempdir()?;
    let policy = Policy::default();
    invoke(tmp.path(), old, &format!("{mode} --save"), &policy)?;
    let (_, data) = invoke(tmp.path(), new, &format!("{mode} --compare"), &policy)?;
    Ok(data["comparison"].clone())
}

fn kind<'a>(diff: &'a Value, name: &str) -> &'a str {
    diff["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["check"] == name)
        .unwrap()["kind"]
        .as_str()
        .unwrap()
}

fn package_fixture() -> Fake {
    let mut host = Fake::default().with("pacman -Dk", "");
    for package in ["pacman", "systemd", "sudo", "archlinux-keyring", "hyprland"] {
        host = host.with(
            &format!("pacman -Qkk -- {package}"),
            &format!("{package}: 3 total files, 0 altered files"),
        );
    }
    host
}

#[test]
fn package_findings_explain_review_without_paths_or_warning_text() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let policy = Policy::default();
    let mut host = package_fixture().with(
        "pacman -Qkk -- pacman",
        "backup file: pacman: /private/CANARY (Modification time mismatch)\n\
         backup file: pacman: /private/CANARY (Size mismatch)\n\
         backup file: pacman: /private/CANARY (SHA256 checksum mismatch)\n\
         pacman: 426 total files, 0 altered files",
    );
    for (package, n, reason) in [
        ("systemd", 1995, "GID mismatch"),
        ("sudo", 243, "Failed to calculate SHA256 checksum"),
    ] {
        host.outputs.insert(
            format!("pacman -Qkk -- {package}"),
            (
                1,
                format!("{package}: {n} total files, 1 altered file"),
                format!("warning: {package}: /private/CANARY ({reason})"),
            ),
        );
    }
    let (message, data) = invoke(tmp.path(), &host, "--security --save", &policy)?;
    assert_eq!(data["attention"], 3);
    for (idx, total, altered, clue) in [
        (0, 426, 0, "backup file differs"),
        (1, 1995, 1, "metadata differs"),
        (2, 243, 1, "checksum could not be calculated"),
    ] {
        let row = &data["checks"][idx as usize];
        let ev = &row["evidence"];
        assert_eq!(row["status"], "attention");
        assert_eq!(ev["status"], "review_needed");
        assert_eq!(ev["total_files"], total);
        assert_eq!(ev["altered_files"], altered);
        assert!(ev["finding"].as_str().unwrap().contains(clue) && message.contains(clue));
    }
    assert_eq!(data["checks"][3]["evidence"]["status"], "ok");
    let saved = std::fs::read_to_string(tmp.path().join("data/diagnostics.json"))?;
    let (last, restored) = invoke(tmp.path(), &Fake::default(), "--last", &policy)?;
    assert_eq!(restored, data);
    // A missing Docker fixture echoes its mock socket into the unavailable
    // reason. The redactor replaces its user directory with "/private".
    let host = host.with("docker", "");
    let (full, extra) = invoke(tmp.path(), &host, "--full", &policy)?;
    for row in &data["checks"].as_array().unwrap()[..2] {
        let full_row = extra["checks"]
            .as_array()
            .unwrap()
            .iter()
            .find(|candidate| candidate["check"] == row["check"])
            .expect("Full diagnostics must include the same package check");
        assert!(
            full_row == row,
            "Full package projection differs from security"
        );
    }
    for (surface, value) in [
        ("saved report", saved),
        ("security text", message),
        ("last report text", last),
        ("security JSON", data.to_string()),
        ("full text", full),
        ("full JSON", extra.to_string()),
    ] {
        assert!(
            !value.contains("CANARY") && !value.contains("/private/"),
            "{surface}"
        );
    }
    let mut old = data.clone();
    for key in ["finding", "total_files", "altered_files"] {
        old["checks"][0]["evidence"]
            .as_object_mut()
            .unwrap()
            .remove(key);
    }
    assert!(collect::security::restore(&old).is_some());
    Ok(())
}

#[test]
fn security_uses_only_fixed_policy_bound_checks_and_returns_labels() -> Result<()> {
    let temp = tempfile::tempdir()?;
    let root = temp.path();
    let host = package_fixture()
        .with(
            "pacman -Qkk -- sudo",
            "warning: /private/canary missing\nsudo: 4 total files, 1 altered files",
        )
        .with(
            "systemctl",
            "LoadState=loaded\nActiveState=active\nSubState=canary\nResult=canary",
        );
    let (msg, data) = invoke(root, &host, "--security", &Policy::default())?;
    assert_eq!(data["mode"], "security");
    assert_eq!(data["attention"], 1);
    assert_eq!(data["checks"][2]["evidence"]["status"], "missing_files");
    assert_eq!(data["checks"].as_array().unwrap().len(), 11);
    assert!(!data.to_string().contains("canary") && !msg.contains("canary"));
    assert!(!root.join("data").exists());
    let calls = host.calls.take();
    assert_eq!(calls.len(), 8);
    for (call, package) in calls
        .iter()
        .zip(["pacman", "systemd", "sudo", "archlinux-keyring"])
    {
        assert_eq!(call, &format!("pacman -Qkk -- {package}"));
    }
    assert_eq!(calls[4], "pacman -Dk");
    for (call, unit) in
        calls[5..]
            .iter()
            .zip(["nftables.service", "firewalld.service", "ufw.service"])
    {
        assert!(call.starts_with("systemctl --system show ") && call.ends_with(unit));
    }
    let policy = Policy {
        disabled_operations: vec![
            "packages.integrity".into(),
            "system.information".into(),
            "services.status".into(),
        ],
        ..Default::default()
    };
    let (_, data) = invoke(root, &host, "--security", &policy)?;
    assert_eq!(data["unavailable"], 11);
    assert_eq!(data["attention"], 0);
    assert!(host.calls.borrow().is_empty());
    Ok(())
}

#[test]
fn security_reconstructs_saved_text_and_rejects_untrusted_fields_before_collection() -> Result<()> {
    let temp = tempfile::tempdir()?;
    let root = temp.path();
    let policy = Policy::default();
    let host = package_fixture().with("systemctl", "LoadState=loaded\nActiveState=inactive");
    let (message, before) = invoke(root, &host, "--security --save", &policy)?;
    assert_eq!(before["attention"], 0);
    let file = root.join("data/diagnostics.json");
    let mut saved = read_saved(&file)?;
    saved["message"] = json!("canary");
    std::fs::write(&file, serde_json::to_vec(&saved)?)?;
    let (display, last) = invoke(root, &Fake::default(), "--last", &policy)?;
    assert_eq!(before, last);
    assert!(display.ends_with(&message) && !display.contains("canary"));
    let changed = Fake::default().with("systemctl", "LoadState=loaded\nActiveState=failed");
    let (_, current) = invoke(root, &changed, "--security --compare", &policy)?;
    assert_eq!(kind(&current["comparison"], "ufw.service"), "new_attention");
    assert_eq!(
        kind(&current["comparison"], "Package database"),
        "no_longer_observable"
    );
    assert_eq!(std::fs::read(&file)?, serde_json::to_vec(&saved)?);

    let no_calls = Fake::default();
    for (pointer, inserted) in [
        ("/data/checks/0/evidence/additional", json!("canary")),
        ("/data/checks/0/evidence/finding", json!("canary")),
        (
            "/data/checks/0/evidence/finding",
            json!("Pacman reported a missing file."),
        ),
        (
            "/data/checks/0/evidence/finding",
            json!({"No differences reported.":null}),
        ),
        ("/data/checks/0/evidence/truncated", json!(true)),
        ("/data/checks/0/evidence/total_files", json!(false)),
        ("/data/checks/0/evidence/altered_files", json!(1)),
        ("/data/checks/0/evidence/total_files", json!(4294967296u64)),
        ("/data/checks/5/evidence/active_state", json!("canary")),
        ("/data/checks/1/check", json!("Integrity · pacman")),
        ("/data/attention", json!(17)),
        ("/data/scope/project", json!("canary")),
        ("/data/timestamp", json!(epoch() + 999)),
    ] {
        let mut bad = saved.clone();
        let (parent, key) = pointer.rsplit_once('/').unwrap();
        bad.pointer_mut(parent).unwrap()[key] = inserted;
        std::fs::write(&file, serde_json::to_vec(&bad)?)?;
        for mode in ["--last", "--security --compare"] {
            let error = invoke(root, &no_calls, mode, &policy)
                .unwrap_err()
                .to_string();
            assert!(!error.contains("canary"));
        }
    }
    assert!(no_calls.calls.borrow().is_empty());
    Ok(())
}

#[test]
fn privacy_comparison_skips_changes_in_coverage() -> Result<()> {
    let temp = tempfile::tempdir()?;
    let (_, current) = invoke(
        temp.path(),
        &Fake::default(),
        "--security",
        &Policy::default(),
    )?;
    let simulate = |checked, broad| {
        let mut data = current.clone();
        data["checks"][8] = json!({
            "check":"Assistant settings privacy",
            "status":if broad > 0 {"attention"} else {"observed"},
            "evidence":{"checked":checked, "group_or_other_bits":broad, "unexpected_owner_or_type":0,
                "status":if broad > 0 {"review_needed"} else {"ok"}}
        });
        data["unavailable"] = json!(10);
        data["attention"] = json!(usize::from(broad > 0));
        data
    };
    let flagged = simulate(2, 1);
    assert!(collect::security::restore(&flagged).is_some());
    assert!(collect::security::restore(&simulate(2, 3)).is_none());
    let (_, result) = comparison(&flagged, simulate(1, 0))?;
    assert_eq!(
        kind(&result["comparison"], "Assistant settings privacy"),
        "not_compared"
    );
    let (_, result) = comparison(&flagged, simulate(2, 0))?;
    assert_eq!(
        kind(&result["comparison"], "Assistant settings privacy"),
        "no_longer_flagged"
    );
    Ok(())
}

#[test]
fn identical_reports_cover_every_mode_and_optional_checks() -> Result<()> {
    for mode in [
        "quick", "full", "gpu", "storage", "desktop", "boot", "docker",
    ] {
        let diff = comparison_for(&format!("--{mode}"), &fixture(), &fixture())?;
        assert!(
            diff["items"].as_array().unwrap().iter().all(|r| matches!(
                r["kind"].as_str(),
                Some("unchanged" | "still_unavailable" | "not_compared")
            )),
            "{mode} {diff}"
        );
    }
    Ok(())
}

#[test]
fn service_state_changes_use_fixed_labels_and_ignore_restart_counters() -> Result<()> {
    let unit = |state: &str, count: u32| {
        Fake::default().with("systemctl",
        &format!("LoadState=loaded\nActiveState={state}\nNRestarts={count}\nActiveEnterTimestampMonotonic={count}"))
    };
    let diff = comparison_for("--desktop", &unit("active", 1), &unit("active", 85))?;
    assert_eq!(diff["counts"]["unchanged"], 3);
    let diff = comparison_for("--desktop", &unit("active", 2), &unit("failed", 3))?;
    assert_eq!(diff["counts"]["new_attention"], 3);
    assert!(diff.to_string().contains("active → failed"));
    let diff = comparison_for("--desktop", &unit("secret-canary", 2), &unit("active", 4))?;
    assert!(!diff.to_string().contains("secret-canary"));
    Ok(())
}

#[test]
fn graphics_uses_driver_and_drm_visibility_instead_of_busy_samples() -> Result<()> {
    let card = |driver: &str, loading: &str| {
        Fake::default().with(
            "nvidia-smi",
            &format!("Demo GPU, {driver}, {loading}, 16384, {loading}, {loading}, 15000"),
        )
    };
    let old = card("8.1", "10");
    assert_eq!(
        kind(
            &comparison_for("--gpu", &old, &card("8.1", "75"))?,
            "Graphics"
        ),
        "unchanged"
    );
    assert_eq!(
        kind(
            &comparison_for("--gpu", &old, &card("8.2", "75"))?,
            "Graphics"
        ),
        "changed"
    );
    let drm = card("8.1", "10").file_with("/sys/module/nvidia_drm/parameters/modeset", "Y");
    assert_eq!(
        kind(&comparison_for("--gpu", &drm, &old)?, "Graphics"),
        "no_longer_observable"
    );
    Ok(())
}

#[test]
fn invalid_reports_stop_before_live_collection() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let root = tmp.path();
    let file = root.join("data/diagnostics.json");
    let policy = Policy::default();
    let host = fixture();
    let reject = || {
        let error = invoke(root, &host, "--compare", &policy)
            .unwrap_err()
            .to_string();
        assert!(!error.contains("secret-canary") && !error.contains(root.to_str().unwrap()));
        assert!(host.calls.borrow().is_empty());
        error
    };
    assert!(reject().contains("--save"));
    assert!(!root.join("data").exists());
    invoke(root, &fixture(), "--quick --save", &policy)?;
    let saved = read_saved(&file)?;
    let baseline = &saved["data"];
    let mut checks = baseline["checks"].clone();
    checks[1]["check"] = json!("secret-canary");
    let mut duplicate = baseline["checks"].clone();
    duplicate[1]["check"] = duplicate[0]["check"].clone();
    for (key, value) in [
        ("timestamp", json!(epoch() + 3600)),
        ("timestamp", json!(0)),
        ("mode", json!("secret-canary")),
        ("checks", json!([])),
        ("checks", checks),
        ("checks", duplicate),
        ("attention", json!(999)),
        ("unavailable", json!("1")),
    ] {
        let mut bad = saved.clone();
        bad["data"][key] = value;
        std::fs::write(&file, serde_json::to_vec(&bad)?)?;
        reject();
    }
    std::fs::write(&file, "invalid secret-canary")?;
    reject();
    std::fs::write(&file, vec![b' '; LIMIT as usize + 1])?;
    reject();
    #[cfg(unix)]
    {
        std::fs::remove_file(&file)?;
        let other = root.join("secret-canary");
        std::fs::write(&other, serde_json::to_vec(&saved)?)?;
        std::os::unix::fs::symlink(&other, &file)?;
        reject();
    }
    Ok(())
}

#[test]
fn ordinary_samples_are_quiet_and_pressure_gaps_never_clear_a_flag() -> Result<()> {
    let changed = fixture()
        .file_with(
            "/proc/meminfo",
            "MemTotal: 2097152 kB\nMemAvailable: 600000 kB",
        )
        .file_with("/proc/loadavg", "6.6 1.2 9.2")
        .with(
            "df -B1 --output=fstype,pcent,avail -- /",
            "Type Use% Avail\next4 88% 2030",
        );
    let diff = comparison_for("--quick", &fixture(), &changed)?;
    assert_eq!(diff["counts"]["unchanged"], 5);
    let low = fixture().file_with(
        "/proc/meminfo",
        "MemTotal: 2097152 kB\nMemAvailable: 6123 kB",
    );
    let diff = comparison_for("--quick", &fixture(), &low)?;
    assert_eq!(kind(&diff, "Memory and load"), "sample_changed");
    assert_eq!(diff["counts"]["new_attention"], 0);
    let pressure = fixture().file_with(
        "/proc/pressure/memory",
        "some avg10=42.25 avg60=1.25 total=1000",
    );
    let diff = comparison_for("--quick", &pressure, &fixture())?;
    assert_eq!(kind(&diff, "Memory and load"), "no_longer_observable");
    assert_eq!(diff["counts"]["no_longer_flagged"], 0);
    Ok(())
}

#[test]
fn change_of_mount_and_partial_lists_do_not_imply_recovery() -> Result<()> {
    let old = fixture()
        .with(
            "systemctl",
            &(0..17)
                .map(|i| format!("item{i}.service\n"))
                .collect::<String>(),
        )
        .with(
            "df -B1 --output=fstype,pcent,avail -- /",
            "Type Use% Avail\next4 96% 550",
        );
    let diff = comparison_for("--quick", &old, &fixture().with("findmnt", "/home"))?;
    for name in ["Space · root", "Inodes · root", "Failed services"] {
        assert_eq!(kind(&diff, name), "not_compared");
    }
    assert_eq!(diff["counts"]["no_longer_flagged"], 0);
    Ok(())
}

#[test]
fn boot_counts_and_policy_changes_are_never_called_repairs() -> Result<()> {
    let old = fixture()
        .with("journalctl", r#"{"PRIORITY":"3"}"#)
        .with("systemd-analyze", "unsuitable historic text");
    let new = fixture()
        .with("journalctl", "")
        .with("systemd-analyze", "2.0s");
    let diff = comparison_for("--boot", &old, &new)?;
    assert_eq!(kind(&diff, "Boot journal errors"), "not_compared");
    assert_eq!(kind(&diff, "Boot timing"), "not_compared");
    assert_eq!(diff["counts"]["no_longer_flagged"], 0);
    assert!(!diff.to_string().contains("historic text"));
    let tmp = tempfile::tempdir()?;
    invoke(tmp.path(), &old, "--boot --save", &Policy::default())?;
    let locked = Policy {
        disabled_operations: vec!["logs.read_filtered".into(), "services.failed".into()],
        ..Policy::default()
    };
    new.calls.borrow_mut().clear();
    let (_, data) = invoke(tmp.path(), &new, "--boot --compare", &locked)?;
    let diff = &data["comparison"];
    assert_eq!(kind(diff, "Boot journal errors"), "no_longer_observable");
    assert_eq!(kind(diff, "Failed services"), "no_longer_observable");
    assert_eq!(diff["counts"]["no_longer_flagged"], 0);
    assert!(
        !new.calls
            .borrow()
            .iter()
            .any(|c| c.starts_with("journalctl") || c.starts_with("systemctl"))
    );
    Ok(())
}

#[test]
fn compose_scope_is_explicit_even_when_the_socket_is_unavailable() -> Result<()> {
    let tmp = tempfile::tempdir()?;
    let root = tmp.path();
    let file = root.join("data/diagnostics.json");
    let policy = Policy::default();
    let old=Fake::default().with("docker",r#"{"name":"demo-one","state":"running","status":"Up 1 second (healthy)","project":"demo","service":"web","ports":"8080/tcp"}"#);
    let new=Fake::default().with("docker",r#"{"name":"demo-one","state":"running","status":"Up 2 hours (healthy)","project":"demo","service":"web","ports":"8080/tcp"}"#);
    let full = comparison_for("--full", &old, &new)?;
    assert!(!full.to_string().contains("Docker"));
    assert!(
        !old.calls
            .borrow()
            .iter()
            .any(|cmd| cmd.starts_with("docker "))
    );
    let scoped_full = comparison_for("--full --project demo --service web", &old, &new)?;
    assert_eq!(kind(&scoped_full, "Docker"), "unchanged");
    let scoped = "--docker --project demo --service web";
    let same = comparison_for(scoped, &old, &new)?;
    assert_eq!(kind(&same, "Docker"), "unchanged");
    let changed=Fake::default().with("docker",r#"{"name":"demo-one","state":"running","status":"Up (unhealthy)","project":"demo","service":"web","ports":"8080/tcp"}"#);
    assert_eq!(
        kind(&comparison_for(scoped, &old, &changed)?, "Docker"),
        "new_attention"
    );
    let unavailable = Fake::default();
    for baseline in [&old, &unavailable] {
        invoke(root, baseline, &format!("{scoped} --save"), &policy)?;
        new.calls.borrow_mut().clear();
        for mismatch in [
            "--docker",
            "--docker --project demo",
            "--docker --project demo --service mail",
            "--docker --project other --service web",
            "--full",
        ] {
            assert!(invoke(root, &new, &format!("{mismatch} --compare"), &policy).is_err());
        }
        assert!(new.calls.borrow().is_empty());
        let (_, reply) = invoke(root, &new, &format!("{scoped} --compare"), &policy)?;
        let category = kind(&reply["comparison"], "Docker");
        assert!(matches!(category, "unchanged" | "newly_observable"));
        let mut legacy = read_saved(&file)?;
        legacy["data"].as_object_mut().unwrap().remove("scope");
        std::fs::write(&file, serde_json::to_vec(&legacy)?)?;
        let check = invoke(root, &new, &format!("{scoped} --compare"), &policy);
        assert_eq!(check.is_ok(), category == "unchanged");
    }
    Ok(())
}
