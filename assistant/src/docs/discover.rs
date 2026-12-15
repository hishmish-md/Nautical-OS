//! Local manual discovery is separate from import. Only a short prefix of a
//! regular page is parsed. No formatter, .so directive or program is invoked.
use super::{GzDecoder, Store, Url, man, protocol, sanitize};
use crate::{config::has_secret, engine::Reply, window::clip};
use anyhow::{Result, ensure};
use rusqlite::{Connection, OpenFlags};
use serde::Serialize;
use serde_json::json;
use std::{
    fs::{self, File, OpenOptions},
    io::{self, BufRead, BufReader, Read},
    path::{Path, PathBuf},
};

const SECTIONS: [&str; 4] = ["1", "8", "5", "7"];
const MAX_ENTRIES: usize = 24_000;
const MAX_PAGES: usize = 12_000;
const PACKED: u64 = 16 * 1024;
const EXPANDED: u64 = 8 * 1024;
const SUMMARY: usize = 220;

#[derive(Serialize)]
struct Entry {
    tool: String,
    section: &'static str,
    summary: String,
    indexed: bool,
}

struct Candidate {
    tool: String,
    priority: usize,
    compressed: bool,
    path: PathBuf,
}

fn candidates(root: &Path, truncated: &mut bool) -> Vec<Candidate> {
    let mut pages = Vec::new();
    let mut visited = 0;
    'sections: for (priority, section) in SECTIONS.iter().enumerate() {
        let dir = root.join(format!("man{section}"));
        match fs::symlink_metadata(&dir) {
            Ok(m) if m.is_dir() => {}
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            _ => {
                *truncated = true;
                continue;
            }
        }
        let Ok(items) = fs::read_dir(dir) else {
            *truncated = true;
            continue;
        };
        let suffix = format!(".{section}");
        for item in items {
            if visited == MAX_ENTRIES {
                *truncated = true;
                break 'sections;
            }
            visited += 1;
            let Ok(item) = item else {
                *truncated = true;
                continue;
            };
            let filename = item.file_name();
            let Some(name) = filename.to_str() else {
                continue;
            };
            let plain = name.strip_suffix(".gz").unwrap_or(name);
            let Some(tool) = plain
                .strip_suffix(&suffix)
                .filter(|v| protocol::tool_name(v))
            else {
                continue;
            };
            pages.push(Candidate {
                tool: tool.into(),
                priority,
                compressed: plain != name,
                path: item.path(),
            });
        }
    }
    // Resolve duplicate names exactly as the separate docs index command
    // would: prefer 1, 8, 5, 7 in that order and gzip before plain text.
    pages.sort_unstable_by(|a, b| {
        (&a.tool, a.priority, !a.compressed).cmp(&(&b.tool, b.priority, !b.compressed))
    });
    pages
}

/// Follow aliases only to direct pages in the four allowed section directories.
/// Inspect the target before opening and reject a replaced final component.
fn open_page(root: &Path, candidate: &Candidate) -> io::Result<Option<(File, bool)>> {
    let mut info = fs::symlink_metadata(&candidate.path)?;
    let canonical;
    let (path, gzip) = if info.is_symlink() {
        canonical = fs::canonicalize(&candidate.path)?;
        let Some(dir) = canonical.parent() else {
            return Ok(None);
        };
        let Some(name) = canonical.file_name().and_then(|s| s.to_str()) else {
            return Ok(None);
        };
        let plain = name.strip_suffix(".gz").unwrap_or(name);
        if dir.parent() != Some(root)
            || !SECTIONS
                .iter()
                .any(|s| dir.ends_with(format!("man{s}")) && plain.ends_with(&format!(".{s}")))
        {
            return Ok(None);
        }
        info = fs::symlink_metadata(&canonical)?;
        (&canonical, name != plain)
    } else {
        (&candidate.path, candidate.compressed)
    };
    if !info.is_file() {
        return Ok(None);
    }
    let mut opts = OpenOptions::new();
    opts.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_NOCTTY);
    }
    let file = opts.open(path)?;
    let opened = file.metadata()?;
    if !opened.is_file() {
        return Ok(None);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if (opened.dev(), opened.ino()) != (info.dev(), info.ino()) {
            return Ok(None);
        }
    }
    Ok(Some((file, gzip)))
}

