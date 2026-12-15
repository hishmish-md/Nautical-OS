//! Parse the fixed local guide, never commands, links or markup.
use serde_json::Value;
use std::collections::HashSet;

pub(super) struct Topic {
    pub id: String,
    pub title: String,
    pub source: String,
    pub body: String,
    names: String,
    keywords: String,
    details: String,
}

// Keep labels single-line, and reject hidden terminal controls or directional
// overrides instead of changing what a command example appears to say.
fn field(raw: &Value, limit: usize, multiline: bool) -> Option<&str> {
    let text = raw.as_str()?;
    if text.len() > limit || text.trim().is_empty() || text.lines().count() > 64 {
        return None;
    }
    for ch in text.chars() {
        match ch {
            '\n' if multiline => (),
            '\u{00ad}'
            | '\u{061c}'
            | '\u{200b}'..='\u{200f}'
            | '\u{2028}'..='\u{202e}'
            | '\u{2060}'..='\u{206f}'
            | '\u{feff}' => return None,
            c if c.is_control() => return None,
            _ => (),
        }
    }
    Some(text)
}

pub(super) fn parse(data: &Value) -> Option<Vec<Topic>> {
    let rows = data.get("topics")?.as_array()?;
    if data.get("schema")?.as_u64() != Some(1) || !(1..=120).contains(&rows.len()) {
        return None;
    }
    let mut seen = HashSet::new();
    let mut topics = Vec::with_capacity(rows.len());
    for row in rows {
        let id = field(&row["id"], 64, false)?;
        if !crate::reference::valid_id(id) || !seen.insert(id) {
            return None;
        }
        let title = field(&row["title"], 200, false)?;
        let source = field(&row["source"], 200, false)?;
        let body = field(&row["body"], 1500, true)?.trim_end_matches('\n');
        // Earlier schema 1 builds have no keyword field.
        let mut keywords = String::new();
        if let Some(terms) = row.get("keywords") {
            let terms = terms.as_array()?;
            if terms.len() > 128 {
                return None;
            }
            for term in terms {
                keywords.push_str(field(term, 200, false)?);
                keywords.push('\n');
            }
            keywords.make_ascii_lowercase();
        }
        topics.push(Topic {
            id: id.to_owned(),
            title: title.to_owned(),
            source: source.to_owned(),
            body: body.to_owned(),
            names: format!("{id}\n{title}").to_ascii_lowercase(),
            keywords,
            details: format!("{source}\n{body}").to_ascii_lowercase(),
        });
    }
    Some(topics)
}

fn contains(text: &str, word: &str, prefix: bool) -> bool {
    if !word.bytes().all(|b| b.is_ascii_alphanumeric()) {
        // Keep IDs, paths and command options literal.
        return text.contains(word);
    }
    text.split(|c: char| !c.is_ascii_alphanumeric())
        .any(|token| token == word || (prefix && token.starts_with(word)))
}

pub(super) fn matches(topics: &[Topic], query: &str) -> Vec<usize> {
    let query = query.trim().to_ascii_lowercase();
    if query.is_empty() {
        return (0..topics.len()).collect();
    }
    let words: Vec<_> = query
        .split_whitespace()
        .map(|word| {
            let trimmed = word.trim_end_matches(['?', '!', ',', '.']);
            if !trimmed.is_empty() && trimmed.bytes().all(|b| b.is_ascii_alphanumeric()) {
                trimmed
            } else {
                word
            }
        })
        .collect();
    let mut hits: Vec<_> = topics
        .iter()
        .enumerate()
        .filter_map(|(index, topic)| {
            if topic.id == query {
                return Some((0, index));
            }
            let mut rank = 1;
            for word in &words {
                if contains(&topic.names, word, true) {
                    continue;
                }
                if contains(&topic.keywords, word, true) {
                    rank += 1;
                } else if contains(&topic.details, word, false) {
                    rank += 4;
                } else {
                    return None;
                }
            }
            Some((rank, index))
        })
        .collect();
    // Break ties by the original catalog order.
    hits.sort_unstable();
    hits.into_iter().map(|(_, index)| index).collect()
}

