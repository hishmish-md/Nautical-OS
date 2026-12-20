//! Only typed observations inform the overview. Keep names, filenames, logs
//! and free-form collector output out of the short interpretations.
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum Status {
    Attention,
    Unavailable,
    Observed,
}

#[derive(Debug, Clone, Copy)]
pub(super) enum Filter {
    All,
    Attention,
    Unavailable,
}

impl Filter {
    pub(super) fn shows(self, status: Status) -> bool {
        match self {
            Self::All => true,
            Self::Attention => status == Status::Attention,
            Self::Unavailable => status == Status::Unavailable,
        }
    }
}

pub(super) struct Report<'a> {
    pub rows: Vec<(Status, &'a Value)>,
    pub attention: usize,
    pub unavailable: usize,
}

impl<'a> Report<'a> {
    pub(super) fn read(data: &'a Value) -> Option<Self> {
        let checks = data["checks"].as_array()?;
        if !(1..=64).contains(&checks.len()) {
            return None;
        }
        let mut rows = Vec::with_capacity(checks.len());
        for check in checks {
            let name = check["check"].as_str()?;
            if name.trim().is_empty() || name.len() > 128 || name.chars().any(unsafe_character) {
                return None;
            }
            let status = match check["status"].as_str()? {
                "attention" if check["evidence"].is_object() => Status::Attention,
                "unavailable" if check["reason"].is_string() && check["evidence"].is_null() => {
                    Status::Unavailable
                }
                "observed" if check["evidence"].is_object() => Status::Observed,
                _ => return None,
            };
            let evidence = &check["evidence"];
            if status == Status::Observed
                && evidence["package_name"].is_string()
                && !unchanged(evidence)
            {
                return None;
            }
            rows.push((status, check));
        }
        // Stable within a group. All stays selected on each new report so
        // missing coverage and failed checks are both visible immediately.
        rows.sort_by_key(|(status, _)| *status);
        let attention = rows.iter().filter(|r| r.0 == Status::Attention).count();
        let unavailable = rows.iter().filter(|r| r.0 == Status::Unavailable).count();
        if data["attention"].as_u64()? != attention as u64
            || data["unavailable"].as_u64()? != unavailable as u64
        {
            return None;
        }
        Some(Self {
            rows,
            attention,
            unavailable,
        })
    }

    pub(super) fn summary(&self) -> &'static str {
        if self.attention > 0 {
            if self.rows.iter().any(|(s, row)| {
                *s == Status::Attention && row["evidence"]["package_name"].is_string()
            }) {
                "Compare the flagged packages with your intended changes. A difference alone cannot establish a compromise."
            } else {
                "Start with the flagged checks. Expand a row to review the evidence before making changes."
            }
        } else if self.unavailable == self.rows.len() {
            "No results were available. Expand a check to see why."
        } else if self.unavailable > 0 {
            "No available check raised a flag. Unavailable checks leave gaps in this report."
        } else {
            "No flags in these checks. Expand a row to see what Nautical observed."
        }
    }
}

fn unsafe_character(c: char) -> bool {
    c.is_control()
        || matches!(c,
            '\u{061c}' | '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' |
            '\u{2060}'..='\u{206f}' | '\u{feff}'
        )
}

pub(super) fn plain(text: &str) -> String {
    text.chars()
        .map(|c| {
            if unsafe_character(c) && !matches!(c, '\n' | '\t') {
                '�'
            } else {
                c
            }
        })
        .collect()
}

// The CLI shares these closed labels between the Full and Local security
// reports. Unknown findings and legacy output stay in the expandable details.
const BACKUP: &str = "A backup file differs. Check whether the configuration edit was intentional.";
const METADATA: &str = "File metadata differs. Review ownership, permissions or timestamps.";
const UNREADABLE: &str = "A checksum could not be calculated. File permissions may limit access.";
const MISMATCH: &str = "Pacman reported a checksum mismatch.";

fn unchanged(e: &Value) -> bool {
    e["status"] == "ok"
        && e["truncated"] == false
        && e.get("altered_files").is_none_or(|v| v.as_u64() == Some(0))
        && e.get("finding")
            .is_none_or(|v| v == "No differences reported.")
}

fn package(e: &Value, status: Status) -> String {
    let result = e["status"].as_str().unwrap_or_default();
    if result == "incomplete" || e["truncated"] == true {
        return "Pacman returned only part of the result. Some files remain unverified.".into();
    }
    if status == Status::Observed && unchanged(e) {
        return "Pacman reported no differences in this check.".into();
    }
    // The security profile supplies a closed English finding. Never parse
    // raw pacman output or derive success from an altered-file count of zero.
    if let Some(finding) = e["finding"].as_str()
        && result == "review_needed"
        && matches!(
            finding,
            BACKUP
                | METADATA
                | UNREADABLE
                | MISMATCH
                | "Other file differences or check warnings need review."
                | "Several kinds of file differences or warnings need review."
        )
    {
        return finding.to_owned();
    }
    if result == "missing_files" {
        return "Pacman reported missing files. Check which files you expected to be installed."
            .into();
    }
    "Pacman flagged a difference or warning. Review recent package and configuration changes."
        .into()
}