// Keep only NAME, including BSD .Nm / .Nd and GNU quoted .SH headings.
// Invalid text or a missing description still leaves a discoverable name.
fn purpose(input: impl Read) -> String {
    let mut reader = BufReader::with_capacity(2048, input.take(EXPANDED));
    let mut line = Vec::new();
    let mut body = String::new();
    let (mut in_name, mut pending, mut bsd) = (false, false, false);
    for _ in 0..320 {
        line.clear();
        if reader.read_until(b'\n', &mut line).unwrap_or(0) == 0 {
            break;
        }
        let Ok(s) = std::str::from_utf8(&line) else {
            continue;
        };
        let s = s.trim();
        if s.starts_with(".\\\"") || s.starts_with("'\\\"") {
            continue;
        }
        if s.is_empty() {
            if in_name && !body.is_empty() {
                break;
            }
            continue;
        }
        let (tag, tail) = s.split_once(char::is_whitespace).unwrap_or((s, ""));
        let heading = matches!(tag, ".SH" | ".Sh" | ".SS" | ".Ss");
        if in_name && (heading || matches!(s, "SYNOPSIS" | "DESCRIPTION")) {
            break;
        }
        if !in_name {
            if pending || heading || s.eq_ignore_ascii_case("NAME") {
                let title = if heading { tail.trim() } else { s };
                pending = title.is_empty();
                in_name = title.trim_matches('"').eq_ignore_ascii_case("NAME");
            }
            continue;
        }
        let part = match tag {
            ".Nm" => continue,
            ".Nd" => {
                bsd = true;
                body.clear();
                tail
            }
            ".so" | ".mso" | ".sy" | ".pso" | ".de" => break,
            _ => s,
        };
        body.push_str(part);
        body.push('\n');
        if body.len() >= 1024 {
            break;
        }
    }
    let flat = man(&body)
        .replace("\\ ", " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let text = if bsd {
        flat.as_str()
    } else {
        [" - ", " – ", " — ", " − "]
            .into_iter()
            .filter_map(|sep| flat.split_once(sep))
            .min_by_key(|(name, _)| name.len())
            .map_or("", |(_, purpose)| purpose)
    };
    if has_secret(text) {
        return String::new();
    }
    clip(sanitize(text).trim(), SUMMARY)
}

// Status is a tool-level hint, just like Store::indexed_tool. Never enter the
// writable Store constructor. An absent or inaccessible index gives no badges.
fn index(data: &Path) -> Option<Store> {
    let file = data.join("nautical.sqlite3");
    if !file.is_absolute() || data.ancestors().any(Path::is_symlink) {
        return None;
    }
    let md = fs::symlink_metadata(&file).ok()?;
    if !md.is_file() || md.len() == 0 {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if md.uid() != crate::host::euid() || md.nlink() != 1 || md.mode() & 0o022 != 0 {
            return None;
        }
    }
    // Immutable read-only mode also prevents creation of SQLite journal or
    // shared-memory files. No page contents or FTS tables are queried.
    let mut url = Url::from_file_path(&file).ok()?;
    url.set_query(Some("mode=ro&immutable=1"));
    let db = Connection::open_with_flags(
        url.as_str(),
        OpenFlags::SQLITE_OPEN_READ_ONLY
            | OpenFlags::SQLITE_OPEN_URI
            | OpenFlags::SQLITE_OPEN_NOFOLLOW
            | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )
    .ok()?;
    db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA query_only=ON; PRAGMA temp_store=MEMORY;")
        .ok()?;
    Some(Store { db })
}

