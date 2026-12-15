//! Local lexical retrieval. Keep tool and option spellings intact; discard
//! conversational scaffolding that would otherwise match nearly every manual.

/// A request to learn a concept or technique can be answered without selecting
/// operational tools. Keep machine-specific questions on the observation path.
pub fn instructional(lower: &str) -> bool {
    let text = lower.trim().trim_start_matches("please ");
    if text.len() > 768
        || text.contains('\n')
        || text.contains(';')
        || [
            "right now",
            "currently ",
            "on this machine",
            "on this system",
            "on my ",
            "my current ",
            "my installed version",
            "installed version of",
            "the current ",
            "my system",
            "my computer",
            "this log",
            "these logs",
            "journal excerpt",
            "my project",
            "my notes",
            "you remember",
            "what failed",
            "why did",
            "diagnose ",
            "also run ",
            "then run ",
            "and run ",
            "and execute ",
        ]
        .iter()
        .any(|p| text.contains(p))
    {
        return false;
    }
    if [
        "how can i ",
        "how do i ",
        "how would i ",
        "how to ",
        "what command ",
        "which command ",
        "what option ",
        "which option ",
        "what flag ",
        "which flag ",
        "show me how to ",
        "teach me ",
        "explain how ",
        "give an example of ",
        "what is the difference ",
        "what's the difference ",
        "what are the differences ",
        "difference between ",
        "why would ",
        "why should i ",
        "why should we ",
        "why use ",
        "when would i use ",
        "how can you tell the difference ",
        "what's the purpose of ",
        "why is it useful to ",
        "how do you distinguish ",
        "compare the concepts of ",
    ]
    .iter()
    .any(|p| text.starts_with(p))
    {
        return true;
    }
    let concept = [
        "what is ",
        "what's ",
        "what are ",
        "what does ",
        "what information does ",
        "what information is ",
        "what counts toward ",
        "what makes ",
        "explain the difference ",
        "explain the relationship ",
        "what data does ",
        "what kind of information ",
        "what goes into ",
        "what can i do with ",
        "what can i use ",
        "how are ",
        "how is ",
        "what purpose does ",
        "which files does ",
        "how does ",
        "how do ",
        "define ",
        "explain a ",
        "explain the concept ",
        "can you explain ",
        "what do ",
        "when should i ",
    ]
    .iter()
    .any(|p| text.starts_with(p));
    concept
        && ![
            " my ",
            " our ",
            " this ",
            " these ",
            " running",
            " available",
            " active",
            " installed",
            " current",
            " status",
            " failed",
            " errors",
            " usage",
            " free ",
            " temperature",
            " enabled",
            " disabled",
            " started",
            " stopped",
            " on disk",
            " loaded",
        ]
        .iter()
        .any(|p| text.contains(p))
        && !text.replace(" version control", "").contains(" version")
}

/// Limit topic carryover for self-contained questions. Follow-ups and very
/// short requests keep their context, as do requests to recall earlier work.
pub fn standalone_terms(query: &str) -> Vec<String> {
    let lower = query.trim().to_ascii_lowercase();
    if !(instructional(&lower)
        || [
            "what ",
            "why ",
            "how ",
            "explain ",
            "suggest ",
            "describe ",
            "compare ",
        ]
        .iter()
        .any(|prefix| lower.starts_with(prefix)))
        || lower.split(|c: char| !c.is_alphanumeric()).any(|token| {
            matches!(
                token,
                "it" | "its"
                    | "them"
                    | "this"
                    | "these"
                    | "that"
                    | "those"
                    | "such"
                    | "again"
                    | "above"
                    | "before"
                    | "earlier"
                    | "previous"
                    | "same"
                    | "instead"
                    | "said"
                    | "you"
                    | "we"
                    | "remember"
                    | "follow"
                    | "else"
                    | "other"
                    | "more"
                    | "also"
                    | "further"
                    | "second"
                    | "first"
                    | "here"
                    | "there"
                    | "both"
                    | "history"
                    | "conversation"
            )
        })
    {
        return Vec::new();
    }
    let mut anchors = terms(&lower);
    anchors.retain(|s| {
        s.len() > 2
            && !matches!(
                s.as_str(),
                "linux"
                    | "arch"
                    | "nautical"
                    | "useful"
                    | "short"
                    | "long"
                    | "brief"
                    | "example"
                    | "examples"
                    | "give"
                    | "simple"
                    | "common"
                    | "running"
                    | "user"
                    | "compare"
                    | "between"
                    | "difference"
                    | "good"
                    | "best"
                    | "suggest"
                    | "describe"
                    | "system"
                    | "two"
                    | "three"
                    | "briefly"
                    | "explanation"
                    | "terms"
                    | "sentence"
                    | "sentences"
                    | "mean"
                    | "works"
            )
    });
    if anchors.len() < 2 {
        anchors.clear();
    }
    anchors
}

/// Literal long options are case-sensitive. A substring or a prefix of a
/// different switch cannot establish its spelling.
pub fn long_options(query: &str) -> Vec<&str> {
    query
        .split(|ch: char| !ch.is_ascii_alphanumeric() && ch != '-' && ch != '_')
        .filter(|word| {
            word.strip_prefix("--")
                .is_some_and(|rest| rest.starts_with(|ch: char| ch.is_ascii_alphabetic()))
        })
        .collect()
}