fn service(e: &Value) -> &'static str {
    match e["active_state"].as_str() {
        Some("active") => "Active",
        Some("inactive") => "Inactive",
        Some("failed") => "Failed",
        Some("activating") => "Starting",
        Some("deactivating") => "Stopping",
        Some("reloading" | "refreshing") => "Reloading",
        Some("maintenance") => "In maintenance",
        _ => "State unknown",
    }
}

fn privacy(e: &Value) -> Option<String> {
    let checked = e["checked"].as_u64()?;
    let broad = e["group_or_other_bits"].as_u64()?;
    let owner = e["unexpected_owner_or_type"].as_u64()?;
    if broad == 0 && owner == 0 && e["status"] == "ok" {
        return Some(format!(
            "Items checked for ownership, type and permissions · {checked}"
        ));
    }
    Some(format!(
        "Group or other permissions on {broad} of {checked}. Unexpected owner or type on {owner}."
    ))
}

fn measurement(name: &str, e: &Value) -> Option<String> {
    Some(match name {
        "Memory and load" => {
            let available = e["ram_available_mib"].as_u64()?;
            let mut text = format!("{available} MiB of RAM available");
            if let Some(pressure) = e["memory_pressure_avg10_pct"].as_f64() {
                text.push_str(&format!(
                    " · {pressure:.1}% memory pressure over 10 seconds"
                ));
            }
            text
        }
        "Failed services" | "Failed user services" => match e["count"].as_u64()? {
            0 => "No failed system units reported.".into(),
            1 => "One system unit failed. Expand to see its name.".into(),
            n => format!("{n} system units failed. Expand to review the list."),
        },
        "Boot journal errors" | "SMART monitor errors" => {
            let count = e["count"].as_u64()?;
            format!("Error entries in the sample · {count}")
        }
        "Graphics" => format!(
            "{} MiB of video memory available",
            e["vram_available_mib"].as_u64()?
        ),
        "Docker" => {
            let n = e["containers"].as_array()?.len();
            format!("Local rootless containers in this sample · {n}")
        }
        "Package database" if e["truncated"] == true => {
            "The database check returned a partial result.".into()
        }
        "Package database" if e["status"] == "review_needed" && e["warnings"] == 0 => {
            "Pacman flagged the database check without listing specific warnings.".into()
        }
        "Package database" => format!(
            "Warnings from the local database check · {}",
            e["warnings"].as_u64()?
        ),
        "Assistant settings privacy" | "Assistant data privacy" | "Desktop state privacy" => {
            return privacy(e);
        }
        _ if name.starts_with("Space · ") => format!(
            "{}% of storage used · {:.2} GiB available",
            e["used_pct"].as_u64()?,
            e["avail_gib"].as_f64()?
        ),
        _ if name.starts_with("Inodes · ") && e["fixed_inode_table"] == false => {
            "This filesystem has no reported fixed limit on file entries.".into()
        }
        _ if name.starts_with("Inodes · ") => format!(
            "{:.1}% of file entries used",
            e["inodes_used_pct"].as_f64()?
        ),
        _ if e["active_state"].is_string() => service(e).into(),
        _ => return None,
    })
}

pub(super) fn interpretation(check: &Value, status: Status) -> String {
    let name = check["check"].as_str().unwrap_or_default();
    let e = &check["evidence"];
    let firewall = matches!(
        name,
        "nftables.service" | "firewalld.service" | "ufw.service"
    );
    if status == Status::Unavailable {
        return match name {
            _ if firewall => {
                "No service reading. This manager may be absent. Firewall rules remain unknown."
            }
            "Docker" => "The local rootless container check returned no reading.",
            "Desktop" => "Hyprland details may be unavailable in another desktop session.",
            _ => "Nautical could not complete this check. Expand for the reason.",
        }
        .into();
    }
    if firewall {
        return format!(
            "{} · Service state alone cannot confirm firewall rules.",
            service(e)
        );
    }
    if e["package_name"].is_string() {
        return package(e, status);
    }
    if status == Status::Attention && name == "Docker" {
        return "A container needs review. Expand to check its health and restart state.".into();
    }
    measurement(name, e).unwrap_or_else(|| {
        if status == Status::Attention {
            "Expand to review the flagged evidence.".into()
        } else {
            String::new()
        }
    })
}

