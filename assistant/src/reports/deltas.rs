//! Compare typed observations. Historical free text, arbitrary values, lists of
//! unit names, command output and container labels never enter the result.
use super::Rows;
use crate::collect::{HIGH_PRESSURE, LOW_RAM_MIB};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

type Delta = (&'static str, String);

fn skipped(reason: &str) -> Delta {
    ("not_compared", reason.into())
}
fn unchanged() -> Delta {
    ("unchanged", "Selected signals match.".into())
}
fn lost(label: &str) -> Delta {
    (
        "no_longer_observable",
        format!("{label} no longer observable. Check access and availability."),
    )
}
fn gained(label: &str) -> Delta {
    (
        "newly_observable",
        format!("{label} now observable. No earlier reading for comparison."),
    )
}

fn transition(before: &Value, after: &Value, detail: &str) -> Delta {
    if before["status"] != after["status"] {
        if after["status"] == "attention" {
            return ("new_attention", format!("Newly flagged. {detail}"));
        }
        return ("no_longer_flagged", format!("No longer flagged. {detail}"));
    }
    ("changed", detail.into())
}

fn present(v: &Value) -> bool {
    !v.is_null() && v != "unknown" && v != ""
}

// Only fixed labels can be rendered from an earlier unit status.
fn unit_state(v: &Value) -> Option<&'static str> {
    [
        "active",
        "inactive",
        "failed",
        "activating",
        "deactivating",
        "reloading",
        "maintenance",
        "refreshing",
    ]
    .into_iter()
    .find(|state| v == state)
}

// Report a missing reading as lost visibility, even when that absence made
// the collector stop raising an attention flag.
fn fields(a: &Value, b: &Value, keys: &[(&str, &str)]) -> Delta {
    let mut changes = Vec::new();
    let mut observed = false;
    for &(key, label) in keys {
        match (present(&a[key]), present(&b[key])) {
            (true, false) => return lost(label),
            (false, true) => return gained(label),
            (true, true) => {
                observed = true;
                if a[key] != b[key] {
                    changes.push(label)
                }
            }
            _ => {}
        }
    }
    if !observed {
        skipped("No matching readings.")
    } else if changes.is_empty() {
        unchanged()
    } else {
        (
            "changed",
            format!("Changed fields · {}", changes.join(", ")),
        )
    }
}

fn memory(a: &Value, b: &Value) -> Delta {
    let (Some(old), Some(now)) = (
        a["ram_available_mib"].as_u64(),
        b["ram_available_mib"].as_u64(),
    ) else {
        return skipped("Available RAM could not be compared.");
    };
    if (old < LOW_RAM_MIB) != (now < LOW_RAM_MIB) {
        return (
            "sample_changed",
            format!(
                "Available RAM crossed {LOW_RAM_MIB} MiB ({old} → {now} MiB). Recheck under similar load."
            ),
        );
    }
    match (
        a["memory_pressure_avg10_pct"].as_f64(),
        b["memory_pressure_avg10_pct"].as_f64(),
    ) {
        (Some(_), None) => lost("Memory pressure"),
        (None, Some(_)) => gained("Memory pressure"),
        (Some(old), Some(now)) if (old > HIGH_PRESSURE) != (now > HIGH_PRESSURE) => (
            "sample_changed",
            format!(
                "Ten-second memory pressure crossed {HIGH_PRESSURE}% ({old:.1}% → {now:.1}%). Recheck under similar load."
            ),
        ),
        _ => unchanged(),
    }
}

fn mount_matches<'a>(rows: &Rows<'a>, id: &str) -> Option<(&'a str, &'a str)> {
    let e = &rows.get(format!("Space · {id}").as_str()).copied()?["evidence"];
    let target = e["mount_target"].as_str()?;
    let fs = e["fstype"].as_str()?;
    (e["mount_id"] == id && matches!(target, "/" | "/boot" | "/home" | "/var"))
        .then_some((target, fs))
}

fn units_scoped<'a>(data: &'a Value, expected_scope: &str) -> Option<BTreeSet<&'a str>> {
    let list = data["failed_units"].as_array()?;
    let names = list
        .iter()
        .map(Value::as_str)
        .collect::<Option<BTreeSet<_>>>()?;
    (data["scope"] == expected_scope
        && list.len() == names.len()
        && list.len() <= 16
        && data["count"].as_u64()? == names.len() as u64)
        .then_some(names)
}

type Containers<'a> = BTreeMap<&'a str, (&'a str, &'static str, Option<bool>)>;
fn containers(data: &Value) -> Option<Containers<'_>> {
    let mut result = BTreeMap::new();
    for item in data["containers"].as_array()? {
        let name = item["name"].as_str()?;
        let status = item["status"].as_str()?;
        let health = if status.contains("(unhealthy)") {
            "unhealthy"
        } else if status.contains("(healthy)") {
            "healthy"
        } else if status.contains("(health: starting)") {
            "starting"
        } else {
            "unspecified"
        };
        let state = (
            item["state"].as_str()?,
            health,
            item["ports_published"].as_bool(),
        );
        if result.insert(name, state).is_some() {
            return None;
        }
    }
    Some(result)
}