fn rank(tool: &str, summary: &str, terms: &[&str], joined: &str) -> Option<u8> {
    if terms.is_empty() || tool == joined {
        return Some(0);
    }
    if tool.starts_with(joined) {
        return Some(1);
    }
    if terms.iter().all(|word| tool.contains(word)) {
        return Some(2);
    }
    let lower = summary.to_lowercase();
    terms
        .iter()
        .all(|word| tool.contains(word) || lower.contains(word))
        .then_some(3)
}

pub fn browse(data: &Path, query: &str, offset: usize, limit: usize) -> Result<Reply> {
    scan(
        Path::new("/usr/share/man"),
        data,
        query,
        offset,
        limit,
        MAX_PAGES,
    )
}

fn scan(
    root: &Path,
    data: &Path,
    query: &str,
    offset: usize,
    limit: usize,
    cap: usize,
) -> Result<Reply> {
    ensure!(
        offset <= MAX_PAGES && (1..=30).contains(&limit),
        "Invalid manual discovery page"
    );
    ensure!(
        query.len() <= 256 && !query.chars().any(|c| c.is_control() && !c.is_whitespace()),
        "Use up to 256 bytes of search text"
    );
    let query = query.to_lowercase();
    let terms = query.split_whitespace().collect::<Vec<_>>();
    ensure!(terms.len() <= 16, "Use at most 16 search terms");
    let joined = terms.join("-");
    let mut matches = Vec::new();
    let mut truncated = false;
    let mut inspected = 0;
    let mut last = String::new();
    if fs::symlink_metadata(root).is_ok_and(|m| m.is_dir())
        && let Ok(root) = root.canonicalize()
    {
        for page in candidates(&root, &mut truncated) {
            if page.tool == last {
                continue;
            }
            if inspected == cap {
                truncated = true;
                break;
            }
            let (file, gzip) = match open_page(&root, &page) {
                Ok(Some(open)) => open,
                Ok(None) => continue,
                Err(_) => {
                    truncated = true;
                    continue;
                }
            };
            inspected += 1;
            last.clone_from(&page.tool);
            let summary = if terms.is_empty() && !(offset..offset + limit).contains(&matches.len())
            {
                // Name-only browsing is already alphabetized. Inflate only
                // the requested page, even on a system with many manuals.
                String::new()
            } else if gzip {
                purpose(GzDecoder::new(file.take(PACKED)))
            } else {
                purpose(file)
            };
            if let Some(priority) = rank(&page.tool, &summary, &terms, &joined) {
                matches.push((
                    priority,
                    Entry {
                        tool: page.tool,
                        section: SECTIONS[page.priority],
                        summary,
                        indexed: false,
                    },
                ));
            }
        }
    } else {
        truncated = true;
    }
    matches.sort_unstable_by(|a, b| (a.0, &a.1.tool).cmp(&(b.0, &b.1.tool)));
    let total = matches.len();
    let mut entries = matches
        .into_iter()
        .skip(offset)
        .take(limit)
        .map(|(_, entry)| entry)
        .collect::<Vec<_>>();
    if !entries.is_empty()
        && let Some(store) = index(data)
    {
        for row in &mut entries {
            row.indexed = store.indexed_tool(&row.tool).unwrap_or(false);
        }
    }
    let mut message = if entries.is_empty() {
        format!("Installed manuals · {total} matches · no entries at offset {offset}")
    } else {
        format!(
            "Installed manuals · {}–{} of {total} matches",
            offset + 1,
            offset + entries.len()
        )
    };
    if truncated {
        message.push_str("\nScan incomplete. Some installed manuals may be missing.");
    }
    for entry in &entries {
        message.push_str(&format!("\n\n{}({})", entry.tool, entry.section));
        if entry.indexed {
            message.push_str(" · indexed");
        }
        if !entry.summary.is_empty() {
            message.push('\n');
            message.push_str(&entry.summary);
        }
    }
    if !entries.is_empty() {
        message.push_str("\n\nTo index a manual separately, run nautical docs index TOOL.");
    }
    Ok((
        message,
        json!({"schema":1,"total":total,"offset":offset,"limit":limit,
        "truncated":truncated,"entries":entries}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use flate2::{Compression, write::GzEncoder};
    use std::io::Write;

    fn root(tmp: &Path) -> io::Result<PathBuf> {
        let path = tmp.join("manuals");
        for dir in ["man1", "man8", "man5", "man7", "man3", "fr/man1"] {
            fs::create_dir_all(path.join(dir))?;
        }
        Ok(path)
    }

    #[test]
    fn purpose_is_short_plain_name_text_only() {
        for (page, expected) in [
            (
                ".TH DEMO 1\n.SH \"NAME\"\n\\fBdemo\\fR \\- show a\n  chart\n.SH SYNOPSIS\nunrelated",
                "show a chart",
            ),
            (
                ".Sh NAME\n.Nm demo\n.Nd print a map\n.Sh DESCRIPTION\nignored",
                "print a map",
            ),
            (
                "NAME\nharbor — show chart titles\n\nanother paragraph",
                "show chart titles",
            ),
            (
                ".SH\nNAME\ndemo - display \\fIunits\\fP\n.so ignore",
                "display units",
            ),
            (".SH NAME\ndemo - password=fixture-placeholder", ""),
            (".so ../other.1", ""),
            (".SH DESCRIPTION\ndemo - unrelated", ""),
        ] {
            assert_eq!(purpose(page.as_bytes()), expected);
        }
        let page = format!(".SH NAME\ndemo - {}", "測".repeat(150));
        let text = purpose(page.as_bytes());
        assert!(
            text.starts_with('測') && text.len() <= SUMMARY && !text.contains(char::is_control)
        );
        let late = format!(
            "{}\n.SH NAME\ndemo - outside prefix",
            "x".repeat(EXPANDED as usize)
        );
        assert!(purpose(late.as_bytes()).is_empty());
    }

    #[test]
    fn all_terms_ranking_compression_and_stable_pages() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let root = root(tmp.path())?;
        let data = tmp.path().join("absent");
        for (path, body) in [
            ("man1/git-branch.1", "plain fallback"),
            ("man8/git-branch.8", "lower priority"),
            ("man1/git-branches.1", "prefix"),
            ("man5/app-git-branch.5", "name hit"),
            ("man8/harbor.8", "view git branch information"),
            ("man7/atlas.7", "Git branch diagrams"),
            ("man1/unrelated.1", "only git"),
            ("man1/UPPER.1", "git branch"),
            ("man1/other.8", "git branch"),
            ("man3/hidden.3", "git branch"),
            ("fr/man1/hidden.1", "git branch"),
        ] {
            fs::write(root.join(path), format!(".SH NAME\nname \\- {body}\n"))?;
        }
        let mut gz = GzEncoder::new(
            File::create(root.join("man1/git-branch.1.gz"))?,
            Compression::fast(),
        );
        gz.write_all(b".Sh NAME\n.Nm git-branch\n.Nd show references\n")?;
        gz.finish()?;
        let (_, result) = scan(&root, &data, "GIT  branch", 0, 12, MAX_PAGES)?;
        let entries = result["entries"].as_array().unwrap();
        assert_eq!(
            entries
                .iter()
                .map(|e| e["tool"].as_str().unwrap())
                .collect::<Vec<_>>(),
            [
                "git-branch",
                "git-branches",
                "app-git-branch",
                "atlas",
                "harbor"
            ]
        );
        assert_eq!(
            entries[0],
            json!({"tool":"git-branch","section":"1","summary":"show references","indexed":false})
        );
        let (_, page) = scan(&root, &data, "git branch", 1, 2, MAX_PAGES)?;
        assert_eq!(
            page,
            json!({"schema":1,"total":5,"offset":1,"limit":2,"truncated":false,"entries":&entries[1..3]})
        );
        let (_, all) = scan(&root, &data, "", 1, 1, MAX_PAGES)?;
        assert_eq!(all["total"], 6);
        assert_eq!(all["entries"][0]["summary"], "Git branch diagrams");
        let (_, beyond) = scan(&root, &data, " ", 12000, 1, MAX_PAGES)?;
        assert_eq!(beyond["entries"], json!([]));
        assert_eq!(beyond["truncated"], false);
        let (_, partial) = scan(&root, &data, "", 0, 12, 2)?;
        assert_eq!(partial["truncated"], true);
        assert_eq!(partial["total"], 2);
        assert!(!data.exists());
        Ok(())
    }

    #[test]
    fn only_index_badges_are_read_without_schema_creation_or_updates() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let root = root(tmp.path())?;
        fs::write(root.join("man1/reef.1.gz"), b"malformed gzip")?;
        let data = tmp.path().join("index #1");
        fs::create_dir(&data)?;
        let path = data.join("nautical.sqlite3");
        Connection::open(&path)?.execute_batch(
            "CREATE TABLE sources(tool TEXT); INSERT INTO sources VALUES('reef');",
        )?;
        let before = fs::read(&path)?;
        let (_, result) = scan(&root, &data, "reef", 0, 5, MAX_PAGES)?;
        assert_eq!(result["entries"][0]["indexed"], true);
        assert_eq!(result["entries"][0]["summary"], "");
        assert_eq!(fs::read(&path)?, before);
        assert_eq!(fs::read_dir(&data)?.count(), 1);
        #[cfg(unix)]
        {
            let linked = tmp.path().join("linked");
            std::os::unix::fs::symlink(&data, &linked)?;
            assert!(index(&linked).is_none());
        }
        Ok(())
    }

    #[cfg(unix)]
    #[test]
    fn aliases_must_resolve_inside_an_allowed_section() -> Result<()> {
        use std::os::unix::fs::symlink;
        let tmp = tempfile::tempdir()?;
        let root = root(tmp.path())?;
        fs::write(root.join("man8/chart.8"), ".SH NAME\nchart - draw maps")?;
        fs::write(root.join("man3/hidden.3"), ".SH NAME\nhidden - excluded")?;
        fs::write(
            tmp.path().join("external.1"),
            ".SH NAME\nexternal - excluded",
        )?;
        symlink("../man8/chart.8", root.join("man1/alias.1"))?;
        symlink("../man3/hidden.3", root.join("man1/hidden.1"))?;
        symlink("../../external.1", root.join("man1/external.1"))?;
        fs::create_dir(root.join("man1/directory.1"))?;
        let (text, result) = scan(&root, tmp.path(), "", 0, 30, MAX_PAGES)?;
        assert_eq!(result["total"], 2);
        assert_eq!(result["entries"][0]["tool"], "alias");
        assert_eq!(result["entries"][0]["summary"], "draw maps");
        assert!(!text.contains("excluded"));
        Ok(())
    }

    #[test]
    fn invalid_inputs_and_disabled_policies_do_not_open_personal_data() -> Result<()> {
        use crate::{
            actions,
            cli::Discover,
            config::{Paths, Policy},
        };
        let tmp = tempfile::tempdir()?;
        let missing = tmp.path().join("missing");
        for q in ["x".repeat(257), "one ".repeat(17), "bad\0query".into()] {
            assert!(scan(&missing, &missing, &q, 0, 1, MAX_PAGES).is_err());
        }
        let (_, result) = scan(&missing, &missing, "", 0, 1, MAX_PAGES)?;
        assert_eq!(result["truncated"], true);
        assert_eq!(result["total"], 0);
        let paths = Paths {
            config: missing.clone(),
            data: missing.clone(),
            ui_state: missing.clone(),
        };
        for op in ["documentation.search", "documentation.read"] {
            let policy = Policy {
                disabled_operations: vec![op.into()],
                ..Default::default()
            };
            let cmd = Discover {
                stdin: false,
                text: vec![],
                offset: 0,
                limit: 12,
            };
            assert!(actions::discover(cmd, &paths, &policy).is_err());
        }
        assert!(!missing.exists());
        Ok(())
    }
}