pub(super) fn context(check: &Value, status: Status) -> Option<&'static str> {
    let e = &check["evidence"];
    match check["check"].as_str()? {
        "nftables.service" | "firewalld.service" | "ufw.service" => Some(
            "Review the manager you intend to use and its active rules separately. Another manager may be in use.",
        ),
        _ if status != Status::Attention => None,
        _ if e["package_name"].is_string() => Some(match e["finding"].as_str() {
            Some(BACKUP) => {
                "Pacman tracks some configuration files separately. A local edit can trigger this flag even when the altered file count is zero. Check which edits you meant to keep."
            }
            Some(METADATA) => {
                "Compare ownership, permissions and timestamps with the intended configuration. A metadata warning alone does not establish a change to file contents."
            }
            Some(UNREADABLE) => {
                "The file contents remain unverified. A checksum that could not be calculated gives no evidence of a mismatch."
            }
            Some(MISMATCH) => {
                "The calculated checksum differs from the package record. Review recent edits and compare with a trusted copy before replacing anything."
            }
            _ => {
                "Check recent local edits and package changes. A warning alone cannot establish whether the file contents changed."
            }
        }),
        "Assistant settings privacy" | "Assistant data privacy" | "Desktop state privacy" => Some(
            "Review who owns these items, whether they are links and which permissions are intended. The counts can overlap. A flag alone does not show that anyone accessed the data.",
        ),
        "Docker" => Some(
            "Check the reported container states for failed health checks, repeated restarts or stopped processes.",
        ),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn order_and_filters_leave_the_source_untouched() {
        let data = json!({"attention":2,"unavailable":1,"checks":[
            {"check":"Graphics","status":"observed","evidence":{}},
            {"check":"Failed services","status":"attention","evidence":{"count":2}},
            {"check":"Docker","status":"unavailable","reason":"Unknown"},
            {"check":"Space · root","status":"attention","evidence":{"used_pct":96,"avail_gib":1.2}}
        ]});
        let report = Report::read(&data).unwrap();
        let names = |filter: Filter| {
            report
                .rows
                .iter()
                .filter(|(status, _)| filter.shows(*status))
                .map(|(_, row)| row["check"].as_str().unwrap())
                .collect::<Vec<_>>()
        };
        assert_eq!(
            names(Filter::All),
            ["Failed services", "Space · root", "Docker", "Graphics"]
        );
        assert_eq!(
            names(Filter::Attention),
            ["Failed services", "Space · root"]
        );
        assert_eq!(names(Filter::Unavailable), ["Docker"]);
        assert_eq!(data["checks"][0]["check"], "Graphics");
        assert!(report.summary().contains("flagged"));
        assert!(interpretation(report.rows[1].1, Status::Attention).contains("96%"));
    }

    #[test]
    fn unknown_checks_and_inconsistent_counts_do_not_look_clear() {
        let mut data = json!({"attention":0,"unavailable":1,"checks":[
            {"check":"ufw.service","status":"unavailable","reason":"Unknown"}
        ]});
        let report = Report::read(&data).unwrap();
        assert!(report.summary().contains("No results"));
        assert!(interpretation(report.rows[0].1, Status::Unavailable).contains("remain unknown"));
        data["unavailable"] = json!(0);
        assert!(Report::read(&data).is_none());
        data["checks"][0] = json!({"check":"Unknown","status":"new","evidence":{}});
        assert!(Report::read(&data).is_none());
        data["checks"][0] = json!({"check":"Integrity · sudo","status":"observed",
            "evidence":{"package_name":"sudo","status":"ok","truncated":false,"finding":MISMATCH}});
        assert!(Report::read(&data).is_none());
    }

    #[test]
    fn package_differences_do_not_depend_on_the_altered_count() {
        let mut row = json!({"check":"Integrity · sudo","status":"attention","evidence":{
            "package_name":"sudo","status":"review_needed","truncated":false,
            "total_files":22,"altered_files":0
        }});
        for (finding, clue) in [
            (BACKUP, "zero"),
            (METADATA, "ownership"),
            (UNREADABLE, "unverified"),
            (MISMATCH, "trusted copy"),
        ] {
            row["evidence"]["finding"] = json!(finding);
            assert_eq!(interpretation(&row, Status::Attention), finding);
            assert!(context(&row, Status::Attention).unwrap().contains(clue));
        }
        row["evidence"]["truncated"] = json!(true);
        assert!(interpretation(&row, Status::Attention).contains("part of the result"));
    }

    #[test]
    fn legacy_or_unfamiliar_evidence_never_promotes_private_text() {
        let mut row = json!({"check":"Integrity · pacman","evidence":{
            "package_name":"pacman","status":"review_needed","truncated":false
        }});
        let legacy = interpretation(&row, Status::Attention);
        assert!(legacy.contains("warning"));
        row["evidence"]["finding"] = json!("private text");
        row["evidence"]["modified"] = json!(["/private/path"]);
        assert_eq!(interpretation(&row, Status::Attention), legacy);
        assert_eq!(plain("<b>&\t\n\0\u{202e}"), "<b>&\t\n��");
    }

    #[test]
    fn privacy_counts_can_overlap_and_unit_state_is_not_a_rule_check() {
        let row = json!({"check":"Assistant data privacy","evidence":{
            "checked":2,"group_or_other_bits":2,"unexpected_owner_or_type":1
        }});
        assert!(interpretation(&row, Status::Attention).contains("2 of 2"));
        assert!(
            context(&row, Status::Attention)
                .unwrap()
                .contains("overlap")
        );
        let unit = json!({"check":"nftables.service","evidence":{"active_state":"active"}});
        assert!(interpretation(&unit, Status::Observed).contains("cannot confirm"));
    }
}
