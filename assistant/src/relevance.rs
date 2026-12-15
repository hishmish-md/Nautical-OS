//! Local lexical retrieval. Keep tool and option spellings intact; discard
//! conversational scaffolding that would otherwise match nearly every manual.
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

/// Anchor a short excerpt on a matching option or technical term. Long
/// paragraphs often put the requested flag well beyond the initial 250 bytes.
pub fn excerpt(body: &str, terms: &[String], max: usize) -> String {
    if body.len() <= max {
        return body.to_owned();
    }
    let lower = body.to_ascii_lowercase();
    let location = terms
        .iter()
        .filter_map(|s| {
            lower
                .find(s)
                .map(|pos| ((s.starts_with('-'), s.len()), pos))
        })
        .max_by_key(|(score, _)| *score)
        .map(|(_, p)| p)
        .unwrap_or(0);
    let mut offset = location.saturating_sub(max / 4);
    while !body.is_char_boundary(offset) {
        offset -= 1
    }
    if offset == 0 {
        return crate::window::clip(body, max);
    }
    let short = crate::window::clip(&body[offset..], max.saturating_sub(4));
    format!("… {short}")
}
