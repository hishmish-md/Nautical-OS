//! Plain text helpers shared by the offline reader and identified guide replies.
use std::ops::Range;

pub fn valid_id(id: &str) -> bool {
    (2..=64).contains(&id.len())
        && id.as_bytes()[0].is_ascii_lowercase()
        && id
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

pub fn flag_topic(flag: &str) -> Option<&str> {
    flag.strip_prefix("--docs=").filter(|id| valid_id(id))
}

// Only recognize single, balanced, same-line delimiters in curated prose.
// Return UTF-8 byte ranges for Pango. Never interpret markup or escape sequences.
pub fn inline(text: &str) -> Option<(String, Vec<Range<u32>>)> {
    if text.len() > 2048 || !text.contains('`') || text.contains("``") || text.contains("\\`") {
        return None;
    }
    let mut out = String::with_capacity(text.len());
    let mut spans = Vec::new();
    let mut rest = text;
    while let Some((before, tail)) = rest.split_once('`') {
        let (term, after) = tail.split_once('`')?;
        if term.contains(['\r', '\n']) || term.trim().is_empty() || spans.len() == 64 {
            return None;
        }
        out.push_str(before);
        // In short Git status codes a leading or trailing space is significant.
        let quoted = term.trim() != term;
        if quoted {
            out.push('“');
        }
        let start = out.len() as u32;
        out.push_str(term);
        spans.push(start..out.len() as u32);
        if quoted {
            out.push('”');
        }
        rest = after;
    }
    out.push_str(rest);
    Some((out, spans))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_single_bounded_topic_id_can_cross_windows() {
        assert_eq!(flag_topic("--docs=cargo-lockfile"), Some("cargo-lockfile"));
        assert!(valid_id(&"a".repeat(64)));
        assert!(!valid_id(&"a".repeat(65)));
        for s in [
            "",
            "a",
            "-id",
            "0id",
            "Cargo.lock",
            "foo bar",
            "../sample",
            "a\nb",
            "x=1",
        ] {
            assert!(flag_topic(&format!("--docs={s}")).is_none());
        }
        assert!(flag_topic("--models=cargo-lockfile").is_none());
    }

    #[test]
    fn guide_terms_keep_case_bytes_and_significant_spaces() {
        let (text, ranges) =
            inline("Read · `Cargo.toml` & `Cargo.lock` with `<uid>`. `M ` / ` M`").unwrap();
        assert_eq!(
            text,
            "Read · Cargo.toml & Cargo.lock with <uid>. “M ” / “ M”"
        );
        let terms: Vec<_> = ranges
            .iter()
            .map(|r| &text[r.start as usize..r.end as usize])
            .collect();
        assert_eq!(terms, ["Cargo.toml", "Cargo.lock", "<uid>", "M ", " M"]);
    }

    #[test]
    fn literal_examples_and_ambiguous_delimiters_are_left_intact() {
        for text in [
            "text",
            "two ``x``",
            "```sh\necho `date`\n```",
            "see `foo` and `bar",
            "see `one\ntwo`",
            "see ` `",
            "escaped \\`x`",
            &"`x` ".repeat(65),
        ] {
            assert!(inline(text).is_none());
        }
    }
}