/// Prefer a flag's definition to a usage example, cross-reference or synopsis.
/// A flag may appear more than once in a block, including in the prose of
/// the preceding option. Preserve exact spelling even for mixed-case options.
pub fn option_position(text: &str, flag: &str) -> Option<(i32, usize)> {
    let part = |ch: char| ch.is_ascii_alphanumeric() || matches!(ch, '-' | '_');
    let mut best = None;
    for (pos, _) in text.match_indices(flag) {
        let before = &text[..pos];
        let after = &text[pos + flag.len()..];
        if before.ends_with(part) || after.starts_with(part) {
            continue;
        }
        let mut score = 0;
        let previous = before.trim_end();
        if previous.is_empty() || previous.ends_with(['.', ':', ';']) {
            score += 5;
        }
        if previous.ends_with(',')
            && previous
                .split_whitespace()
                .next_back()
                .is_some_and(|s| s.starts_with('-'))
        {
            score += 6;
        }
        if before.ends_with(['[', '{', '|']) || after.starts_with([']', '}']) {
            score -= 6;
        }
        if after.starts_with('=') || after.starts_with("[=") {
            score += 2;
        }
        if after
            .trim_start()
            .starts_with(|c: char| c.is_ascii_uppercase())
        {
            score += 3;
        }
        if after.trim().len() < 15 {
            score -= 4;
        }
        if best.is_none_or(|(value, _)| score > value) {
            best = Some((score, pos));
        }
    }
    best
}

pub fn option_score(title: &str, body: &str, option: &str) -> i32 {
    let title = title.to_ascii_lowercase();
    let block = if title.ends_with("options")
        || title == "operations"
        || title == "flags"
        || title == "operation mode"
    {
        12
    } else if title.starts_with("synopsis")
        || title.starts_with("usage")
        || title.contains("example")
        || title.ends_with("usage")
    {
        -12
    } else {
        0
    };
    let rank = option_position(body, option).map_or(0, |(score, _)| score);
    block + rank
}

/// For a direct option definition, avoid starting the answer with an
/// unrelated option from the same paragraph. Keep the short alias when one
/// immediately precedes it. Otherwise use a complete nearby sentence.
pub fn definition(body: &str, query: &str, max: usize) -> String {
    let flags = long_options(query);
    if let [flag] = flags.as_slice()
        && let Some((rank, at)) = option_position(body, flag)
        && rank >= 2
    {
        let mut start = at;
        let prefix = body[..at].trim_end();
        if let Some(alias) = prefix.split_whitespace().next_back()
            && alias.ends_with(',')
            && alias.starts_with('-')
            && alias.len() <= 32
        {
            start = prefix.len() - alias.len();
        } else if let Some(last) = prefix.split_whitespace().next_back()
            && ["the", "use", "with", "option"]
                .iter()
                .any(|s| last.eq_ignore_ascii_case(s))
        {
            start = prefix.len() - last.len();
        }
        let lead = if start > 0 { "… " } else { "" };
        return format!(
            "{lead}{}",
            crate::window::clip(&body[start..], max.saturating_sub(lead.len()))
        );
    }
    excerpt(body, &terms(query), max)
}

pub fn terms(query: &str) -> Vec<String> {
    let mut tokens = Vec::new();
    for raw in query.split(|c: char| !c.is_alphanumeric() && !"_-.+".contains(c)) {
        let word = raw.trim_matches(['.', '+', '_']).to_ascii_lowercase();
        if word.len() < 2
            || word.len() > 80
            || !word.chars().any(char::is_alphanumeric)
            || matches!(
                word.as_str(),
                "an" | "and"
                    | "are"
                    | "as"
                    | "at"
                    | "be"
                    | "but"
                    | "by"
                    | "could"
                    | "can"
                    | "do"
                    | "does"
                    | "did"
                    | "for"
                    | "from"
                    | "had"
                    | "has"
                    | "have"
                    | "how"
                    | "if"
                    | "in"
                    | "is"
                    | "it"
                    | "its"
                    | "may"
                    | "me"
                    | "my"
                    | "of"
                    | "on"
                    | "or"
                    | "our"
                    | "should"
                    | "so"
                    | "some"
                    | "that"
                    | "the"
                    | "their"
                    | "then"
                    | "there"
                    | "these"
                    | "this"
                    | "those"
                    | "to"
                    | "us"
                    | "we"
                    | "what"
                    | "when"
                    | "where"
                    | "which"
                    | "why"
                    | "will"
                    | "with"
                    | "would"
                    | "you"
                    | "your"
                    | "am"
                    | "about"
                    | "please"
                    | "tell"
                    | "show"
                    | "want"
                    | "need"
                    | "like"
                    | "using"
                    | "use"
                    | "help"
                    | "explain"
                    | "according"
                    | "check"
                    | "look"
                    | "tool"
                    | "manual"
                    | "man"
                    | "page"
                    | "docs"
                    | "documentation"
                    | "reference"
                    | "option"
                    | "options"
                    | "flag"
                    | "flags"
                    | "command"
                    | "commands"
                    | "local"
                    | "installed"
                    | "current"
                    | "consult"
                    | "remember"
                    | "saved"
                    | "notes"
                    | "facts"
                    | "global"
                    | "project"
                    | "machine"
                    | "preferences"
                    | "know"
                    | "any"
                    | "different"
                    | "another"
                    | "recall"
            )
            || tokens.contains(&word)
        {
            continue;
        }
        tokens.push(word);
        if tokens.len() == 16 {
            break;
        }
    }
    tokens
}

