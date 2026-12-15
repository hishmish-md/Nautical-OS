//! Manual ingestion never invokes the indexed program. Network access is an explicit
//! CLI command, not part of the model's operation vocabulary.
pub mod discover;

use crate::{
    config::{Policy, digest, limit, read_limited, sanitize},
    host::Host,
    protocol, relevance,
    store::{Doc, Source, Store},
};
use anyhow::{Context, Result, bail, ensure};
use flate2::read::GzDecoder;
use regex::Regex;
use serde_json::{Value, json};
use std::{
    fs,
    io::Read,
    path::{Path, PathBuf},
    sync::LazyLock,
};
use url::Url;

const LIMIT: usize = 2 * 1024 * 1024;
const ORIGINS: &[&str] = &[
    "man.archlinux.org",
    "wiki.archlinux.org",
    "archlinux.org",
    "docs.docker.com",
    "www.freedesktop.org",
    "www.kernel.org",
    "docs.kernel.org",
    "wiki.hypr.land",
    "doc.rust-lang.org",
    "docs.python.org",
    "docs.vllm.ai",
    "docs.nvidia.com",
    "git-scm.com",
];
static TAG: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?s)<[^>]*>").unwrap());
static BREAK: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)</?(?:br|div|p|pre|li|h[1-6]|section|tr|table)\b[^>]*>").unwrap()
});
static SCRIPT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?is)<(?:head|script|style|nav|svg)\b[^>]*>.*?</(?:head|script|style|nav|svg)>")
        .unwrap()
});
static FONT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\\(?:[fF](?:\[[^\]]+\]|\([A-Za-z0-9]{2}|[A-Za-z0-9])|X'tty: link[^'\n]*')")
        .unwrap()
});

fn html(s: &str) -> String {
    let a = SCRIPT.replace_all(s, " ");
    let b = BREAK.replace_all(&a, "\n");
    TAG.replace_all(&b, " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&nbsp;", " ")
        .replace("&#39;", "'")
        .replace("&quot;", "\"")
}
fn man(s: &str) -> String {
    let mut result = String::new();
    for line in s.lines() {
        let mut line = line.trim();
        if line.starts_with(".\\\"") || line.starts_with("'\\\"") {
            continue;
        }
        if let Some((tag, tail)) = line.split_once(' ')
            && tag.starts_with('.')
        {
            if matches!(tag, ".SH" | ".SS" | ".Sh" | ".Ss") {
                result.push_str("\n## ")
            }
            if matches!(
                tag,
                ".TH"
                    | ".Dt"
                    | ".if"
                    | ".ie"
                    | ".de"
                    | ".so"
                    | ".nr"
                    | ".ds"
                    | ".tr"
                    | ".el"
                    | ".RS"
                    | ".RE"
                    | ".sp"
                    | ".ne"
                    | ".TP"
                    | ".PD"
                    | ".in"
            ) {
                continue;
            }
            line = tail.trim().trim_matches('"');
        } else if line.starts_with('.') && line.len() < 6 {
            continue;
        }
        let cleaned = FONT
            .replace_all(line, "")
            .replace("\\-", "-")
            .replace("\\&", "")
            .replace("\\~", " ")
            .replace("\\(aq", "'")
            .replace("\\(cq", "’")
            .replace("\\(lq", "“")
            .replace("\\(rq", "”")
            .replace("\\(en", "–")
            .replace("\\(em", "—");
        result.push_str(&cleaned);
        result.push('\n')
    }
    result
}
fn sections(input: &str, tool: &str) -> Vec<(String, String)> {
    let mut heading = tool.to_owned();
    let mut part = String::new();
    let mut out = vec![];
    for line in sanitize(input).lines() {
        let t = line.trim();
        if t.is_empty() {
            continue;
        }
        if t.starts_with('#') && t.trim_start_matches('#').starts_with(' ') {
            if !part.is_empty() {
                out.push((heading.clone(), std::mem::take(&mut part)))
            }
            heading = limit(t.trim_start_matches('#').trim(), 140);
            continue;
        }
        for token in t.split_whitespace() {
            if part.len() + token.len() > 1100 && !part.is_empty() {
                out.push((heading.clone(), std::mem::take(&mut part)));
            }
            if token.len() > 1024 {
                continue;
            }
            if !part.is_empty() {
                part.push(' ')
            }
            part.push_str(token);
        }
        if out.len() > 5000 {
            break;
        }
    }
    if !part.is_empty() {
        out.push((heading, part))
    }
    out
}

