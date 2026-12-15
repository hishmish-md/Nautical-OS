//! Exact values for short factual requests. No model is needed to report a
//! number the machine already exposes.
use crate::protocol::Op;
use serde_json::{Value, json};

fn contains(q: &str, terms: &[&str]) -> bool {
    terms.iter().any(|t| q.contains(t))
}
fn token(q: &str, words: &[&str]) -> bool {
    q.split(|c: char| !c.is_ascii_alphanumeric() && c != '_')
        .any(|w| words.contains(&w))
}
/// Recognize only a single literal package or absolute file name. Keep path
/// case exactly as entered and leave requests for advice on the chat path.
pub fn package_query(q: &str) -> Option<(Op, Value)> {
    if q.len() > 1100 || !q.is_ascii() {
        return None;
    }
    let q = q.trim().trim_end_matches('?');
    let lower = q.to_ascii_lowercase();
    let prefix = if lower.starts_with("please ") { 7 } else { 0 };
    let text = &lower[prefix..];
    for intro in [
        "which package owns ",
        "what package owns ",
        "which package provides ",
    ] {
        if text.starts_with(intro) {
            let path = q[prefix + intro.len()..].trim();
            if !path.starts_with('/') || path.contains(char::is_whitespace) {
                return None;
            }
            // The operation validates characters, traversal and allowed roots.
            return Some((Op::Owner, json!({"file_path":path})));
        }
    }
    let text = text.trim_end_matches('.');
    let name = text
        .strip_prefix("is ")
        .and_then(|s| s.strip_suffix(" installed"))
        .or_else(|| {
            text.strip_prefix("what version of ")
                .and_then(|s| s.strip_suffix(" is installed"))
        })
        .or_else(|| text.strip_prefix("what is the installed version of "))
        .or_else(|| text.strip_prefix("check installed version of "))?;
    if !crate::protocol::pkg_name(name)
        || matches!(
            name,
            "this" | "it" | "that" | "anything" | "everything" | "something"
        )
    {
        return None;
    }
    Some((Op::Package, json!({"package_name": name})))
}

pub fn direct(q: &str) -> Option<(Op, Value)> {
    if q.len() > 280
        || contains(
            q,
            &[
                "why ",
                "explain",
                "should ",
                "would ",
                "recommend",
                "fix ",
                "compare",
                "diagnos",
                "troubleshoot",
                "previous",
                "yesterday",
                "estimate",
                "install",
                "restart",
                "cleanup",
                "delete",
                "do not ",
                "don't ",
                "without ",
                "how to ",
                "make ",
                "change ",
                "upgrade",
                "project",
                "remember",
                "history",
                "prefer",
                "advice",
                "help me",
                "simulate",
                "pretend",
                "how can i",
                "which command",
                "what command",
            ],
        )
    {
        return None;
    }
    let numeric = contains(
        q,
        &[
            "how much",
            "how many",
            "used",
            "usage",
            "free",
            "remaining",
            "available",
            "total",
            "temperature",
            "load average",
            "utilization",
            "utilisation",
            "%",
            "mib",
            "gib",
        ],
    );
    if !numeric {
        return None;
    }
    let gpu = token(q, &["vram", "gpu", "nvidia", "cuda"]) || q.contains("video memory");
    let ram = token(q, &["ram", "swap", "memory", "cpu"]) || q.contains("load average");
    let disk = token(
        q,
        &["disk", "storage", "space", "filesystem", "inodes", "inode"],
    );
    let mut requests = vec![];
    if gpu {
        requests.push((Op::Gpu, json!({})))
    }
    if ram && (!gpu || token(q, &["ram", "swap", "cpu"])) {
        requests.push((Op::Resources, json!({})))
    }
    if disk {
        let mut mount = None;
        for word in q.split_whitespace() {
            let path = word.trim_matches(['.', '?', '!', ',', '\'', '"', '(', ')', '\u{60}']);
            if path.starts_with('/') {
                let id = match path.trim_end_matches('/') {
                    "" => "root",
                    "/home" => "home",
                    "/var" => "var",
                    "/srv" => "srv",
                    "/work" => "work",
                    "/boot" => "boot",
                    _ => return None,
                };
                if mount.replace(id).is_some_and(|prior| prior != id) {
                    return None;
                }
            }
        }
        if mount.is_none()
            && token(
                q,
                &[
                    "home", "boot", "backup", "external", "usb", "drives", "volumes", "ssd", "hdd",
                ],
            )
        {
            return None;
        }
        let op = if token(q, &["inode", "inodes"]) {
            Op::Inodes
        } else {
            Op::Space
        };
        requests.push((op, json!({"mount_id":mount.unwrap_or("root")})));
    }
    if requests.len() == 1 {
        requests.pop()
    } else {
        None
    }
}