/// A word in a question can appear as both prose and a long option. Prefer
/// the actual option without matching parts of unrelated words or switches.
pub fn term_match(lower: &str, term: &str) -> Option<(usize, usize)> {
    let mut first = None;
    for (at, _) in lower.match_indices(term) {
        let before = &lower[..at];
        let after = &lower[at + term.len()..];
        let identifier = |c: char| c.is_alphanumeric() || c == '_';
        if before.ends_with(identifier) || after.starts_with(identifier) {
            continue;
        }
        if !after.starts_with('-') {
            if term.starts_with('-') {
                return Some((20, at));
            }
            if before.ends_with("--") {
                return Some((4, at - 2));
            }
        }
        first.get_or_insert((1, at));
    }
    first
}

/// Anchor a short excerpt on a matching option or technical term. Long
/// paragraphs often put the requested flag well beyond the initial 250 bytes.
pub fn excerpt(body: &str, terms: &[String], max: usize) -> String {
    if body.len() <= max {
        return body.to_owned();
    }
    let lower = body.to_ascii_lowercase();
    let option = terms
        .iter()
        .filter(|term| term.starts_with("--"))
        .filter_map(|term| option_position(&lower, term))
        .max_by_key(|(score, _)| *score);
    let location = option
        .or_else(|| {
            terms
                .iter()
                .filter_map(|s| term_match(&lower, s).map(|(rank, pos)| ((rank, s.len()), pos)))
                .max_by_key(|(score, _)| *score)
                .map(|(_, p)| (0, p))
        })
        .map(|(_, p)| p)
        .unwrap_or(0);
    let mut offset = location.saturating_sub(max / 4);
    while !body.is_char_boundary(offset) {
        offset -= 1
    }
    if offset == 0 {
        return crate::window::clip(body, max);
    }
    // Start at the nearest preceding sentence or a complete word. Never
    // move past the option that selected the excerpt.
    let prefix = &body[offset..location];
    if let Some((_, rest)) = prefix.rsplit_once(". ") {
        offset = location - rest.len();
    } else if !body[..offset].ends_with(char::is_whitespace)
        && let Some(space) = prefix.find(char::is_whitespace)
    {
        offset += space;
    }
    offset = location - body[offset..location].trim_start().len();
    let short = crate::window::clip(&body[offset..], max.saturating_sub(4));
    format!("… {short}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn live_state_requests_are_distinct_from_learning_a_method() {
        for q in [
            "what is the status of the server?",
            "what is my running kernel?",
            "what information is available on my system?",
            "how is my memory usage?",
            "what are the current memory readings?",
            "what is in this log?",
            "how do i read it and run the fix?",
        ] {
            assert!(!instructional(q), "{q}");
        }
        for q in [
            "what is a daemon?",
            "what information does the local pacman database store?",
            "what data does the local pacman database contain?",
            "how are a service and a process different?",
            "how can i list installed units?",
            "what is the difference between two mount types?",
            "please teach me about storage.",
        ] {
            assert!(instructional(q), "{q}");
        }
    }

    #[test]
    fn prefer_definitions_to_their_cross_references() {
        let synopsis = "tool [--count] [--follow] paths...";
        let body = "Related to --count if supplied. -c, --count Show the number of entries.";
        let (score, pos) = option_position(body, "--count").unwrap();
        assert!(score > 0);
        assert!(body[pos..].starts_with("--count Show"));
        assert_eq!(
            definition(body, "What does --count do?", 100),
            "… -c, --count Show the number of entries."
        );
        assert!(
            definition(
                "Previous option. --format=VALUE Format the selected items.",
                "What does --format do?",
                100
            )
            .starts_with("… --format")
        );
        assert!(option_position("--Count --count-all ---count", "--count").is_none());
        assert!(
            option_score("Options", body, "--count")
                > option_score("Synopsis", synopsis, "--count")
        );
    }

    #[test]
    fn tutorial_excerpts_prefer_the_actual_option_to_longer_boilerplate() {
        let body = format!(
            "The archive package list is for review. --listeners {} -l, --list Display archive members.",
            "常用 ".repeat(65)
        );
        let short = excerpt(&body, &terms("How do I list archive members?"), 100);
        assert!(short.contains("-l, --list Display archive members."));
        assert!(!short.contains("listeners") && short.len() <= 100);
        assert_eq!(term_match("search", "arch"), None);
        assert_eq!(term_match("--listeners", "--list"), None);
    }
}
