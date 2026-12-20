//! Read an explicitly saved diagnostic baseline without creating state. Never
//! execute its parameters, echo historical text or send it to the model.
use crate::{collect, config::epoch, engine::Reply};
use anyhow::{Context, Result, anyhow, ensure};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::OpenOptions,
    io::Read,
    path::Path,
};

mod deltas;
#[cfg(test)]
mod tests;

const LIMIT: u64 = 256 * 1024;
const INVALID: &str =
    "The saved report is incomplete or incompatible. Review it or explicitly save a fresh report";
const SCOPE: &str = "The saved report covers another or unknown Compose scope. Choose matching filters or explicitly save a new report";

pub fn read_saved(file: &Path) -> Result<Value> {
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    let input = options.open(file).map_err(|e| match e.kind() {
        std::io::ErrorKind::NotFound => {
            anyhow!("No saved report available. Run the matching diagnostic with --save first")
        }
        _ => anyhow!("Unable to open the saved report safely"),
    })?;
    let meta = input.metadata().map_err(|_| anyhow!(INVALID))?;
    ensure!(meta.is_file() && meta.len() <= LIMIT, INVALID);
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no arguments or side effects.
        ensure!(
            meta.uid() == unsafe { libc::geteuid() } && meta.nlink() == 1,
            INVALID
        );
    }
    let mut bytes = Vec::new();
    input
        .take(LIMIT + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| anyhow!(INVALID))?;
    ensure!(bytes.len() as u64 <= LIMIT, INVALID);
    let saved: Value = serde_json::from_slice(&bytes).map_err(|_| anyhow!(INVALID))?;
    ensure!(
        saved["message"].is_string() && saved["data"]["checks"].is_array(),
        INVALID
    );
    if saved["data"]["mode"] == "security" {
        return collect::security::restore(&saved["data"]).context(INVALID);
    }
    Ok(saved)
}

type Rows<'a> = BTreeMap<&'a str, &'a Value>;

fn index(data: &Value) -> Result<Rows<'_>> {
    let mut rows = Rows::new();
    for row in data["checks"].as_array().context(INVALID)? {
        let name = row["check"].as_str().context(INVALID)?;
        ensure!(rows.insert(name, row).is_none(), INVALID);
        let evidence = &row["evidence"];
        match row["status"].as_str() {
            Some("unavailable") => {
                ensure!(evidence.is_null() && row["reason"].is_string(), INVALID)
            }
            Some("observed" | "attention") => ensure!(
                evidence.is_object()
                    && (row["status"] == "attention") == collect::needs_attention(evidence),
                INVALID
            ),
            _ => anyhow::bail!(INVALID),
        }
    }
    for status in ["attention", "unavailable"] {
        ensure!(
            data[status].as_u64()
                == Some(rows.values().filter(|r| r["status"] == status).count() as u64),
            INVALID
        );
    }
    Ok(rows)
}