fn number(data: &Value, name: &str) -> Option<String> {
    let value = data.get(name)?;
    value.is_number().then(|| value.to_string())
}
fn memory(label: &str, used: u64, total: u64, available: u64) -> String {
    format!("{label} · {available} MiB available · {used} MiB used · {total} MiB total")
}
pub fn render(op: Op, v: &Value) -> Option<String> {
    match op {
        Op::Resources => {
            let used = v["ram_used_mib"].as_u64()?;
            let total = v["ram_total_mib"].as_u64()?;
            let available = v["ram_available_mib"].as_u64()?;
            let mut rows = vec![memory("RAM", used, total, available)];
            if let (Some(used), Some(total)) =
                (v["swap_used_mib"].as_u64(), v["swap_total_mib"].as_u64())
            {
                rows.push(memory("Swap", used, total, total.saturating_sub(used)));
            }
            let mut cpu = vec![];
            if let Some(pct) = number(v, "cpu_busy_pct_sample") {
                cpu.push(format!("{pct}% busy in a short sample"))
            }
            if let Some(load) = number(v, "cpu_load_1m") {
                cpu.push(format!("one-minute load {load}"))
            }
            if let Some(temp) = number(v, "cpu_temperature_c") {
                cpu.push(format!("{temp} °C"))
            }
            if !cpu.is_empty() {
                rows.push(format!("CPU · {}", cpu.join(" · ")))
            }
            Some(rows.join("\n"))
        }
        Op::Gpu => {
            let mut rows = vec![v["gpu"].as_str()?.to_owned()];
            if let Some(driver) = v["driver"].as_str() {
                rows.push(format!("Driver · {driver}"))
            }
            if let (Some(used), Some(total)) =
                (v["vram_used_mib"].as_u64(), v["vram_total_mib"].as_u64())
            {
                if let Some(free) = v["vram_available_mib"].as_u64() {
                    rows.push(memory("VRAM", used, total, free))
                } else {
                    rows.push(format!("VRAM · {used} MiB used · {total} MiB total"))
                }
            } else {
                rows.push("VRAM reading unavailable.".into())
            }
            if let Some(pct) = number(v, "utilization_pct") {
                rows.push(format!("GPU · {pct}% utilization"))
            }
            if let Some(temp) = number(v, "temperature_c") {
                rows.push(format!("GPU · {temp} °C"))
            }
            Some(rows.join("\n"))
        }
        Op::Space => Some(format!(
            "Filesystem at {} · {} GiB available · {}% used",
            v["path"].as_str()?,
            number(v, "avail_gib")?,
            number(v, "used_pct")?
        )),
        Op::Inodes => {
            let path = v["path"].as_str()?;
            if v["fixed_inode_table"] == false {
                return Some(format!(
                    "Filesystem at {path} has no fixed inode count to report."
                ));
            }
            Some(format!(
                "Inodes at {path} · {} available · {} used · {} total",
                number(v, "inodes_free")?,
                number(v, "inodes_used")?,
                number(v, "inodes_total")?
            ))
        }
        Op::Service => Some(format!(
            "{} · {} · {}",
            v["unit"].as_str()?,
            v["active_state"].as_str()?,
            v["sub_state"].as_str()?
        )),
        Op::Owner => {
            let file = v["file_path"].as_str()?;
            Some(if let Some(owner) = v["owner_package"].as_str() {
                format!("{file} · owned by {owner} {}", v["version"].as_str()?)
            } else {
                format!("{file} · no installed package claims this file")
            })
        }
        Op::Package => {
            let name = v["package_name"].as_str()?;
            Some(if v["installed"] == false {
                format!("{name} · not installed")
            } else {
                format!("{name} · installed {}", v["version"].as_str()?)
            })
        }
        Op::Container => Some(format!(
            "{} · {} · {}",
            v["container_name"].as_str()?,
            v["state"].as_str()?,
            v["health"].as_str()?
        )),
        Op::Docs => {
            let check = v["version_check"].as_str()?;
            Some(if let Some(actual) = v["installed_version"].as_str() {
                format!("Installed package version · {actual} · {check}")
            } else {
                "Installed version unavailable. Version-specific manuals were excluded.".into()
            })
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn separates_memory_and_video_memory() {
        for (q, expected) in [
            ("how much ram is available?", Some(Op::Resources)),
            ("how much vram remains?", Some(Op::Gpu)),
            ("what is my cpu utilization?", Some(Op::Resources)),
            ("how much disk space is free in /var?", Some(Op::Space)),
            ("how many inodes are free on /work?", Some(Op::Inodes)),
            ("compare available ram to vram", None),
            ("how much disk space is free on /media/offline?", None),
            ("how much disk space is free in /var and /tmp?", None),
            ("do not check how much ram is available", None),
            ("why is my memory usage so high?", None),
        ] {
            assert_eq!(direct(q).map(|v| v.0), expected, "{q}")
        }
    }
}