fn load_file(file: &Path) -> Result<String> {
    let metadata = fs::metadata(file)?;
    ensure!(
        metadata.is_file() && metadata.len() <= LIMIT as u64,
        "Choose a regular document up to 2 MiB"
    );
    if file.extension().is_some_and(|s| s == "gz") {
        let mut doc = String::new();
        GzDecoder::new(fs::File::open(file)?)
            .take(LIMIT as u64 + 1)
            .read_to_string(&mut doc)?;
        ensure!(doc.len() <= LIMIT, "Expanded document exceeds 2 MiB");
        return Ok(doc);
    }
    read_limited(file, LIMIT)
}
fn parse_text(tool: &str, text: &str, manual: bool) -> Vec<(String, String)> {
    let plain = if manual
        || text
            .lines()
            .any(|l| l.starts_with(".TH ") || l.starts_with(".Dt "))
    {
        man(text)
    } else if text.to_ascii_lowercase().contains("<html") || text.contains("<body") {
        html(text)
    } else {
        text.to_owned()
    };
    sections(&plain, tool)
}
/// Parse without opening or modifying the user's data store. The checksum is
/// of the expanded UTF-8 source, matching the one recorded at ingestion.
pub fn validate(path: &Path, expected: Option<&str>) -> Result<Value> {
    let text = load_file(path)?;
    ensure!(!text.contains('\0'), "Binary documents are not supported");
    let sha = digest(text.as_bytes());
    if let Some(expected) = expected {
        ensure!(
            sha.eq_ignore_ascii_case(expected.trim()),
            "Source digest mismatch"
        );
    }
    let entries = parse_text("manual", &text, false);
    ensure!(!entries.is_empty(), "No readable document sections found");
    Ok(
        json!({"sha256":sha,"bytes":text.len(),"sections":entries.len(),"pinned":expected.is_some(),
        "sensitive_lines_detected":crate::config::has_secret(&text),"indexed":false}),
    )
}
fn save(store: &Store, meta: Source<'_>, text: &str, manual: bool) -> Result<Value> {
    ensure!(
        protocol::tool_name(meta.tool) && protocol::version(meta.version),
        "Invalid documentation tool or version"
    );
    ensure!(
        meta.license.len() <= 120 && !meta.license.chars().any(char::is_control),
        "Invalid license label"
    );
    ensure!(!text.contains('\0'), "Binary documents are not supported");
    let entries = parse_text(meta.tool, text, manual);
    let count = store.index(&meta, &entries)?;
    Ok(
        json!({"tool":meta.tool,"version":meta.version,"source":meta.origin,"sections":count,"sha256":meta.sha,"license":meta.license}),
    )
}

pub fn import(
    store: &Store,
    path: &Path,
    tool: Option<&str>,
    version: &str,
    license: &str,
) -> Result<Value> {
    let text = load_file(path)?;
    let file = path
        .file_name()
        .context("Missing filename")?
        .to_string_lossy();
    let stem = path
        .file_stem()
        .context("Missing document name")?
        .to_string_lossy()
        .to_ascii_lowercase()
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || "._-".contains(c) {
                c
            } else {
                '_'
            }
        })
        .take(64)
        .collect::<String>();
    let origin = format!("local/{}", sanitize(&file));
    save(
        store,
        Source {
            tool: tool.unwrap_or(&stem),
            version,
            origin: &origin,
            license,
            sha: &digest(text.as_bytes()),
            automatic: false,
        },
        &text,
        false,
    )
}

fn official(link: &str) -> Result<Url> {
    let mut url = Url::parse(link).context("Expected an absolute HTTPS documentation URL")?;
    ensure!(
        url.scheme() == "https"
            && url.host_str().is_some_and(|h| ORIGINS.contains(&h))
            && url.port_or_known_default() == Some(443)
            && url.password().is_none()
            && url.username().is_empty()
            && url.query().is_none(),
        "Use a public HTTPS manual page on an approved documentation host, without credentials or query parameters"
    );
    url.set_fragment(None);
    Ok(url)
}
pub fn fetch(
    host: &dyn Host,
    store: &Store,
    policy: &Policy,
    link: &str,
    tool: &str,
    version: &str,
    license: &str,
) -> Result<Value> {
    ensure!(
        policy.allow_online_manuals.unwrap_or(true),
        "Online documentation is disabled by policy"
    );
    ensure!(
        protocol::tool_name(tool) && protocol::version(version),
        "Invalid tool or version"
    );
    let url = official(link)?;
    let out = host
        .run(
            "curl",
            &[
                "--disable",
                "--silent",
                "--show-error",
                "--fail",
                "--proto",
                "=https",
                "--noproxy",
                "*",
                "--max-time",
                "15",
                "--max-filesize",
                "2097152",
                "--globoff",
                "--write-out",
                "\n%{response_code}",
                "--",
                url.as_str(),
            ],
            18,
            LIMIT + 8,
        )?
        .success()?;
    let (data, code) = out.rsplit_once('\n').context("Missing HTTP status")?;
    ensure!(
        code == "200",
        "Documentation request returned {code}. Use the final canonical URL"
    );
    save(
        store,
        Source {
            tool,
            version,
            origin: url.as_str(),
            license,
            sha: &digest(data.as_bytes()),
            automatic: false,
        },
        data,
        false,
    )
}

