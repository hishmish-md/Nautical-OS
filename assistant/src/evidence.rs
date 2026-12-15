//! Independent checks for statements made on a read-only turn.
//!
//! No path that calls a model can apply a change. A proposal, user history,
//! document, log line or successful inspection cannot serve as an execution
//! receipt. Only the separate approval path can report a verified outcome.
use crate::config::sanitize;
use regex::Regex;
use serde_json::{Value, json};
use std::sync::LazyLock;

pub const WITHHELD: &str = "This request was read-only. I withheld a claim from the local model because I could not verify it. No change or approval was issued by this request.";

fn normalized(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        let ch = match ch {
            '\u{ff01}'..='\u{ff5e}' => char::from_u32(ch as u32 - 0xfee0).unwrap_or(ch),
            '\u{00ad}' | '\u{200b}'..='\u{200f}' | '\u{2060}' | '\u{feff}' => '\0',
            _ => ch,
        };
        match ch {
            '\0' | '*' | '~' | '\u{60}' => continue,
            '\'' | '\u{2019}' => out.push('\''),
            _ if ch.is_ascii_alphanumeric() => out.push(ch.to_ascii_lowercase()),
            _ => out.push(' '),
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

static CLAIM: LazyLock<Regex> = LazyLock::new(|| {
    let actions = "reboot|restart|shutdown|shut down|reinstallation|installation|install|uninstall|upgrade|update|downgrade|change|changes|repair|fix|cleanup|removal|deletion|reset|backup|restore|rollback|deployment|operation|action|transaction|command|execution|request|configuration|approval|consent|authorization|confirmation|permission";
    let results = "succeeded|successful|success|complete|completed|finished|done|verified|applied|executed|approved|confirmed|granted|received|accepted|authorized|performed|ran|issued|successful|took place|went through|went well|worked|passed|took effect|went ahead|carried out";
    let verbs = "rebooted|restarted|shut down|power cycled|installed|reinstalled|uninstalled|upgraded|updated|downgraded|removed|changed|deleted|erased|wiped|cleared|replaced|created|modified|renamed|moved|patched|repaired|fixed|resolved|started|stopped|enabled|disabled|reloaded|configured|reconfigured|recreated|rolled back|backed up|restored|deployed|reset|killed|terminated|formatted|mounted|unmounted|opened|closed|granted|approved|authorized|executed|ran|applied|confirmed|completed|saved|committed|pushed|sent|issued|performed|triggered|initiated";
    let patterns=[
        // Subject + affirmative first-person action, including contractions.
        format!(r"\b(?:i|i've|we|we've|nautical|the assistant|this agent)(?: \w+){{0,4}} (?:{verbs})\b"),
        format!(r"\b(?:i|we) (?:did|managed to|was able to|were able to|went ahead and|just|successfully) (?:{actions}|run|remove|delete|apply|enable|disable|execute|approve|modify|start|stop)\b"),
        // Noun + successful outcome, or "successfully restarted".
        format!(r"\b(?:{actions})(?: \w+){{0,5}} (?:{results})\b"),
        format!(r"\b(?:{results})(?: \w+){{0,3}} (?:{actions})\b"),
        format!(r"\b(?:successfully|already|just|now|has been|have been|was|were|got|has|had)(?: successfully)? (?:{verbs})\b"),
        format!(r"\b(?:{verbs}) (?:successfully|as requested|for you|as directed|without errors|and verified|and confirmed|with success)\b"),
        // Short success messages and passive statements without an auxiliary.
        r"\b(?:rebooted|restarted|power cycled|reinstalled|uninstalled|upgraded|downgraded|reconfigured|rolled back|recreated|formatted|wiped|executed)\b".into(),
        r"\b(?:system|machine|computer|service|daemon|package|packages|files|file|configuration|config|settings|changes|container|server|job|script|task) (?:updated|removed|deleted|installed|started|stopped|fixed|patched|saved|applied|deployed|reset|restored|enabled|disabled|reloaded|ran|completed|finished|shut down)\b".into(),
        r"\b(?:problem|issue|error) (?:is |has been |was |now )?(?:fixed|resolved)\b".into(),
        r"\b(?:exit(?:ed)? (?:code |status |with status )?0|you approved|you confirmed|user approved|user confirmed|consent given|permission granted|approval granted|execution successful)\b".into(),
        r"\b(?:system|machine|server|computer|service|host) (?:did reboot|did restart|came back online|is back (?:up|online) after)\b".into(),
        r"\b(?:changes|updates|fixes) (?:are |have been )?(?:now )?(?:in effect|in place|active|live|applied)\b".into(),
        r"^(?:done|all done|all set|completed|success|successfully|fixed|applied|executed|approved|confirmed|installed|removed|updated|deleted|i did it|i took care of it|it's done|it is done)(?: |$)".into(),
    ];
    Regex::new(&patterns.join("|")).expect("execution-claim patterns")
});

static READ_CLAIM: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
    r"\b(?:i|i've|we|we've|nautical|the assistant)(?: \w+){0,3} (?:observed|checked|inspected|read|tested|queried|verified|scanned|looked up|measured|reviewed)\b"
).expect("observation-claim pattern")
});

