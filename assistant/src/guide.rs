//! Versioned reference notes, compiled as plain data into this package.
//! There is no template expansion or command execution.
use crate::engine::Reply;
use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{collections::BTreeSet, sync::LazyLock};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Catalog {
    topic: Vec<Topic>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Topic {
    id: String,
    title: String,
    source: String,
    body: String,
    #[serde(rename(serialize = "keywords"), serialize_with = "search_terms")]
    groups: Vec<Vec<String>>,
    #[serde(skip_serializing)]
    avoid: Vec<String>,
    #[serde(skip_serializing)]
    example: String,
}

// Only the searchable words cross the UI boundary. Group conjunctions and
// exclusions stay in the backend, where all clients use the same matcher.
fn search_terms<S>(groups: &[Vec<String>], serializer: S) -> Result<S::Ok, S::Error>
where
    S: serde::Serializer,
{
    groups
        .iter()
        .flatten()
        .collect::<BTreeSet<_>>()
        .serialize(serializer)
}

fn catalog() -> Result<Vec<Topic>> {
    let mut entries = Vec::new();
    let mut ids = BTreeSet::new();
    for part in [
        include_str!("../guides/system.toml"),
        include_str!("../guides/development.toml"),
        include_str!("../guides/nautical.toml"),
        include_str!("../guides/workstation.toml"),
        include_str!("../guides/shell.toml"),
        include_str!("../guides/foundations.toml"),
    ] {
        for topic in toml::from_str::<Catalog>(part)?.topic {
            ensure!(
                (2..=64).contains(&topic.id.len())
                    && topic.id.as_bytes()[0].is_ascii_lowercase()
                    && topic
                        .id
                        .bytes()
                        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
                    && ids.insert(topic.id.clone())
                    && (2..=5).contains(&topic.groups.len())
                    && topic.groups.iter().all(|group| !group.is_empty())
                    && topic.groups.iter().flatten().count() <= 128
                    && topic
                        .groups
                        .iter()
                        .flatten()
                        .chain(&topic.avoid)
                        .all(|term| term.len() <= 200 && !words(term).trim().is_empty())
                    && !topic.example.is_empty()
                    && [&topic.title, &topic.source]
                        .into_iter()
                        .all(|x| !x.is_empty() && x.len() <= 200 && !x.contains(char::is_control))
                    && (1..=1500).contains(&topic.body.len())
                    && !topic.body.contains(|c: char| c.is_control() && c != '\n'),
                "Invalid built-in reference entry"
            );
            entries.push(topic)
        }
    }
    ensure!(
        (1..=120).contains(&entries.len()),
        "Invalid reference length"
    );
    entries.sort_by_cached_key(|t| t.title.to_lowercase());
    Ok(entries)
}

static TOPICS: LazyLock<Result<Vec<Topic>>> = LazyLock::new(catalog);

fn words(input: &str) -> String {
    let parts = input
        .split(|ch: char| !ch.is_ascii_alphanumeric())
        .filter(|item| !item.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
        .to_ascii_lowercase();
    format!(" {parts} ")
}

fn matches(topic: &Topic, text: &str) -> bool {
    let has = |phrase: &String| text.contains(&words(phrase));
    !topic.avoid.iter().any(has) && topic.groups.iter().all(|group| group.iter().any(has))
}

fn single(question: &str) -> Option<&'static Topic> {
    // Only short conceptual questions. Do not infer a topic from a command,
    // file name, personal request or composite task.
    if question.len() > 250
        || question.contains(['\n', ';', '/', '|', '\x60', '{', '}', '='])
        || question.contains(" -")
        || question.contains(" and then ")
    {
        return None;
    }
    let normalized = words(question);
    if [
        "my",
        "mine",
        "currently",
        "today",
        "yesterday",
        "here",
        "right now",
        "this machine",
        "this computer",
        "this system",
        "instead",
        "also run",
        "error message",
        "in this log",
    ]
    .iter()
    .any(|term| normalized.contains(&format!(" {term} ")))
    {
        return None;
    }
    let mut hits = TOPICS
        .as_ref()
        .ok()?
        .iter()
        .filter(|topic| matches(topic, &normalized));
    let first = hits.next()?;
    hits.next().is_none().then_some(first)
}

fn display(topic: &Topic) -> String {
    format!(
        "{}\n\n{}\n\nNautical quick reference · {} · {}",
        topic.title,
        topic.body.trim(),
        topic.source,
        topic.id
    )
}

pub fn browse(id: Option<&str>) -> Result<Reply> {
    let all = TOPICS
        .as_ref()
        .map_err(|_| anyhow::anyhow!("Quick reference is unavailable in this build"))?;
    let rows = all
        .iter()
        .filter(|t| id.is_none_or(|name| name == t.id))
        .collect::<Vec<_>>();
    ensure!(
        !rows.is_empty(),
        "Unknown topic. Run nautical guide to list the available topics"
    );
    let text = if id.is_some() {
        display(rows[0])
    } else {
        let mut text =
            String::from("Nautical quick reference\nOpen a topic with nautical guide TOPIC\n");
        for topic in &rows {
            text.push_str(&format!("\n{:<28} {}", topic.id, topic.title));
        }
        text
    };
    Ok((text, json!({"schema":1,"topics":rows})))
}

fn reply(topic: &Topic) -> Reply {
    (
        display(topic),
        json!({
            "mode":"observation","decision":"answer","reason":"quick_reference","guide_id":topic.id,
            "applied":false,"preview":null,"evidence":[],"sources":[]
        }),
    )
}

pub fn answer(query: &str) -> Option<Reply> {
    single(query).map(reply)
}

/// A glossary lookup is narrower than a full tutorial. Keep the expanded
/// wording local to the reference catalog, never the model or a tool.
pub fn shorthand(lower: &str) -> Option<Reply> {
    if lower.len() > 144
        || lower.contains(['\n', '\r'])
        || lower.contains(" -")
        || lower.contains("--")
        || lower.starts_with(['-', '.'])
    {
        return None;
    }
    let question = lower.ends_with('?');
    let text = lower
        .trim_end_matches(['?', '.'])
        .trim()
        .trim_start_matches("please ");
    let text = [
        " please",
        " briefly",
        " in simple terms",
        " in plain english",
        " in short",
    ]
    .iter()
    .find_map(|end| text.strip_suffix(end))
    .unwrap_or(text)
    .trim_end_matches(',');
    if !text
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, ' ' | '.' | '-' | '_'))
    {
        return None;
    }
    let normalized = words(text);
    let comparison = normalized.contains(" vs ")
        || normalized.contains(" versus ")
        || text.starts_with("compare ");
    let intro = [
        "explain ",
        "briefly explain ",
        "describe ",
        "tell me about ",
        "compare ",
        "why keep ",
        "why commit ",
        "why track ",
        "why check in ",
        "why have ",
        "why add ",
    ]
    .iter()
    .find_map(|prefix| text.strip_prefix(prefix));
    if intro.is_none() && !comparison && !question {
        return None;
    }
    let subject = words(intro.unwrap_or(text));
    let tokens: Vec<_> = subject.split_whitespace().collect();
    // Some topic keywords are verbs used in longer how-to questions.
    // Do not turn a terse action, a state query or a personal request into a definition.
    let reserved = [
        "add", "apply", "approve", "check", "choose", "confirm", "diagnose", "display", "enable",
        "execute", "find", "import", "install", "list", "load", "logs", "next", "notes", "now",
        "read", "ready", "recall", "register", "reload", "remember", "restart", "run", "save",
        "scan", "set", "show", "start", "stop", "switch", "then", "unload", "verify", "view",
        "write",
    ];
    if tokens.is_empty() || tokens.len() > 12 || tokens.iter().any(|t| reserved.contains(t)) {
        return None;
    }
    // Reuse the ordinary concept guard, including its live-state exclusions.
    let mut hint = format!("what is {text}");
    if !crate::relevance::instructional(&hint) {
        return None;
    }
    if comparison {
        hint.push_str(" difference");
    }
    let topic = single(&hint)?;
    // The ordinary catalog matcher only needs a few anchors. For shorthand
    // require every subject word, including both sides of a comparison.
    let mut known = String::new();
    for term in topic.groups.iter().flatten() {
        let phrase = words(term);
        if subject.contains(&phrase) {
            known.push_str(&phrase);
        }
    }
    // A short qualifier such as "in version control" may occur in the
    // explanation rather than its keywords. Require the complete phrase.
    if let [.., "in" | "under" | "to", first, second] = tokens.as_slice() {
        let phrase = format!(" {first} {second} ");
        if words(&topic.body).contains(&phrase) {
            known.push_str(&phrase);
        }
    }
    let mut found = false;
    let mut divided = false;
    for word in tokens {
        if comparison && matches!(word, "vs" | "versus" | "and" | "with" | "to") {
            if divided || !found {
                return None;
            }
            divided = true;
            found = false;
        } else if matches!(
            word,
            "a" | "an" | "the" | "of" | "in" | "under" | "to" | "separate" | "linux"
        ) {
            continue;
        } else if known.contains(&format!(" {word} ")) {
            found = true;
        } else {
            return None;
        }
    }
    (found && comparison == divided).then(|| reply(topic))
}

