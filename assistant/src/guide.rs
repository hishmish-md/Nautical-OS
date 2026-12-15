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

pub fn answer(query: &str) -> Option<Reply> {
    let topic = single(query)?;
    Some((
        display(topic),
        json!({
            "mode":"observation","decision":"answer","reason":"quick_reference","guide_id":topic.id,
            "applied":false,"preview":null,"evidence":[],"sources":[]
        }),
    ))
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
