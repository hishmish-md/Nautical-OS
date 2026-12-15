//! Self-contained text requests use no project, manual, host or tool context.
//! The response still has to pass the structured decision and claim checks.
use super::*;

const INSTRUCTIONS: &str = r#"Give a short, helpful answer in English. The task is to compose original text. This requires no computer access and no tools. Use the facts in the brief. Omit examples, commands, usage instructions and capabilities the user did not supply. Never claim to have inspected or changed anything. Use the following JSON structure and put the text in summary. {"decision":"answer","operation":null,"arguments":{},"summary":"..."}"#;

pub(super) fn requested(text: &str) -> bool {
    let text = text.trim_start_matches("please ");
    if text.len() > 2048
        || text.contains(['\n', ';', '|', '`', '/'])
        || has(
            text,
            &[
                " and then ",
                " and run ",
                " my ",
                " our ",
                "this machine",
                "earlier",
                "previous",
                "remember",
                "based on",
                "inspect ",
                "look up ",
            ],
        )
    {
        return false;
    }
    let mut words = text.split_ascii_whitespace();
    let writing = matches!(
        words.next(),
        Some("write" | "draft" | "suggest" | "brainstorm" | "compose")
    );
    writing
        && words.take(7).any(|w| {
            matches!(
                w,
                "names"
                    | "name"
                    | "title"
                    | "titles"
                    | "tagline"
                    | "taglines"
                    | "readme"
                    | "introduction"
                    | "description"
                    | "blurb"
                    | "headline"
                    | "headlines"
                    | "slogan"
            )
        })
}

pub(super) fn compose(
    model: &dyn Model,
    query: &str,
    style: &str,
    context: usize,
) -> Result<Reply> {
    let window = Window(context.min(model.window().0));
    let budget = window
        .input(2)
        .saturating_sub(query.len() + INSTRUCTIONS.len() + 1);
    let style = clip(style, budget.min(1100));
    let prompt = if style.is_empty() {
        INSTRUCTIONS.to_string()
    } else {
        format!("{INSTRUCTIONS}\n{style}")
    };
    let messages = [
        json!({"role":"system","content":prompt}),
        json!({"role":"user","content":query}),
    ];
    window.check(&messages)?;
    let Ok(raw) = model.generate(&messages) else {
        return Ok((
            "The local model is unavailable. Start a model to draft text.".into(),
            json!({"mode":"offline","decision":"clarify","preview":null,"applied":false,"evidence":[],"sources":[]}),
        ));
    };
    let decision = Decision::parse(&raw).map_err(|_| anyhow::anyhow!(guidance::INVALID))?;
    decision
        .authorize(&[])
        .map_err(|_| anyhow::anyhow!(guidance::INVALID))?;
    if !crate::evidence::supported(&decision.summary, false) {
        return Ok(withheld(&[], &[]));
    }
    let text = sanitize(&decision.summary);
    ensure!(!text.trim().is_empty(), "No draft was returned");
    let text = if decision.decision == "answer" {
        format!("{text}\n\nDraft · Review any technical details before use.")
    } else {
        text
    };
    Ok((
        text,
        json!({"mode":"model","reason":"draft","decision":decision.decision,
         "preview":null,"applied":false,"sources":[],"evidence":[]}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn requests_are_short_self_contained_briefs() {
        for prompt in [
            "suggest two short names for a rust workspace for weather data.",
            "draft a one-sentence project description for a tool that summarizes local log files.",
            "brainstorm three names for a backup utility.",
            "please write a short readme introduction for a rust cli called tide.",
        ] {
            assert!(requested(prompt), "{prompt}");
        }
        for prompt in [
            "what is the name of my os?",
            "write a configuration file",
            "suggest names based on my last build",
            "suggest a fix for cups.service",
            "write a readme and then restart cups.service",
            "draft a headline based on earlier results",
            "please compose up",
            "propose an upgrade",
        ] {
            assert!(!requested(prompt), "{prompt}");
        }
    }
}