#[cfg(test)]
pub(crate) fn examples() -> Vec<(String, String)> {
    catalog()
        .unwrap()
        .into_iter()
        .map(|card| (card.id, card.example))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn every_card_is_browsable_and_has_a_distinct_example() -> Result<()> {
        let topics = catalog()?;
        let (_, all) = browse(None)?;
        assert_eq!(all["topics"].as_array().unwrap().len(), topics.len());
        for card in topics {
            let (_, data) = browse(Some(&card.id))?;
            let row = &data["topics"][0];
            assert_eq!(row["id"], card.id);
            assert_eq!(row.as_object().unwrap().len(), 5);
            assert!(row["keywords"].as_array().is_some_and(|a| !a.is_empty()));
            assert!(row.get("avoid").is_none() && row.get("groups").is_none());
            let q = &card.example;
            assert!(
                crate::relevance::instructional(&q.to_ascii_lowercase()),
                "{q}"
            );
            assert_eq!(
                single(q).map(|t| t.id.as_str()),
                Some(card.id.as_str()),
                "{q}"
            );
        }
        assert!(browse(Some("../path")).is_err());
        Ok(())
    }
    #[test]
    fn shorthand_needs_a_complete_single_concept() {
        for (q, id) in [
            ("systemd unit?", "systemd-units"),
            ("explain a process group", "shell-process-group"),
            ("compare hard links and symbolic links", "shell-links"),
            ("shell vs terminal?", "shell-terminal"),
            ("ram versus swap", "memory-swap-ram"),
            ("snapshot vs backup?", "nautical-backup"),
            ("why track a rust lockfile?", "cargo-lockfile"),
            (
                "why keep a separate cargo.lock in version control?",
                "cargo-lockfile",
            ),
            (
                "why commit cargo.lock to version control?",
                "cargo-lockfile",
            ),
            ("cargo.toml vs cargo.lock", "cargo-lockfile"),
            ("stdout vs stderr", "shell-streams"),
        ] {
            assert_eq!(
                shorthand(q).map(|r| r.1["guide_id"].clone()),
                Some(json!(id)),
                "{q}"
            );
        }
        for q in [
            "cargo.lock",
            "why keep our cargo.lock?",
            "why keep cargo.lock in my project?",
            "explain this cargo.lock",
            "why did cargo.lock change?",
            "explain cargo.lock.bak",
            "explain /tmp/cargo.lock",
            "explain cargo.lock --locked",
            "explain cargo.lock using a different tool",
            "why commit cargo.lock and then restart cups.service?",
            "why commit cargo.lock; delete it",
            "explain cargo.lock and remove it",
            "commit cargo.lock?",
            "explain systemd service status",
            "systemd timer active?",
            "list systemd timers?",
            "systemd timer vs service and reboot?",
            "systemd timer vs backup?",
            "hard link vs symlink with ln?",
            "hard link vs symlink and snapshot vs backup?",
            "hard link vs a network share?",
            "hard link vs?",
            "hard link vs symlink vs hard link?",
            "compare systemd timer",
            "hard link vs linux?",
            "check nautical security?",
            "nautical model ready?",
            "project notes?",
            "why keep the current version of cargo.lock?",
            "explain free ram now",
            "how much ram is available right now?",
            "is systemd installed?",
        ] {
            assert!(shorthand(q).is_none(), "{q}");
        }
    }

    #[test]
    fn no_dynamic_or_ambiguous_lookups() {
        for q in [
            "what is my current kernel?",
            "which package owns /usr/bin/fish?",
            "how can i list package files with pacman --mystery?",
            "what is running here?",
            "how do i use docker compose and then rewrite the system?",
        ] {
            assert!(answer(q).is_none(), "{q}");
        }
    }
}
