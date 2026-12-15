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
    assert_eq!(diff["counts"]["no_longer_flagged"], 1);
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
    assert_eq!(diff["counts"]["unchanged"], 4);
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
