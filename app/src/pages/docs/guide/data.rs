//! Parse the fixed local guide, never commands, links or markup.
use serde_json::Value;
use std::collections::HashSet;

pub(super) struct Topic {
    pub title: String,
    pub source: String,
    pub body: String,
    search: String,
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
        if id.len() < 2
            || !id.as_bytes()[0].is_ascii_lowercase()
            || !id
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
            || !seen.insert(id)
        {
            return None;
        }
        let title = field(&row["title"], 200, false)?;
        let source = field(&row["source"], 200, false)?;
        let body = field(&row["body"], 1500, true)?.trim_end_matches('\n');
        topics.push(Topic {
            title: title.to_owned(),
            source: source.to_owned(),
            body: body.to_owned(),
            search: format!("{id}\n{title}\n{source}\n{body}").to_ascii_lowercase(),
        });
    }
    Some(topics)
}

pub(super) fn matches(topics: &[Topic], query: &str) -> Vec<usize> {
    let query = query.to_ascii_lowercase();
    let words: Vec<_> = query.split_whitespace().collect();
    topics
        .iter()
        .enumerate()
        .filter(|(_, topic)| words.iter().all(|word| topic.search.contains(word)))
        .map(|(index, _)| index)
        .collect()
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
