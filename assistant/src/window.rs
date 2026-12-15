//! A conservative bound for local byte-fallback tokenizers. No tokenizer files
//! or external service are needed. Keep each history item and tool pair whole.
//! Reserve templating overhead separately from the response allowance.
use anyhow::{Result, ensure};
use serde_json::Value;

const TEMPLATE: usize = 96;
const ROLE: usize = 48;

pub fn clip(s: &str, budget: usize) -> String {
    const END: &str = " … [truncated]";
    if s.len() <= budget {
        return s.to_owned();
    }
    if budget < END.len() {
        return String::new();
    }
    let mut end = budget - END.len();
    while !s.is_char_boundary(end) {
        end -= 1
    }
    format!("{}{END}", &s[..end])
}

#[derive(Clone, Copy)]
pub struct Window(pub usize);
impl Window {
    pub fn output(self) -> usize {
        (self.0 / 5).clamp(96, 640)
    }
    pub fn input(self, roles: usize) -> usize {
        self.0
            .saturating_sub(self.output() + TEMPLATE + ROLE * roles)
    }
    pub fn check(self, messages: &[Value]) -> Result<()> {
        let bytes: usize = messages
            .iter()
            .filter_map(|m| m["content"].as_str())
            .map(str::len)
            .sum();
        ensure!(
            bytes <= self.input(messages.len()),
            "Request exceeds the selected model's context. Shorten the question or increase context length"
        );
        Ok(())
    }
    pub fn tool_space(self, system: &str, query: &str, assistant: &str) -> usize {
        self.input(4)
            .saturating_sub(system.len() + query.len() + assistant.len())
    }
}

// Optional material is pre-ranked; add complete entries and remember only the
// references that actually fit. Current request and recent tool evidence win.
#[derive(Default)]
pub struct Context {
    entries: Vec<(String, Option<String>, Option<Value>)>,
}
impl Context {
    pub fn push(&mut self, entry: String, doc: Option<String>, memory: Option<Value>) {
        self.entries.push((entry, doc, memory));
    }
    pub fn fit(&self, query: &str, budget: usize) -> (String, Vec<String>, Vec<Value>) {
        const CURRENT: &str = "\nCurrent request:\n";
        let extra = budget.saturating_sub(query.len() + CURRENT.len());
        let mut content = String::new();
        let mut docs = vec![];
        let mut notes = vec![];
        for (line, doc, note) in &self.entries {
            if content.len() + line.len() + 1 > extra {
                continue;
            }
            content.push_str(line);
            content.push('\n');
            if let Some(id) = doc {
                docs.push(id.clone())
            }
            if let Some(id) = note {
                notes.push(id.clone())
            }
        }
        if !content.is_empty() {
            content.push_str(CURRENT);
        }
        content.push_str(query);
        (content, docs, notes)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn budgets_cover_unicode_and_the_chat_template() {
        for size in 0..100 {
            let clipped = clip(&"🛟水⚓".repeat(10), size);
            assert!(clipped.len() <= size);
        }
        for size in [256, 512, 1024, 2048, 4096, 8192, 131072] {
            let win = Window(size);
            assert!(win.input(4) <= win.input(2));
            assert!(win.output() <= 640);
            let msg = json!({"content":"k".repeat(win.input(1)+1)});
            assert!(win.check(&[msg]).is_err());
        }
    }
    #[test]
    fn clipping_skips_whole_records_and_their_references() {
        let mut ctx = Context::default();
        ctx.push("long".repeat(200), Some("unseen".into()), None);
        ctx.push("shorter".into(), Some("included".into()), None);
        let (prompt, docs, _) = ctx.fit("Current", 80);
        assert!(prompt.ends_with("\nCurrent"));
        assert_eq!(docs, ["included"]);
        assert!(!prompt.contains("long"));
    }
}