pub fn baseline(
    file: &Path,
    mode: &str,
    project: Option<&str>,
    service: Option<&str>,
) -> Result<Value> {
    let mut saved = read_saved(file)?;
    let data = saved["data"].take();
    ensure!(
        data["mode"] == mode,
        "Diagnostic modes differ. Use the saved mode or explicitly save a new matching report"
    );
    let timestamp = data["timestamp"]
        .as_i64()
        .filter(|n| *n > 0)
        .context(INVALID)?;
    ensure!(
        timestamp <= epoch(),
        "Saved report is dated in the future. Check the system clock"
    );
    let rows = index(&data)?;
    let compose = mode == "docker" || (mode == "full" && project.is_some());
    let scope = json!({"project":project,"service":service});
    if let Some(recorded) = data.get("scope") {
        ensure!(recorded == &scope, SCOPE);
    }
    // Security has an exact fixed profile already validated by read_saved.
    if mode == "security" {
        return Ok(data);
    }
    if compose {
        let docker = rows.get("Docker").context(INVALID)?;
        let evidence = &docker["evidence"];
        // Older reports stored the filter only when the Docker listing succeeded.
        if docker["status"] == "unavailable" {
            ensure!(data.get("scope").is_some(), SCOPE);
        } else {
            ensure!(
                evidence["context"] == "local rootless only"
                    && ["project", "service"]
                        .iter()
                        .all(|k| evidence.get(k) == scope.get(k)),
                SCOPE
            );
            let containers = evidence["containers"].as_array().context(INVALID)?;
            ensure!(
                containers.len() <= 30
                    && containers
                        .iter()
                        .all(|c| project.is_none_or(|p| c["project"] == p)
                            && service.is_none_or(|s| c["service"] == s)),
                SCOPE
            );
        }
    }
    // Check labels are displayed, so accept only labels from the current mode.
    let mut required = collect::check_plan(mode)
        .into_iter()
        .map(|(name, _, _)| name)
        .collect::<BTreeSet<_>>();
    if compose {
        required.insert("Docker".into());
    }
    for &name in rows.keys() {
        let optional = match name {
            "Boot timing" | "Boot journal errors" => matches!(mode, "full" | "boot"),
            "SMART monitor" | "SMART monitor errors" => matches!(mode, "full" | "storage"),
            "Package database" => mode == "full",
            _ => false,
        };
        ensure!(required.remove(name) || optional, INVALID);
    }
    ensure!(required.is_empty(), INVALID);
    Ok(data)
}

pub fn comparison(saved: &Value, mut current: Value) -> Result<Reply> {
    let then = saved["timestamp"].as_i64().context(INVALID)?;
    let now = current["timestamp"].as_i64().context(INVALID)?;
    let mode = current["mode"].as_str().context(INVALID)?;
    ensure!(
        now >= then,
        "Clock moved backwards. Unable to order the two observations"
    );
    let old = index(saved)?;
    let new = index(&current)?;
    let names = old
        .keys()
        .chain(new.keys())
        .copied()
        .collect::<BTreeSet<_>>();
    let mut counts = BTreeMap::from([
        ("new_attention", 0usize),
        ("no_longer_flagged", 0),
        ("changed", 0),
        ("sample_changed", 0),
        ("no_longer_observable", 0),
        ("newly_observable", 0),
        ("not_compared", 0),
        ("still_unavailable", 0),
        ("unchanged", 0),
    ]);
    let mut items = Vec::new();
    let mut lines = Vec::new();
    for name in names {
        let (kind, summary) = deltas::compare(name, &old, &new);
        *counts
            .get_mut(kind)
            .context("Unexpected comparison state")? += 1;
        if !matches!(kind, "unchanged" | "still_unavailable") {
            lines.push(format!("{name} · {summary}"));
        }
        items.push(json!({"check":name,"kind":kind,"summary":summary}));
    }
    let age = now - then;
    let interval = if age >= 86400 {
        format!("{}d {}h", age / 86400, age / 3600 % 24)
    } else if age >= 3600 {
        format!("{}h {}m", age / 3600, age / 60 % 60)
    } else if age >= 60 {
        format!("{}m {}s", age / 60, age % 60)
    } else {
        format!("{age}s")
    };
    let mut message = format!(
        "Nautical {mode} comparison · {interval} apart\nSaved {then} → current {now} UTC (Unix seconds)\nCurrent checks · {} need attention · {} unavailable\n{} newly flagged · {} no longer flagged · {} other changes · {} sample changes\n{} lost visibility · {} newly visible · {} still unavailable · {} not compared · {} unchanged",
        current["attention"],
        current["unavailable"],
        counts["new_attention"],
        counts["no_longer_flagged"],
        counts["changed"],
        counts["sample_changed"],
        counts["no_longer_observable"],
        counts["newly_observable"],
        counts["still_unavailable"],
        counts["not_compared"],
        counts["unchanged"]
    );
    if !lines.is_empty() {
        message.push_str("\n\n");
        message.push_str(&lines.join("\n"));
    }
    message.push_str("\n\nOnly selected signals are compared. A changed flag alone cannot establish a fault or a repair. Saved report unchanged.");
    current["comparison"] = json!({"saved_timestamp":then,"current_timestamp":now,"age_seconds":age,"counts":counts,"items":items});
    Ok((message, current))
}