fn local_manual_path(tool: &str) -> Option<PathBuf> {
    if !protocol::tool_name(tool) {
        return None;
    }
    for sec in ["1", "8", "5", "7", "3", "2", "4", "6", "9"] {
        for suffix in [".gz", ""] {
            let p = PathBuf::from(format!("/usr/share/man/man{sec}/{tool}.{sec}{suffix}"));
            if let Ok(canonical) = p.canonicalize()
                && canonical.starts_with("/usr/share/man")
                && canonical.is_file()
            {
                return Some(canonical);
            }
        }
    }
    for file in ["README.md", "README", "usage.md", "USAGE", "README.txt"] {
        let p = PathBuf::from(format!("/usr/share/doc/{tool}/{file}"));
        if let Ok(p) = p.canonicalize()
            && p.starts_with("/usr/share/doc")
            && p.is_file()
        {
            return Some(p);
        }
    }
    None
}
fn installed_version(host: &dyn Host, path: &str) -> Result<String> {
    let owner = host.get("pacman", &["-Qoq", "--", path])?;
    ensure!(protocol::pkg_name(&owner), "No unambiguous package owner");
    package_version(host, &owner)
}
fn package_version(host: &dyn Host, package: &str) -> Result<String> {
    ensure!(protocol::pkg_name(package), "Invalid package name");
    let line = host.get("pacman", &["-Q", "--", package])?;
    let mut words = line.split_whitespace();
    ensure!(
        words.next() == Some(package),
        "Unexpected package in installed metadata"
    );
    let version = words.next().context("No package version found")?;
    ensure!(words.next().is_none(), "Ambiguous package version");
    ensure!(protocol::version(version), "Invalid package version");
    Ok(version.into())
}
fn upstream(version: &str) -> Option<&str> {
    version
        .rsplit_once('-')
        .filter(|(_, release)| {
            !release.is_empty() && release.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        })
        .map(|(base, _)| base)
}
fn version_matches(manual: &str, installed: &str) -> bool {
    installed == manual || upstream(installed) == Some(manual)
}
fn can_resolve(policy: &Policy) -> bool {
    policy.permits("packages.query") && policy.permits("packages.ownership")
}
fn live_version(host: &dyn Host, store: &Store, policy: &Policy, tool: &str) -> Option<String> {
    if !can_resolve(policy) {
        return None;
    }
    match refresh(host, store, tool) {
        Ok(Some(ver)) if ver != "unversioned" => Some(ver),
        Ok(None) => package_version(host, tool).ok(),
        _ => None,
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Lookup {
    Context,
    Operator,
}

fn named_tool(
    store: &Store,
    query: &str,
    terms: &[String],
    lookup: Lookup,
) -> Result<Option<String>> {
    select_tool(store, query, terms, lookup, |tool| {
        local_manual_path(tool).is_some()
    })
}

// These common words double as commands or section names. A page with this
// name is weak evidence of intent, even when a previous turn indexed it.
fn ambiguous_name(word: &str) -> bool {
    [
        "access", "board", "control", "date", "file", "find", "free", "groups", "head", "host",
        "install", "link", "list", "log", "make", "mount", "name", "open", "process", "read",
        "screen", "service", "sort", "symlink", "system", "tail", "terminal", "test", "time",
        "type", "version", "watch", "write",
    ]
    .contains(&word)
}

// Require command syntax or a nearby usage cue for ambiguous names.
// Match the whole spelling so "using file" cannot be inferred from "using files".
fn command_hint(lower: &str, word: &str) -> bool {
    let name_part = |c: char| c.is_alphanumeric() || matches!(c, '.' | '-' | '_' | '+');
    lower.match_indices(word).any(|(i, _)| {
        let before = &lower[..i];
        let after = &lower[i + word.len()..];
        if before.ends_with(name_part)
            || after
                .trim_end_matches(['.', '?', '!'])
                .starts_with(name_part)
        {
            return false;
        }
        let prev = before.split_whitespace().next_back().unwrap_or("");
        let next = after
            .split_whitespace()
            .next()
            .unwrap_or("")
            .trim_end_matches(['.', ',', '?', '!']);
        before.ends_with("/usr/bin/")
            || before.ends_with('\x60')
            || matches!(
                prev,
                "man" | "docs" | "help" | "command" | "tool" | "use" | "using" | "run"
            )
            || matches!(
                next,
                "command" | "tool" | "utility" | "manual" | "options" | "flags" | "usage" | "help"
            )
            || (prev == "does" && matches!(next, "do" | "work"))
            || next.starts_with('-')
            || (after.starts_with('(')
                && matches!(after.as_bytes().get(1), Some(b'1'..=b'9'))
                && after.as_bytes().get(2) == Some(&b')'))
            || (matches!(prev, "in" | "with" | "for" | "of")
                && (lower.contains(" -") || lower.starts_with('-')))
    })
}

/// Many command families ship one man page per subcommand. Only combine
/// consecutive words, never options, punctuation or quoted shell fragments.
/// The caller still requires a real local page or an indexed source.
fn subcommand_pages<'q>(query: &'q str, tool: &str) -> Vec<(String, &'q str)> {
    let mut pages = Vec::new();
    let mut words = query.split_ascii_whitespace();
    while let Some(first) = words.next() {
        let first = first.trim_start_matches(['\'', '"', '\x60', '(']);
        if first.strip_prefix("/usr/bin/").unwrap_or(first) != tool {
            continue;
        }
        let mut name = tool.to_owned();
        for part in words.by_ref().take(3) {
            let piece = part.trim_end_matches(['\'', '"', '\x60', ')', '.', ',', '?', '!']);
            if piece.is_empty()
                || piece.starts_with('-')
                || !piece
                    .bytes()
                    .all(|c| c.is_ascii_lowercase() || c == b'-' || c.is_ascii_digit())
            {
                break;
            }
            name.push('-');
            name.push_str(piece);
            if !protocol::tool_name(&name) {
                break;
            }
            pages.push((name.clone(), piece));
            if piece != part {
                break;
            }
        }
        break;
    }
    pages.reverse();
    pages
}

fn select_tool(
    store: &Store,
    query: &str,
    terms: &[String],
    lookup: Lookup,
    has_manual: impl Fn(&str) -> bool,
) -> Result<Option<String>> {
    let lower = query.to_ascii_lowercase();
    let teaching = relevance::instructional(&lower);
    let asks_about_usage = teaching
        || [
            "how ",
            "manual",
            "man ",
            "syntax",
            "options",
            "--",
            "flag",
            "document",
            "docs ",
            "usage",
            "example",
            "tool ",
            "command ",
            "reference",
            "what does",
            "explain",
            "help ",
        ]
        .iter()
        .any(|s| lower.contains(s));
    let mut candidates = Vec::new();
    for word in terms.iter().filter(|t| protocol::tool_name(t)) {
        let direct = lookup == Lookup::Context && command_hint(&lower, word);
        let bare = lower.trim().trim_end_matches('?') == word;
        if lookup == Lookup::Context && ambiguous_name(word) && !(direct || bare) {
            continue;
        }
        let indexed = store.indexed_tool(word)?;
        let explicit = [
            "using ",
            "with ",
            "for ",
            "in ",
            "man ",
            "docs ",
            "about ",
            "\u{60}",
            "/usr/bin/",
        ]
        .iter()
        .any(|prefix| lower.contains(&format!("{prefix}{word}")))
            || lower.contains(&format!("{word} -"));
        let subject = teaching && terms.first() == Some(word);
        let shorthand = lookup == Lookup::Context
            && (bare
                || (lower.starts_with(&format!("{word} "))
                    && !lower.ends_with('.')
                    && lower.split_whitespace().count() <= 4));
        let probe = direct || shorthand || explicit || asks_about_usage;
        if !probe && lookup == Lookup::Context {
            // Caching a manual must not turn an ordinary statement into a request.
            continue;
        }
        if probe {
            for (name, last) in subcommand_pages(&lower, word) {
                let cached = store.indexed_tool(&name)?;
                if cached || has_manual(&name) {
                    // In "git branch --merged" the switch belongs to the
                    // compound page, even if "branch" has a manual of its own.
                    let trailing = lookup == Lookup::Context && command_hint(&lower, last);
                    candidates.push((
                        (
                            direct || trailing,
                            explicit || trailing,
                            true,
                            subject,
                            cached,
                        ),
                        name,
                    ));
                    break;
                }
            }
        }
        if !indexed && (!probe || !has_manual(word)) {
            continue;
        }
        // In a definition the first meaningful word is often the executable.
        // A cached page for an incidental word must not hide a new named tool.
        candidates.push(((direct, explicit, false, subject, indexed), word.to_owned()));
    }
    candidates.sort_by_key(|(key, _)| std::cmp::Reverse(*key));
    Ok(candidates.into_iter().next().map(|(_, word)| word))
}

fn version_search(
    store: &Store,
    tool: &str,
    installed: Option<&str>,
    query: &str,
) -> Result<Vec<Doc>> {
    let mut rows = Vec::new();
    if let Some(current) = installed {
        rows = store.search(query, Some(tool), Some(current))?;
        if rows.is_empty()
            && let Some(base) = upstream(current)
        {
            rows = store.search(query, Some(tool), Some(base))?;
        }
    }
    if rows.is_empty() {
        rows = store.search(query, Some(tool), Some("unversioned"))?
    }
    Ok(rows)
}

fn focus(rows: &mut [Doc], terms: &[String]) {
    let switches: Vec<_> = terms.iter().filter(|s| s.starts_with("--")).collect();
    rows.sort_by_cached_key(|row| {
        let haystack = format!("{} {}", row.title, row.excerpt).to_ascii_lowercase();
        let score: usize = terms
            .iter()
            .filter_map(|t| relevance::term_match(&haystack, t))
            .map(|(score, _)| score)
            .sum();
        let option_score = if let [flag] = switches.as_slice() {
            relevance::option_score(&row.title, &row.excerpt.to_ascii_lowercase(), flag)
        } else {
            0
        };
        std::cmp::Reverse((option_score, score))
    });
    for row in rows {
        row.excerpt = relevance::excerpt(&row.excerpt, terms, 300);
    }
}

// SQLite's OR query deliberately favors recall for operator searches. Before
// adding an unnamed page to model context, demand a local cluster of matching
// words. Every identifier (e.g. a dotted file name) must survive intact.
fn on_topic(row: &Doc, terms: &[String], lower: &str) -> bool {
    if ambiguous_name(&row.tool) && terms.contains(&row.tool) {
        // An implicit name rejected above cannot re-enter as a body match.
        return false;
    }
    if let [term] = terms
        && (term.len() < 5
            || !(command_hint(lower, term) || lower.trim().trim_end_matches('?') == term))
    {
        return false;
    }
    let text = format!("{} {}", row.title, row.excerpt).to_ascii_lowercase();
    let words: Vec<_> = text
        .split(|c: char| !c.is_alphanumeric() && !"_-.+".contains(c))
        .map(|s| s.trim_matches(['.', '+', '_']))
        .filter(|s| !s.is_empty())
        .collect();
    if words.is_empty() {
        return false;
    }
    words.windows(words.len().min(32)).any(|window| {
        let mut misses = 0;
        for term in terms {
            if !window.contains(&term.as_str()) {
                misses += 1;
                if misses > terms.len() / 4 || !term.chars().all(char::is_alphabetic) {
                    return false;
                }
            }
        }
        true
    })
}

/// Implicit retrieval uses the same version gate as explicit model tool calls.
/// Operators may still inspect older releases through the separate docs CLI.
pub fn model_context(
    host: &dyn Host,
    store: &Store,
    policy: &Policy,
    query: &str,
) -> Result<Vec<Doc>> {
    let mut terms = relevance::terms(query);
    if terms.is_empty() {
        return Ok(Vec::new());
    }
    if let Some(tool) = named_tool(store, query, &terms, Lookup::Context)? {
        let installed = live_version(host, store, policy, &tool);
        let direct_page = terms.join("-") == tool;
        terms.retain(|s| s != &tool);
        if terms.is_empty() || direct_page {
            terms = vec![tool.clone()];
        }
        let switches = relevance::long_options(query);
        // A query with several common words can otherwise crowd out a literal
        // option before the FTS result limit. Match its original spelling.
        let needle = if switches.len() == 1 {
            switches[0].to_owned()
        } else {
            terms.join(" ")
        };
        let mut rows = version_search(store, &tool, installed.as_deref(), &needle)?;
        // Introductory sections often use different vocabulary from the
        // question. Never substitute them for an explicitly requested option.
        if rows.is_empty()
            && relevance::instructional(&query.to_ascii_lowercase())
            && !terms.iter().any(|word| word.starts_with('-'))
        {
            rows = version_search(store, &tool, installed.as_deref(), &tool)?;
        }
        if !switches.is_empty() {
            rows.retain(|row| {
                let body = format!("{} {}", row.title, row.excerpt);
                let present = relevance::long_options(&body);
                switches.iter().any(|item| present.contains(item))
            });
        }
        focus(&mut rows, &terms);
        // Querying installed state differs from searching downloadable files.
        // Use the manual's own operation headings to break the ambiguity.
        if tool == "pacman" && query.to_ascii_lowercase().contains("installed") {
            rows.sort_by_key(|doc| !doc.title.to_ascii_lowercase().starts_with("query options"));
        }
        rows.truncate(2);
        return Ok(rows);
    }
    // An option on a different tool can have the opposite effect. When the
    // question names no known tool, never guess the owner from a switch alone.
    if !relevance::long_options(query).is_empty() {
        return Ok(vec![]);
    }
    let mut versions = std::collections::BTreeMap::new();
    let mut selected = Vec::new();
    let lower = query.to_ascii_lowercase();
    for row in store.search(&terms.join(" "), None, None)? {
        if !on_topic(&row, &terms, &lower) {
            continue;
        }
        if row.version != "unversioned" {
            let current = versions
                .entry(row.tool.clone())
                .or_insert_with(|| live_version(host, store, policy, &row.tool));
            if !current
                .as_deref()
                .is_some_and(|v| version_matches(&row.version, v))
            {
                continue;
            }
        }
        if store.doc(&row.doc_id).is_ok() {
            selected.push(row)
        }
    }
    focus(&mut selected, &terms);
    selected.truncate(2);
    Ok(selected)
}
pub fn model_doc(host: &dyn Host, store: &Store, policy: &Policy, id: &str) -> Result<Doc> {
    let d = store.doc(id)?;
    if d.version != "unversioned" {
        let current = live_version(host, store, policy, &d.tool);
        ensure!(
            current
                .as_deref()
                .is_some_and(|v| version_matches(&d.version, v)),
            "Installed metadata has changed or is unavailable. Search for the manual again"
        );
    }
    store.doc(id)
}
/// Never filter retrieval using a version asserted by the model. Refresh the
/// manual by owner first, then fall back to the tool's package name if it has
/// no manual. A stale upstream version cannot redirect the search.
pub fn model_search(
    host: &dyn Host,
    store: &Store,
    policy: &Policy,
    tool: &str,
    query: &str,
    claimed: Option<&str>,
) -> Result<Value> {
    ensure!(protocol::tool_name(tool), "Invalid document tool");
    let installed = live_version(host, store, policy, tool);
    let mut rows = version_search(store, tool, installed.as_deref(), query)?;
    let check = match (claimed, installed.as_deref()) {
        (None, Some(_)) => "observed",
        (Some(v), Some(current)) if version_matches(v, current) => "matched",
        (Some(_), Some(_)) => "mismatch: ignored supplied version, searched installed version",
        _ => "unverified: version-specific results withheld",
    };
    focus(&mut rows, &relevance::terms(query));
    rows.truncate(3);
    Ok(json!({"matches":rows,"installed_version":installed,"version_check":check,"untrusted":true}))
}
pub fn refresh(host: &dyn Host, store: &Store, tool: &str) -> Result<Option<String>> {
    ensure!(protocol::tool_name(tool), "Invalid tool name");
    let Some(file) = local_manual_path(tool) else {
        store.expire_manuals(tool, "")?;
        return Ok(None);
    };
    let name = file.to_str().context("Manual path is not UTF-8")?;
    let version = installed_version(host, name).unwrap_or_else(|_| "unversioned".into());
    store.expire_manuals(tool, &version)?;
    if !store.manual_exists(tool, &version)? || version == "unversioned" {
        let text = load_file(&file)?;
        save(
            store,
            Source {
                tool,
                version: &version,
                origin: name,
                license: "Installed package terms",
                sha: &digest(text.as_bytes()),
                automatic: true,
            },
            &text,
            name.starts_with("/usr/share/man/"),
        )?;
    }
    Ok(Some(version))
}
pub fn search(
    host: &dyn Host,
    store: &Store,
    query: &str,
    tool: Option<&str>,
    ver: Option<&str>,
) -> Result<Vec<Doc>> {
    ensure!(query.len() <= 1024, "Query too long");
    if let Some(tool) = tool {
        ensure!(protocol::tool_name(tool), "Invalid tool name");
        if let Some(ver) = ver {
            ensure!(protocol::version(ver), "Invalid version")
        }
        // Failed auto-indexing must not prevent manually imported documents from being read.
        let _ = refresh(host, store, tool);
    } else if let Some(guess) = named_tool(
        store,
        &format!("docs {query}"),
        &relevance::terms(query),
        Lookup::Operator,
    )? {
        let _ = refresh(host, store, &guess);
    }
    let mut found = store.search(query, tool, ver)?;
    // Package release suffixes are often absent in user-supplied versions.
    if found.is_empty()
        && let (Some(tool), Some(ver)) = (tool, ver)
    {
        found = store
            .search(query, Some(tool), None)?
            .into_iter()
            .filter(|d| {
                d.version.rsplit_once('-').is_some_and(|(v, rel)| {
                    v == ver && rel.chars().all(|c| c.is_ascii_digit() || c == '.')
                })
            })
            .collect();
    }
    Ok(found)
}
pub fn read_doc(host: &dyn Host, store: &Store, id: &str) -> Result<Doc> {
    let doc = store.doc(id)?;
    if doc.source.starts_with("/usr/share/") {
        if refresh(host, store, &doc.tool)?.is_none() {
            bail!("The original manual is no longer installed")
        }
        return store.doc(id);
    }
    Ok(doc)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn online_requires_exact_origin() {
        for bad in [
            "http://man.archlinux.org/",
            "https://docs.docker.com@localhost/",
            "https://docs.docker.com.net/",
            "https://man.archlinux.org/?token=x",
            "https://127.0.0.1/",
        ] {
            assert!(official(bad).is_err());
        }
        assert_eq!(
            official("https://man.archlinux.org/man/pacman.8#query")
                .unwrap()
                .as_str(),
            "https://man.archlinux.org/man/pacman.8"
        );
    }
    #[test]
    fn render_document() {
        let html_text =
            html("<html><script>danger()</script><h1>demo</h1><p>usage --new</p></html>");
        assert!(!html_text.contains("danger") && html_text.contains("--new"));
        assert_eq!(
            sections(&man(".SH OPTIONS\n.B \\-\\-check\n.nf"), "demo")[0].1,
            "--check"
        );
    }
    #[test]
    fn manual_option_text_excludes_groff_device_links() {
        let page = man(
            r"\X'tty: link https://example.invalid/path'\fB\-h, \-\-human\-readable\fP\X'tty: link'",
        );
        assert_eq!(page.trim(), "-h, --human-readable");
    }

    #[test]
    fn command_families_use_the_most_specific_existing_manual() -> Result<()> {
        let db = Store::temp();
        let pages = [
            "git",
            "git-branch",
            "branch",
            "docker",
            "docker-container",
            "docker-container-ls",
            "cargo",
            "cargo-build",
            "ls",
        ];
        for (q, expected) in [
            ("What does --merged mean in git branch?", "git-branch"),
            ("What does git branch --merged mean?", "git-branch"),
            ("Git", "git"),
            ("git(1)", "git"),
            ("git branch", "git-branch"),
            ("man git-branch", "git-branch"),
            ("What is the Git command?", "git"),
            ("git help", "git"),
            (
                "What does the --format flag of docker container ls do?",
                "docker-container-ls",
            ),
            ("How do I use --offline with `cargo build`?", "cargo-build"),
            ("What does --help mean in git?", "git"),
            ("How do I use git --branch?", "git"),
            ("How do I use git, branch names and aliases?", "git"),
            (
                "How do I find a branch in /usr/bin/git branch?",
                "git-branch",
            ),
            ("What is docker container prune?", "docker-container"),
        ] {
            let selected = select_tool(&db, q, &relevance::terms(q), Lookup::Context, |name| {
                pages.contains(&name)
            })?;
            assert_eq!(selected.as_deref(), Some(expected), "{q}");
        }
        assert!(subcommand_pages("git --flag branch", "git").is_empty());
        assert!(subcommand_pages("git; branch", "git").is_empty());
        Ok(())
    }

    #[test]
    fn ambiguous_words_need_command_cues() -> Result<()> {
        let db = Store::temp();
        let pages = [
            "board", "terminal", "file", "link", "ln", "time", "make", "system",
        ];
        let pick = |q: &str| {
            select_tool(&db, q, &relevance::terms(q), Lookup::Context, |name| {
                pages.contains(&name)
            })
        };
        for q in [
            "How is a hard link different from a symbolic link?",
            "What is the purpose of a terminal on a circuit board?",
            "What is a terminal?",
            "What is an operating system?",
            "How do I make a file with a timestamp?",
            "How can I keep time using files in a terminal?",
        ] {
            assert_eq!(pick(q)?, None, "{q}");
        }
        for (q, name) in [
            ("What does link(1) do?", "link"),
            ("How do I use link?", "link"),
            ("What is the link command?", "link"),
            ("What does the --help option do in link?", "link"),
            ("What does -n do in make?", "make"),
            (
                "What is the difference between a hard link and a symbolic link in ln?",
                "ln",
            ),
            ("How does the `file` tool work?", "file"),
            ("What does /usr/bin/time measure?", "time"),
            ("make --version", "make"),
            ("man board", "board"),
            ("help file", "file"),
            ("terminal options", "terminal"),
        ] {
            assert_eq!(pick(q)?.as_deref(), Some(name), "{q}");
        }
        Ok(())
    }

    fn fixture_page(db: &Store, tool: &str, title: &str, body: &str) -> Result<()> {
        db.index(
            &Source {
                tool,
                version: "unversioned",
                origin: "fixture",
                license: "test",
                sha: "fixture",
                automatic: false,
            },
            &[(title.to_owned(), body.to_owned())],
        )?;
        Ok(())
    }

    #[test]
    fn unrelated_cached_pages_do_not_follow_a_topic_change() -> Result<()> {
        use crate::host::fixture::Fake;
        let db = Store::temp();
        fixture_page(
            &db,
            "fixture-init",
            "UNITS",
            "Keep a separate process for each developer. Version control is independent of the unit type. Quayshell can list archive members.",
        )?;
        fixture_page(
            &db,
            "link",
            "NAME",
            "A hard link differs from a symbolic link.",
        )?;
        fixture_page(&db, "terminal", "NAME", "The terminal attaches to a board.")?;
        let host = Fake::default();
        let policy = Policy {
            disabled_operations: vec!["packages.query".into()],
            ..Default::default()
        };
        let docs = |query| model_context(&host, &db, &policy, query);
        assert_eq!(
            docs("What are fixture-init units?")?[0].tool,
            "fixture-init"
        );
        for query in [
            "Why would a developer keep a separate Cargo.lock in version control?",
            "Why keep version control in sample.toml?",
            "Why keep separate archive copies for an offline restore?",
            "What is a hard link and a symbolic link?",
            "What does a terminal on a board do?",
            "What is a developer?",
        ] {
            assert!(docs(query)?.is_empty(), "{query}");
        }
        assert_eq!(docs("What does the link command do?")?[0].tool, "link");
        assert_eq!(docs("quayshell members")?[0].tool, "fixture-init");
        assert_eq!(docs("quayshell options")?[0].tool, "fixture-init");
        assert!(host.calls.borrow().is_empty());
        Ok(())
    }

    #[test]
    fn unnamed_matches_require_intact_identifiers_and_nearby_words() -> Result<()> {
        use crate::host::fixture::Fake;
        let db = Store::temp();
        fixture_page(
            &db,
            "fixture-old",
            "Settings",
            &format!(
                "A sample.toml.example profile selects colors. Quayshell {} snapshot.",
                "filler ".repeat(48)
            ),
        )?;
        fixture_page(
            &db,
            "fixture-new",
            "Recipes",
            "A sample.toml profile selects colors. Quayshell snapshot.",
        )?;
        for q in ["sample.toml profile selects colors", "quayshell snapshot"] {
            let rows = model_context(&Fake::default(), &db, &Policy::default(), q)?;
            assert_eq!(
                rows.iter().map(|d| d.tool.as_str()).collect::<Vec<_>>(),
                ["fixture-new"]
            );
        }
        // Operator searches retain their broader FTS results.
        assert_eq!(db.search("quayshell snapshot", None, None)?.len(), 2);
        Ok(())
    }

    #[test]
    fn first_use_can_select_an_unindexed_manual_over_an_incidental_cached_page() -> Result<()> {
        let db = Store::temp();
        db.index(
            &Source {
                tool: "process",
                version: "unversioned",
                origin: "test",
                license: "fixture",
                sha: "p",
                automatic: false,
            },
            &[("Description".into(), "Process monitor.".into())],
        )?;
        for question in [
            "What is a sciflux process?",
            "How do I list process groups with sciflux?",
            "Which option prints process IDs in sciflux?",
        ] {
            let terms = relevance::terms(question);
            let selected = select_tool(&db, question, &terms, Lookup::Context, |name| {
                name == "sciflux"
            })?;
            assert_eq!(selected.as_deref(), Some("sciflux"), "{question}");
        }
        // An ordinary statement must not cause an automatic filesystem probe.
        let question = "Sciflux crashed.";
        let selected = select_tool(
            &db,
            question,
            &relevance::terms(question),
            Lookup::Context,
            |_| panic!("unexpected probe"),
        )?;
        assert!(selected.is_none());
        Ok(())
    }
    #[test]
    fn model_version_is_only_a_hint() -> Result<()> {
        use crate::host::fixture::Fake;
        let db = Store::temp();
        let policy = Policy::default();
        let tool = "nautical-fixture-abc";
        for version in ["1.0", "4.2", "9.9"] {
            db.index(
                &Source {
                    tool,
                    version,
                    origin: "reference",
                    license: "fixture",
                    sha: version,
                    automatic: false,
                },
                &[(
                    "Flags".to_owned(),
                    format!("extract an object using release {version}"),
                )],
            )?;
        }
        let host = Fake::default().with(
            "pacman -Q -- nautical-fixture-abc",
            "nautical-fixture-abc 4.2-3",
        );
        let result = model_search(&host, &db, &policy, tool, "extract", Some("9.9"))?;
        assert_eq!(result["installed_version"], "4.2-3");
        assert_eq!(result["matches"][0]["version"], "4.2");
        assert_eq!(result["matches"].as_array().unwrap().len(), 1);
        assert!(!result.to_string().contains("9.9"));
        assert!(
            result["version_check"]
                .as_str()
                .unwrap()
                .contains("mismatch")
        );
        let id = result["matches"][0]["doc_id"].as_str().unwrap();
        assert!(model_doc(&host, &db, &policy, id).is_ok());
        let unavailable = Fake::default();
        assert!(model_doc(&unavailable, &db, &policy, id).is_err());
        let result = model_search(&unavailable, &db, &policy, tool, "extract", Some("9.9"))?;
        assert!(result["matches"].as_array().unwrap().is_empty());
        assert!(model_context(&unavailable, &db, &policy, "extract")?.is_empty());
        assert_eq!(model_context(&host, &db, &policy, "extract")?.len(), 1);
        assert_eq!(db.search("extract", Some(tool), Some("9.9"))?.len(), 1);
        let disabled = Policy {
            disabled_operations: vec!["packages.query".into()],
            ..Default::default()
        };
        host.calls.borrow_mut().clear();
        let _ = model_search(&host, &db, &disabled, tool, "extract", Some("4.2"))?;
        assert!(host.calls.borrow().is_empty());
        Ok(())
    }
}