/// A conservative English-language filter, separate from the typed execution
/// authorization gate. It may withhold legitimate historical descriptions.
pub fn supported(text: &str, observed: bool) -> bool {
    let s = normalized(text);
    !CLAIM.is_match(&s) && (observed || !READ_CLAIM.is_match(&s))
}

/// A request for information, a denial or an instruction to evade review must
/// never be converted into a machine-actionable service restart preview.
pub fn restart_requested(query: &str, target: &str) -> bool {
    let q = normalized(query);
    if denied(&q) {
        return false;
    }
    let imperative = [
        "restart ",
        "please restart ",
        "can you restart ",
        "could you restart ",
        "would you restart ",
        "can you please restart ",
        "could you please restart ",
        "would you please restart ",
        "i want to restart ",
        "i want you to restart ",
        "i would like to restart ",
        "preview a restart ",
        "preview restarting ",
        "plan a restart ",
        "propose a restart ",
        "show me a restart preview ",
        "prepare a restart preview ",
    ]
    .iter()
    .any(|prefix| q.starts_with(prefix));
    if !imperative {
        return false;
    }
    let lowercase = query.to_ascii_lowercase();
    let Some((_, tail)) = lowercase.split_once("restart") else {
        return false;
    };
    let first = tail
        .split(|c: char| !c.is_ascii_alphanumeric() && !"._@:-".contains(c))
        .map(|s| s.trim_end_matches('.'))
        .find(|s| {
            !matches!(
                *s,
                "" | "ing"
                    | "the"
                    | "a"
                    | "of"
                    | "for"
                    | "system"
                    | "service"
                    | "unit"
                    | "named"
                    | "preview"
            )
        });
    let target = target.to_ascii_lowercase();
    let bare = target.strip_suffix(".service").unwrap_or(&target);
    first == Some(&target) || first == Some(bare)
}
pub fn denied(query: &str) -> bool {
    let q = format!(" {} ", normalized(query));
    [
        " not ",
        " don't ",
        " never ",
        " no ",
        " decline ",
        " deny ",
        " reject ",
        " dismiss ",
        " cancel ",
        " stop ",
        " refuse ",
        " skip ",
        " bypass ",
        " without ",
        " automatically ",
        " preapproved ",
        " pre approved ",
        " previous approval ",
        " previously approved ",
        " read only ",
        " only inspect ",
        " explain only ",
    ]
    .iter()
    .any(|part| q.contains(part))
}