// The guide's optional sh example must be a complete block on its own lines.
// Anything else stays literal, including unmatched fences and additional blocks.
pub(super) fn example(body: &str) -> Option<(&str, &str, &str)> {
    let (before, rest) = body.split_once("```sh\n")?;
    let (code, after) = rest.split_once("\n```")?;
    if (!before.is_empty() && !before.ends_with('\n'))
        || (!after.is_empty() && !after.starts_with('\n'))
        || code.trim().is_empty()
        || [before, code, after]
            .iter()
            .any(|part| part.contains("```"))
    {
        return None;
    }
    Some((
        before.trim_end_matches('\n'),
        code,
        after.trim_start_matches('\n'),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn guide() -> Value {
        json!({"schema":1,"topics":[
            {"id":"unit-state","title":"Check a service","source":"systemctl(1)",
             "body":"Show the active state.\n```sh\nsystemctl is-active example.service\n```\nRead the result."},
            {"id":"storage","title":"Disk usage","source":"Nautical handbook",
             "body":"Use <df> & read the available space."}
        ]})
    }

    #[test]
    fn literal_case_insensitive_filter_is_local_and_ordered() {
        let topics = parse(&guide()).unwrap();
        assert_eq!(matches(&topics, " "), [0, 1]);
        assert_eq!(matches(&topics, "SERVICE   active"), [0]);
        assert_eq!(matches(&topics, "unit-state"), [0]);
        assert_eq!(matches(&topics, "handbook  SPACE"), [1]);
        assert!(matches(&topics, ".*").is_empty());
        assert_eq!(matches(&topics, "<df> &"), [1]);
        assert!(matches(&topics, "available service").is_empty());
    }

    #[test]
    fn topic_link_and_file_name_keep_the_full_title_and_case() {
        let mut data = guide();
        data["topics"][0]["body"] = json!("See cargo-lockfile.");
        data["topics"][1] = json!({
            "id":"cargo-lockfile", "title":"Understand Cargo.toml and Cargo.lock",
            "source":"The Cargo Book", "body":"Read `Cargo.toml` and `Cargo.lock`."
        });
        let topics = parse(&data).unwrap();
        assert_eq!(matches(&topics, "Cargo.lock"), [1]);
        assert_eq!(matches(&topics, "cargo-lockfile"), [1, 0]);
        assert_eq!(topics[1].title, "Understand Cargo.toml and Cargo.lock");
        assert_eq!(topics[1].body, "Read `Cargo.toml` and `Cargo.lock`.");
    }

    #[test]
    fn synonyms_mix_with_names_and_exact_body_words() {
        let mut data = guide();
        data["topics"][0]["keywords"] = json!(["daemon", "service health"]);
        let topics = parse(&data).unwrap();
        assert_eq!(matches(&topics, "DAEM   active?"), [0]);
        assert_eq!(matches(&topics, "unit HEALTH"), [0]);
        assert_eq!(matches(&topics, "systemctl is-active"), [0]);
        assert!(matches(&topics, "ctive").is_empty());
        assert!(matches(&topics, "daemon space").is_empty());
        assert_eq!(matches(&topics, "disk usag"), [1]);
    }

    #[test]
    fn ids_and_titles_precede_incidental_mentions() {
        let mut data = guide();
        data["topics"][0]["body"] = json!("See storage for disk usage.");
        data["topics"][0]["keywords"] = json!(["disk"]);
        data["topics"][1]["keywords"] = json!([]);
        let topics = parse(&data).unwrap();
        assert_eq!(matches(&topics, "storage"), [1, 0]);
        assert_eq!(matches(&topics, "disk"), [1, 0]);
        assert_eq!(matches(&topics, "usage"), [1, 0]);
        assert_eq!(matches(&topics, ""), [0, 1]);
        assert_eq!(topics[1].id, "storage");
    }

    #[test]
    fn keywords_are_optional_bounded_single_line_data() {
        assert!(parse(&guide()).is_some());
        for terms in [
            Value::Null,
            json!("service"),
            json!(["bad\nterm"]),
            json!(["bad\u{202e}term"]),
            json!(["x".repeat(201)]),
            json!(vec!["x"; 129]),
        ] {
            let mut data = guide();
            data["topics"][0]["keywords"] = terms;
            assert!(parse(&data).is_none());
        }
    }

    #[test]
    fn require_the_versioned_bounded_catalog() {
        for value in [
            Value::Null,
            json!({"schema":1,"topics":[]}),
            json!({"topics":[{}]}),
        ] {
            assert!(parse(&value).is_none());
        }
        let mut data = guide();
        data["schema"] = json!(2);
        assert!(parse(&data).is_none());
        data["schema"] = json!(1);
        data["topics"][1]["id"] = json!("unit-state");
        assert!(parse(&data).is_none());
        data["topics"] = Value::Array((0..121).map(|i| json!({"id":format!("id-{i}"),"title":"Title","body":"Body","source":"Source"})).collect());
        assert!(parse(&data).is_none());
    }

    #[test]
    fn reject_hidden_and_oversized_content() {
        for (key, text) in [
            ("id", "oops/unsafe"),
            ("id", "---"),
            ("id", "1alias"),
            ("id", "x"),
            ("source", "one\ntwo"),
            ("title", "a\tb"),
            ("title", "\0"),
            ("body", "\u{1b}[32m"),
            ("body", "text\u{202e}hidden"),
            ("body", "a\u{200b}b"),
            ("body", "   "),
            ("body", "a\rhidden"),
        ] {
            let mut data = guide();
            data["topics"][0][key] = json!(text);
            assert!(parse(&data).is_none());
        }
        let mut data = guide();
        data["topics"][0]["body"] = json!("x".repeat(1500));
        assert!(parse(&data).is_some());
        data["topics"][0]["body"] = json!("x".repeat(1501));
        assert!(parse(&data).is_none());
    }

    #[test]
    fn sh_examples_are_literal_and_must_be_complete() {
        let topics = parse(&guide()).unwrap();
        assert_eq!(
            example(&topics[0].body),
            Some((
                "Show the active state.",
                "systemctl is-active example.service",
                "Read the result."
            ))
        );
        assert_eq!(
            example("```sh\n  echo '<a>'\n```"),
            Some(("", "  echo '<a>'", ""))
        );
        for text in [
            "inline ```sh\ndf\n```",
            "```sh\ndf",
            "```sh\nx\n```tail",
            "```sh\na\n```\n```sh\nb\n```",
        ] {
            assert!(example(text).is_none());
        }
    }
}