pub(super) fn compare(name: &str, old: &Rows<'_>, new: &Rows<'_>) -> Delta {
    let available = |row: &&Value| row["status"] != "unavailable";
    let (before, after) = match (
        old.get(name).copied().filter(available),
        new.get(name).copied().filter(available),
    ) {
        (Some(a), Some(b)) => (a, b),
        (Some(_), None) => return lost("Check"),
        (None, Some(_)) => return gained("Check"),
        (None, None) => {
            return (
                "still_unavailable",
                "No reading available for comparison.".into(),
            );
        }
    };
    let a = &before["evidence"];
    let b = &after["evidence"];
    let changed = |detail: &str| transition(before, after, detail);
    if a["truncated"] == true || b["truncated"] == true {
        return skipped("At least one listing was truncated.");
    }
    match name {
        "Memory and load" => memory(a, b),
        "Boot journal errors" | "SMART monitor errors" | "Boot timing" => {
            skipped("Boot-specific timing and limited journal counts are excluded.")
        }
        "Failed services" => match (units_scoped(a, "system"), units_scoped(b, "system")) {
            (Some(first), Some(last)) if first == last => unchanged(),
            (Some(first), Some(last)) if first.len() == last.len() => {
                changed("Failed unit membership changed.")
            }
            (Some(first), Some(last)) => changed(&format!(
                "Failed system units {} → {}.",
                first.len(),
                last.len()
            )),
            _ => skipped("Failed-unit scope or listing is incomplete."),
        },
        "Failed user services" => match (units_scoped(a, "user"), units_scoped(b, "user")) {
            (Some(first), Some(last)) if first == last => unchanged(),
            (Some(first), Some(last)) if first.len() == last.len() => {
                changed("Failed user unit membership changed.")
            }
            (Some(first), Some(last)) => changed(&format!(
                "Failed user units {} → {}.",
                first.len(),
                last.len()
            )),
            _ => skipped("Failed-unit scope or listing is incomplete."),
        },
        "Docker" => match (containers(a), containers(b)) {
            (Some(first), Some(last)) if first == last => unchanged(),
            (Some(first), Some(last)) if first.len() != last.len() => changed(&format!(
                "Container count {} → {}.",
                first.len(),
                last.len()
            )),
            (Some(_), Some(_)) => {
                changed("Container membership, state, health or port publication changed.")
            }
            _ => skipped("Container identities are incomplete."),
        },
        "Graphics" if a["gpu"] != b["gpu"] || !present(&a["gpu"]) => {
            skipped("Graphics device or observation source differs.")
        }
        "Graphics" => fields(
            a,
            b,
            &[
                ("driver", "Driver"),
                ("nvidia_drm_modeset", "DRM modesetting"),
                ("nvidia_drm_fbdev", "DRM framebuffer"),
                ("vram_total_mib", "VRAM capacity"),
            ],
        ),
        "System" => fields(
            a,
            b,
            &[
                ("os", "OS release"),
                ("kernel", "Kernel"),
                ("arch", "Architecture"),
                ("boot_mode", "Firmware interface"),
            ],
        ),
        "Desktop" if a["compositor"] == "hyprland" && b["compositor"] == "hyprland" => fields(
            a,
            b,
            &[
                ("version", "Compositor version"),
                ("kms_explicit_sync_setting", "KMS explicit sync"),
                ("wayland_display_present", "Wayland display"),
            ],
        ),
        "Assistant settings privacy" | "Assistant data privacy" | "Desktop state privacy" => {
            if a["checked"] != b["checked"] {
                skipped(
                    "The number of visible private items differs. Review the current reading separately.",
                )
            } else if a == b {
                unchanged()
            } else {
                changed(
                    "Privacy review counts changed. Check current ownership, links and access bits.",
                )
            }
        }
        "Package database" => {
            if a["status"] == b["status"] {
                unchanged()
            } else {
                changed("Package database consistency status changed.")
            }
        }
        n if n.starts_with("Integrity · ") && a["package_name"] == b["package_name"] => {
            if a["status"] == b["status"] {
                unchanged()
            } else {
                changed("Package integrity status changed.")
            }
        }
        n if n.ends_with(".service") || n == "SMART monitor" => {
            if a["scope"] != b["scope"] || a["unit"] != b["unit"] {
                return skipped("Service scope or identity differs.");
            }
            if let (Some(previous), Some(current)) = (
                unit_state(&a["active_state"]),
                unit_state(&b["active_state"]),
            ) && previous != current
            {
                return changed(&format!("Unit state {previous} → {current}."));
            }
            let result = fields(
                a,
                b,
                &[
                    ("active_state", "Activation state"),
                    ("load_state", "Load state"),
                    ("sub_state", "Service substate"),
                ],
            );
            if result.0 == "changed" {
                changed(&result.1)
            } else {
                result
            }
        }
        n if n.starts_with("Space · ") || n.starts_with("Inodes · ") => {
            let (_, id) = n.split_once(" · ").unwrap();
            match (mount_matches(old, id), mount_matches(new, id)) {
                (Some(_), None) => return lost("Mount identity"),
                (None, Some(_)) => return gained("Mount identity"),
                (Some(x), Some(y)) if x == y && a["mount_id"] == id && b["mount_id"] == id => {}
                _ => {
                    return skipped(
                        "Mount targets or filesystem types differ or cannot be confirmed.",
                    );
                }
            }
            let field = if n.starts_with("Space") {
                "used_pct"
            } else {
                "inodes_used_pct"
            };
            match (a[field].as_f64(), b[field].as_f64()) {
                (Some(_), None) => lost("Usage percentage"),
                (None, Some(_)) => gained("Usage percentage"),
                (None, None) => skipped("No fixed usage metric for this filesystem."),
                (Some(x), Some(y)) if before["status"] != after["status"] => changed(&format!(
                    "Usage crossed the attention threshold ({x}% → {y}%)."
                )),
                _ => unchanged(),
            }
        }
        _ => skipped("Check identity or available evidence differs."),
    }
}