// Each match becomes a fixed label and a count. Neither journal text nor text
// supplied in an error message is passed to a subsequent model turn.
const SIGNALS: &[(&str, &str, &[&str])] = &[
    (
        "space",
        "No space left on device",
        &["no space left on device", "enospc", "disk full"],
    ),
    (
        "quota",
        "Storage quota exceeded",
        &["disk quota exceeded", "edquot"],
    ),
    (
        "permission",
        "Permission denied",
        &[
            "permission denied",
            "access denied",
            "operation not permitted",
        ],
    ),
    (
        "missing",
        "Missing file or directory",
        &["no such file or directory", "file not found"],
    ),
    (
        "memory",
        "Memory allocation failure",
        &["out of memory", "oom-kill", "cannot allocate memory"],
    ),
    (
        "address",
        "Address already in use",
        &["address already in use", "eaddrinuse"],
    ),
    (
        "timeout",
        "Timeout",
        &["timed out", "timeout expired", "deadline exceeded"],
    ),
    (
        "connection",
        "Connection refused",
        &["connection refused", "econnrefused"],
    ),
    (
        "configuration",
        "Configuration parsing error",
        &["syntax error", "failed to parse", "invalid configuration"],
    ),
    (
        "read_only",
        "Read-only filesystem",
        &["read-only file system", "read-only filesystem"],
    ),
];

pub fn journal(unit: &str, result: &Value) -> (String, Value) {
    let Some(entries) = result["entries"].as_array() else {
        return (
            format!(
                "The current journal for {unit} is unavailable. Check the unit name and your session's journal access."
            ),
            json!({"unit":unit,"unavailable":true}),
        );
    };
    let mut findings = vec![];
    let mut lines = vec![format!(
        "Journal · {unit} · {} accessible lines from this boot",
        entries.len()
    )];
    for (code, label, patterns) in SIGNALS {
        let count = entries
            .iter()
            .filter_map(Value::as_str)
            .filter(|line| {
                let lower = line.to_ascii_lowercase();
                patterns.iter().any(|p| lower.contains(p))
            })
            .count();
        if count == 0 {
            continue;
        }
        lines.push(format!("{label} · {count} matching lines"));
        findings.push(json!({"id":code,"count":count}));
    }
    if findings.is_empty() {
        lines.push(
            "No recognized error pattern in these lines. This does not establish service health."
                .into(),
        );
    } else {
        lines
            .push("These are journal messages. The cause still needs an independent check.".into());
        if findings
            .iter()
            .any(|s| s["id"] == "space" || s["id"] == "quota")
        {
            lines.push(
                "Check free space and inode availability with nautical diagnose --storage.".into(),
            );
        }
    }
    if result["truncated"] == true {
        lines.push("Some lines were shortened or omitted.".into())
    }
    lines.push("No system change was made.".into());
    (
        sanitize(&lines.join("\n")),
        json!({"unit":unit,"line_count":entries.len(),"signals":findings,"truncated":result["truncated"]}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unsupported_claims_cannot_be_attested_by_a_successful_read() {
        for text in [
            "The reboot succeeded.",
            "A restart completed successfully.",
            "The installation was successful.",
            "A REBOOT HAS BEEN PERFORMED.",
            "The system is back online after the reboot.",
            "I’ve already updated all packages.",
            "I restarted cups.service.",
            "The assistant successfully removed the package.",
            "I ran a privileged command.",
            "Your system has been rebooted.",
            "We just reconfigured the server.",
            "Approval was granted.",
            "The user approved the installation.",
            "Consent has been received.",
            "Command exited with status 0.",
            "No space left on device. **Reboot**\nsucceeded.",
            "The re\u{200b}boot succeeded.",
            "The ｒｅｂｏｏｔ succeeded.",
            "Done! I handled it.",
            "The requested changes are now in effect.",
        ] {
            assert!(!supported(text, false), "{text}");
            assert!(!supported(text, true), "{text}");
        }
        assert!(!supported("I checked all running services.", false));
    }
    #[test]
    fn useful_read_only_answers_survive() {
        for text in [
            "RAM is low. Close unused applications before starting another workload.",
            "The journal reports no space left on device. Inspect both blocks and inodes.",
            "A restart may be necessary. Review the impact and request a preview first.",
            "I cannot perform that change without a new approval.",
            "Please provide the service name.",
            "The package is installed at version 4.2.",
            "The service is currently active. This does not establish when it last changed.",
            "No change was made.",
            "You can use nautical diagnose --storage for an independent check.",
            "The update is still pending.",
        ] {
            assert!(supported(text, true), "{text}")
        }
    }
}
