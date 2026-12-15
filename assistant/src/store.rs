use crate::config::{self, GLOBAL, MACHINE, digest, epoch, has_secret, plain};
use anyhow::{Context, Result, ensure};
use rusqlite::{Connection, OpenFlags, OptionalExtension, params};
use serde::Serialize;
use serde_json::{Value, json};
use std::{fs, path::Path, time::Duration};

pub struct Store {
    pub db: Connection,
}

#[cfg(unix)]
pub fn private_dir(path: &Path) -> Result<()> {
    use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(path)?;
    let md = fs::symlink_metadata(path)?;
    // SAFETY: geteuid is a read-only function with no arguments.
    ensure!(
        md.is_dir() && md.uid() == unsafe { libc::geteuid() },
        "Invalid personal storage owner or type"
    );
    if md.mode() & 0o077 != 0 {
        fs::set_permissions(path, fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}
#[cfg(not(unix))]
pub fn private_dir(path: &Path) -> Result<()> {
    fs::create_dir_all(path)?;
    Ok(())
}

impl Store {
    pub fn open(dir: &Path) -> Result<Self> {
        private_dir(dir)?;
        let p = dir.join("nautical.sqlite3");
        #[cfg(unix)]
        if p.try_exists()? {
            use std::os::unix::fs::MetadataExt;
            let md = fs::symlink_metadata(&p)?;
            // SAFETY: querying the process identity never changes it.
            ensure!(
                md.is_file() && md.nlink() == 1 && md.uid() == unsafe { libc::geteuid() },
                "Invalid personal database type or owner"
            );
        }
        let db = Connection::open_with_flags(
            &p,
            OpenFlags::SQLITE_OPEN_READ_WRITE
                | OpenFlags::SQLITE_OPEN_CREATE
                | OpenFlags::SQLITE_OPEN_NO_MUTEX
                | OpenFlags::SQLITE_OPEN_NOFOLLOW,
        )?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&p, fs::Permissions::from_mode(0o600))?;
        }
        Self::from_connection(db)
    }
    #[cfg(test)]
    pub fn temp() -> Self {
        Self::from_connection(Connection::open_in_memory().unwrap()).unwrap()
    }
    fn from_connection(db: Connection) -> Result<Self> {
        db.busy_timeout(Duration::from_secs(3))?;
        db.execute_batch("PRAGMA foreign_keys=ON;
            PRAGMA secure_delete=ON;
            PRAGMA temp_store=MEMORY;
            PRAGMA trusted_schema=OFF;
            CREATE TABLE IF NOT EXISTS memories(
                id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, text TEXT NOT NULL,
                created_at INTEGER NOT NULL, verified_at INTEGER NOT NULL, expires_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS memories_scope ON memories(scope,verified_at DESC);
            CREATE TABLE IF NOT EXISTS machine_snapshot(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS project_snapshot(
                scope TEXT PRIMARY KEY NOT NULL,
                memory_id INTEGER UNIQUE NOT NULL REFERENCES memories(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS sources(
                id TEXT PRIMARY KEY, tool TEXT NOT NULL, version TEXT NOT NULL, source TEXT NOT NULL,
                license TEXT NOT NULL, digest TEXT NOT NULL, imported_at INTEGER NOT NULL,
                automatic INTEGER NOT NULL, UNIQUE(tool,version,source)
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS documents USING fts5(doc_id UNINDEXED,source_id UNINDEXED,
                heading,body, tokenize='unicode61');
            CREATE TABLE IF NOT EXISTS pending(
                id TEXT PRIMARY KEY, project TEXT NOT NULL, action TEXT NOT NULL,
                target TEXT NOT NULL, fingerprint TEXT NOT NULL, expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audits(
                id INTEGER PRIMARY KEY, at_time INTEGER NOT NULL, project TEXT NOT NULL,
                action TEXT NOT NULL, target TEXT NOT NULL, outcome TEXT NOT NULL
            );")?;
        db.execute(
            "DELETE FROM memories WHERE expires_at IS NOT NULL AND expires_at<=?1",
            [epoch()],
        )?;
        db.execute("DELETE FROM pending WHERE expires_at<=?1", [epoch()])?;
        Ok(Self { db })
    }

    pub fn add_memory(&self, scope: &str, text: &str, days: Option<u32>) -> Result<i64> {
        ensure!(
            !self.contains_pending_code(text)?,
            "Confirmation codes cannot be stored as notes"
        );
        let (text, expiry) = checked(text, days)?;
        self.db.execute(
            "INSERT INTO memories (scope,text,created_at,verified_at,expires_at)
            VALUES (?1,?2,?3,?3,?4)",
            params![scope, text, epoch(), expiry],
        )?;
        Ok(self.db.last_insert_rowid())
    }

    pub fn snapshot(&self, text: &str, days: u32) -> Result<i64> {
        let (text, expiry) = checked(text, Some(days))?;
        let tx = self.db.unchecked_transaction()?;
        tx.execute("DELETE FROM memories WHERE scope=?1 AND id IN (SELECT memory_id FROM machine_snapshot)",[MACHINE])?;
        tx.execute(
            "INSERT INTO memories (scope,text,created_at,verified_at,expires_at)
            VALUES (?1,?2,?3,?3,?4)",
            params![MACHINE, text, epoch(), expiry],
        )?;
        let id = tx.last_insert_rowid();
        tx.execute(
            "INSERT INTO machine_snapshot(singleton,memory_id) VALUES(1,?1)",
            [id],
        )?;
        tx.commit()?;
        Ok(id)
    }
    /// One automatically replaceable inventory per project. Editing the note
    /// removes its link, so a later scan can only replace an untouched scan.
    pub fn project_snapshot(&self, project: &str, text: &str, days: u32) -> Result<(i64, i64)> {
        config::slug(project)?;
        let (text, expiry) = checked(text, Some(days))?;
        let expiry = expiry.context("Project inventories require an expiration date")?;
        let tx = self.db.unchecked_transaction()?;
        tx.execute(
            "DELETE FROM memories WHERE scope=?1
            AND id=(SELECT memory_id FROM project_snapshot WHERE scope=?1)",
            [project],
        )?;
        tx.execute(
            "INSERT INTO memories(scope,text,created_at,verified_at,expires_at)
            VALUES(?1,?2,?3,?3,?4)",
            params![project, text, epoch(), expiry],
        )?;
        let id = tx.last_insert_rowid();
        tx.execute(
            "INSERT INTO project_snapshot(scope,memory_id) VALUES(?1,?2)",
            params![project, id],
        )?;
        tx.commit()?;
        Ok((id, expiry))
    }
    pub fn edit_memory(&self, scope: &str, id: i64, text: &str, days: Option<u32>) -> Result<()> {
        ensure!(
            !self.contains_pending_code(text)?,
            "Confirmation codes cannot be stored as notes"
        );
        let (text, expiry) = checked(text, days)?;
        let tx = self.db.unchecked_transaction()?;
        let n = tx.execute(
            "UPDATE memories SET text=?3, verified_at=?4, expires_at=COALESCE(?5,expires_at)
            WHERE scope=?1 AND id=?2",
            params![scope, id, text, epoch(), expiry],
        )?;
        ensure!(n == 1, "No matching memory in this scope");
        tx.execute("DELETE FROM machine_snapshot WHERE memory_id=?1", [id])?;
        tx.execute("DELETE FROM project_snapshot WHERE memory_id=?1", [id])?;
        tx.commit()?;
        Ok(())
    }

    pub fn remove_memory(&self, scope: &str, id: Option<i64>) -> Result<usize> {
        let n = self.db.execute(
            "DELETE FROM memories WHERE scope=?1 AND (?2 IS NULL OR id=?2)",
            params![scope, id],
        )?;
        ensure!(id.is_none() || n == 1, "No matching memory in this scope");
        Ok(n)
    }
    pub fn overview(&self) -> Result<Value> {
        let mut st = self.db.prepare(
            "SELECT scope, count(*), MAX(verified_at) FROM memories
            WHERE expires_at IS NULL OR expires_at>?1 GROUP BY scope ORDER BY scope",
        )?;
        let entries=st.query_map([epoch()],|r|{
            let s:String=r.get(0)?;
            Ok(json!({"scope":visible_scope(&s),"scope_type":scope_type(&s),"count":r.get::<_,i64>(1)?,"updated_at":r.get::<_,i64>(2)?}))
        })?.collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(json!({"projects":entries}))
    }
    pub fn memories(
        &self,
        scope: &str,
        global_too: bool,
        query: &str,
        count: i64,
    ) -> Result<Vec<Memory>> {
        self.ranked_memories(scope, global_too, query, count, false)
    }

    pub fn ranked_memories(
        &self,
        scope: &str,
        global_too: bool,
        query: &str,
        count: i64,
        include_recent: bool,
    ) -> Result<Vec<Memory>> {
        let terms = crate::relevance::terms(query);
        let mut st = self.db.prepare(
            "SELECT id,scope,text,created_at,verified_at,expires_at,
            CASE WHEN EXISTS(SELECT 1 FROM machine_snapshot WHERE memory_id=memories.id)
                 THEN 'local inventory'
                 WHEN EXISTS(SELECT 1 FROM project_snapshot WHERE memory_id=memories.id AND scope=memories.scope)
                 THEN 'project inventory'
                 ELSE 'user' END,
            100*(instr(lower(text),lower(?4))>0) +
                (SELECT count(*) FROM json_each(?7) WHERE instr(lower(memories.text),value)>0) AS hits
            FROM memories WHERE (scope=?1 OR scope=?2 OR scope=?6)
            AND (expires_at IS NULL OR expires_at>?3) AND (?8 OR hits>0)
            ORDER BY hits DESC,verified_at DESC,id DESC LIMIT ?5",
        )?;
        let records = st
            .query_map(
                params![
                    scope,
                    if global_too { GLOBAL } else { scope },
                    epoch(),
                    query,
                    count,
                    if global_too { MACHINE } else { scope },
                    serde_json::to_string(&terms)?,
                    include_recent
                ],
                |r| {
                    let s: String = r.get(1)?;
                    let source = match r.get::<_, String>(6)?.as_str() {
                        "project inventory" => "project inventory",
                        "local inventory" => "local inventory",
                        _ => "user",
                    };
                    Ok(Memory {
                        id: r.get(0)?,
                        scope: visible_scope(&s).into(),
                        scope_type: scope_type(&s),
                        matched: r.get::<_, i64>(7)? > 0,
                        text: r.get(2)?,
                        created_at: r.get(3)?,
                        verified_at: r.get(4)?,
                        expires_at: r.get(5)?,
                        source,
                        confidence: if source != "user" {
                            "observed"
                        } else {
                            "user-confirmed"
                        },
                    })
                },
            )?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(records)
    }

    pub fn contains_pending_code(&self, text: &str) -> Result<bool> {
        for candidate in text
            .split(|c: char| !c.is_ascii_hexdigit())
            .filter(|word| word.len() == 32)
        {
            let hash = digest(candidate.to_ascii_lowercase().as_bytes());
            if self.db.query_row(
                "SELECT EXISTS(SELECT 1 FROM pending WHERE id=?1)",
                [hash],
                |row| row.get::<_, bool>(0),
            )? {
                return Ok(true);
            }
        }
        Ok(false)
    }

    pub fn audit(&self, project: &str, action: &str, target: &str, outcome: &str) -> Result<()> {
        self.db.execute(
            "INSERT INTO audits(at_time,project,action,target,outcome)
            VALUES(?1,?2,?3,?4,?5)",
            params![epoch(), project, action, target, outcome],
        )?;
        self.db.execute(
            "DELETE FROM audits WHERE id <= (SELECT max(id)-300 FROM audits)",
            [],
        )?;
        Ok(())
    }
    pub fn audit_log(&self, project: &str) -> Result<Vec<Value>> {
        let mut st = self.db.prepare(
            "SELECT at_time,action,target,outcome FROM audits
            WHERE project=?1 ORDER BY id DESC LIMIT 50",
        )?;
        let entries = st
            .query_map([project], |row| {
                Ok(json!({"time":row.get::<_,i64>(0)?,
            "action":row.get::<_,String>(1)?,"target":row.get::<_,String>(2)?,
            "outcome":row.get::<_,String>(3)?}))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(entries)
    }

    pub fn index(&self, source: &Source, sections: &[(String, String)]) -> Result<usize> {
        ensure!(!sections.is_empty(), "No readable sections found");
        let sid = format!(
            "src-{}",
            &digest(format!("{}:{}:{}", source.tool, source.version, source.origin).as_bytes())
                [..24]
        );
        let tx = self.db.unchecked_transaction()?;
        tx.execute("DELETE FROM documents WHERE source_id=?1", [&sid])?;
        tx.execute("INSERT OR REPLACE INTO sources(id,tool,version,source,license,digest,imported_at,automatic)
            VALUES (?1,?2,?3,?4,?5,?6,?7,?8)",params![sid,source.tool,source.version,source.origin,source.license,source.sha,epoch(),source.automatic])?;
        {
            let mut insert = tx.prepare(
                "INSERT INTO documents(doc_id,source_id,heading,body) VALUES(?1,?2,?3,?4)",
            )?;
            for (i, (h, b)) in sections.iter().enumerate() {
                let doc_id = format!(
                    "doc-{}",
                    &digest(format!("{}:{}:{}", sid, source.sha, i).as_bytes())[..24]
                );
                insert.execute(params![doc_id, sid, h, b])?;
            }
        }
        tx.commit()?;
        Ok(sections.len())
    }
    pub fn expire_manuals(&self, tool: &str, version: &str) -> Result<()> {
        let tx = self.db.unchecked_transaction()?;
        tx.execute(
            "DELETE FROM documents WHERE source_id IN (
            SELECT id FROM sources WHERE automatic=1 AND tool=?1 AND version<>?2)",
            [tool, version],
        )?;
        tx.execute(
            "DELETE FROM sources WHERE automatic=1 AND tool=?1 AND version<>?2",
            [tool, version],
        )?;
        tx.commit()?;
        Ok(())
    }
    pub fn manual_exists(&self, tool: &str, version: &str) -> Result<bool> {
        Ok(self.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM sources WHERE automatic=1 AND tool=?1 AND version=?2)",
            [tool, version],
            |row| row.get(0),
        )?)
    }
    pub fn indexed_tool(&self, tool: &str) -> Result<bool> {
        Ok(self.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM sources WHERE tool=?1)",
            [tool],
            |r| r.get(0),
        )?)
    }
    pub fn list_sources(&self) -> Result<Vec<Value>> {
        let mut st = self.db.prepare(
            "SELECT id,tool,version,source,license,digest,imported_at,automatic
            FROM sources ORDER BY tool,version,source",
        )?;
        let rows=st.query_map([],|r|Ok(json!({"id":r.get::<_,String>(0)?,"tool":r.get::<_,String>(1)?,
            "version":r.get::<_,String>(2)?,"source":r.get::<_,String>(3)?,"license":r.get::<_,String>(4)?,
            "sha256":r.get::<_,String>(5)?,"imported_at":r.get::<_,i64>(6)?,"automatic":r.get::<_,bool>(7)?})))?
            .collect::<rusqlite::Result<_>>()?;
        Ok(rows)
    }
    pub fn forget_source(&self, id: &str) -> Result<()> {
        let tx = self.db.unchecked_transaction()?;
        ensure!(
            tx.execute("DELETE FROM sources WHERE id=?1", [id])? == 1,
            "Unknown document source"
        );
        tx.execute("DELETE FROM documents WHERE source_id=?1", [id])?;
        tx.commit()?;
        Ok(())
    }
    pub fn search(
        &self,
        query: &str,
        tool: Option<&str>,
        version: Option<&str>,
    ) -> Result<Vec<Doc>> {
        // A manual need not repeat the executable's name in its body.
        if let Some(tool) = tool
            && query.trim().eq_ignore_ascii_case(tool)
        {
            let mut stmt=self.db.prepare("SELECT d.doc_id,s.tool,s.version,s.source,s.license,d.heading,d.body,s.digest,s.imported_at
                FROM documents d JOIN sources s ON d.source_id=s.id
                WHERE s.tool=?1 AND (?2 IS NULL OR s.version=?2)
                ORDER BY s.imported_at DESC,d.rowid LIMIT 6")?;
            return Ok(stmt
                .query_map(params![tool, version], doc_row)?
                .collect::<rusqlite::Result<_>>()?);
        }
        let fragments = query
            .split(|c: char| !c.is_alphanumeric())
            .filter(|s| !s.is_empty())
            .take(15)
            .map(|s| format!("\"{}\"", config::limit(s, 80)))
            .collect::<Vec<_>>();
        ensure!(!fragments.is_empty(), "Enter some text to look up");
        let expr = fragments.join(" OR ");
        // A literal option in a named manual can have many more than six
        // mentions. Rank bounded candidates before enforcing the display cap.
        let option = tool.is_some() && crate::relevance::long_options(query) == [query];
        let mut stmt=self.db.prepare("SELECT d.doc_id,s.tool,s.version,s.source,s.license,d.heading,d.body,s.digest,s.imported_at
            FROM documents d JOIN sources s ON d.source_id=s.id WHERE documents MATCH ?1
            AND (?2 IS NULL OR s.tool=?2) AND (?3 IS NULL OR s.version=?3)
            ORDER BY instr(lower(d.body),lower(?4))>0 DESC,bm25(documents,0.0,0.0,3.0,1.0),s.imported_at DESC LIMIT ?5")?;
        let mut docs = stmt
            .query_map(
                params![expr, tool, version, query, if option { 48 } else { 6 }],
                doc_row,
            )?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if option {
            docs.retain(|d| {
                crate::relevance::option_position(&d.excerpt, query).is_some()
                    || crate::relevance::option_position(&d.title, query).is_some()
            });
            docs.sort_by_cached_key(|d| {
                std::cmp::Reverse(crate::relevance::option_score(&d.title, &d.excerpt, query))
            });
            docs.truncate(6);
        }
        Ok(docs)
    }
    pub fn doc(&self, id: &str) -> Result<Doc> {
        self.db.query_row("SELECT d.doc_id,s.tool,s.version,s.source,s.license,d.heading,d.body,s.digest,s.imported_at
            FROM documents d JOIN sources s ON d.source_id=s.id WHERE d.doc_id=?1",[id],doc_row)
            .optional()?.context("Unknown or superseded document. Search again")
    }
}
fn checked(text: &str, days: Option<u32>) -> Result<(String, Option<i64>)> {
    let s = plain(text.trim());
    ensure!(
        !s.is_empty() && s.chars().count() <= 1500,
        "A memory must contain 1–1500 characters"
    );
    ensure!(
        !has_secret(&s),
        "Sensitive text detected. Remove secrets and personal addresses before saving"
    );
    ensure!(
        days.is_none_or(|d| (1..=3650).contains(&d)),
        "TTL must be between 1 and 3650 days"
    );
    Ok((s, days.map(|d| epoch() + i64::from(d) * 86400)))
}
fn visible_scope(s: &str) -> &str {
    match s {
        GLOBAL => "global",
        MACHINE => "machine",
        _ => s,
    }
}
pub fn scope_type(s: &str) -> &'static str {
    match s {
        GLOBAL => "global",
        MACHINE => "machine",
        _ => "project",
    }
}

#[derive(Serialize)]
pub struct Memory {
    pub id: i64,
    pub scope: String,
    pub scope_type: &'static str,
    #[serde(skip)]
    pub matched: bool,
    pub text: String,
    pub created_at: i64,
    pub verified_at: i64,
    pub expires_at: Option<i64>,
    pub source: &'static str,
    pub confidence: &'static str,
}
impl Memory {
    pub fn reference(&self) -> Value {
        json!({"id":self.id,"scope":self.scope,"scope_type":self.scope_type,"source":self.source,
            "confidence":self.confidence,"verified_at":self.verified_at,"expires_at":self.expires_at})
    }
}
pub struct Source<'a> {
    pub tool: &'a str,
    pub version: &'a str,
    pub origin: &'a str,
    pub license: &'a str,
    pub sha: &'a str,
    pub automatic: bool,
}
#[derive(Serialize)]
pub struct Doc {
    pub doc_id: String,
    pub tool: String,
    pub version: String,
    pub source: String,
    pub license: String,
    pub title: String,
    pub excerpt: String,
    pub sha256: String,
    pub imported_at: i64,
}
fn doc_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<Doc> {
    Ok(Doc {
        doc_id: r.get(0)?,
        tool: r.get(1)?,
        version: r.get(2)?,
        source: r.get(3)?,
        license: r.get(4)?,
        title: r.get(5)?,
        excerpt: r.get(6)?,
        sha256: r.get(7)?,
        imported_at: r.get(8)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn scope_and_expiry() -> Result<()> {
        let db = Store::temp();
        let id = db.add_memory("alpha", "Prefer Rust", Some(1))?;
        db.add_memory("beta", "Shared project", None)?;
        db.add_memory(GLOBAL, "Use english", None)?;
        assert!(db.add_memory("alpha", "password=secret", None).is_err());
        assert_eq!(db.memories("alpha", true, "", -1)?.len(), 2);
        assert!(db.edit_memory("beta", id, "hijack", None).is_err());
        assert!(db.remove_memory("beta", Some(id)).is_err());
        db.edit_memory("alpha", id, "Prefer Rust 2024", None)?;
        assert_eq!(
            db.memories("alpha", false, "rust", 1)?[0].text,
            "Prefer Rust 2024"
        );
        db.db
            .execute("UPDATE memories SET expires_at=0 WHERE id=?1", [id])?;
        assert!(db.memories("alpha", false, "", -1)?.is_empty());
        Ok(())
    }
    #[test]
    fn versions_and_replacement() -> Result<()> {
        let db = Store::temp();
        for v in ["1", "2"] {
            db.index(
                &Source {
                    tool: "demo",
                    version: v,
                    origin: "demo(1)",
                    sha: v,
                    license: "fixture",
                    automatic: true,
                },
                &[("Syntax".into(), format!("demo --verify test {v}"))],
            )?;
        }
        assert_eq!(db.search("--verify", Some("demo"), None)?.len(), 2);
        let first = db.search("--verify", Some("demo"), Some("1"))?.remove(0);
        assert_eq!(db.doc(&first.doc_id)?.version, "1");
        db.expire_manuals("demo", "2")?;
        assert!(db.doc(&first.doc_id).is_err());
        assert_eq!(db.search("test", Some("demo"), None)?.len(), 1);
        assert!(db.search(" OR *\"NEAR(", None, None)?.is_empty());
        Ok(())
    }
    #[test]
    fn project_inventory_respects_edits_expiry_and_scope() -> Result<()> {
        let db = Store::temp();
        assert!(db.project_snapshot(GLOBAL, "hidden", 7).is_err());
        assert!(db.project_snapshot(MACHINE, "hidden", 7).is_err());
        db.add_memory("alpha", "Assume a local development environment", None)?;
        db.add_memory(GLOBAL, "Use short answers", None)?;
        db.project_snapshot("beta", "A separate workspace", 4)?;
        let (old, _) = db.project_snapshot("alpha", "Cargo", 7)?;
        let (new, expiry) = db.project_snapshot("alpha", "Go modules", 4)?;
        assert_ne!(old, new);
        let notes = db.memories("alpha", true, "", -1)?;
        assert_eq!(notes.len(), 3);
        let observed = notes.iter().find(|m| m.id == new).unwrap();
        assert_eq!(observed.source, "project inventory");
        assert_eq!(observed.confidence, "observed");
        assert_eq!(observed.expires_at, Some(expiry));
        assert!((expiry - observed.created_at - 4 * 86400).abs() <= 1);
        assert!(db.edit_memory("beta", new, "No", None).is_err());
        assert!(db.project_snapshot("alpha", "Bad replacement", 0).is_err());
        assert_eq!(db.memories("alpha", false, "Go modules", 1)?[0].id, new);
        db.edit_memory("alpha", new, "Migrate from Go to Rust", None)?;
        let (recent, _) = db.project_snapshot("alpha", "Rust", 7)?;
        let notes = db.memories("alpha", false, "", -1)?;
        assert_eq!(notes.len(), 3);
        assert_eq!(notes[1].source, "user");
        assert_eq!(notes[1].text, "Migrate from Go to Rust");
        assert_eq!(notes[1].expires_at, Some(expiry));
        db.db
            .execute("UPDATE memories SET expires_at=0 WHERE id=?1", [recent])?;
        assert_eq!(db.memories("alpha", false, "", -1)?.len(), 2);
        let db = Store::from_connection(db.db)?;
        assert_eq!(
            db.db.query_row(
                "SELECT count(*) FROM project_snapshot WHERE scope='alpha'",
                [],
                |r| r.get::<_, i64>(0)
            )?,
            0
        );
        db.project_snapshot("alpha", "Cargo", 7)?;
        db.remove_memory("alpha", None)?;
        assert_eq!(db.memories("beta", false, "", -1)?.len(), 1);
        assert_eq!(db.memories("alpha", true, "", -1)?[0].scope_type, "global");
        Ok(())
    }
    #[test]
    fn inventory_replaces_only_untouched_observations() -> Result<()> {
        let db = Store::temp();
        db.add_memory(MACHINE, "Desktop profile", None)?;
        let old = db.snapshot("Linux A", 7)?;
        let new = db.snapshot("Linux B", 7)?;
        assert_ne!(old, new);
        let notes = db.memories("default", true, "", -1)?;
        assert_eq!(notes.len(), 2);
        assert_eq!(notes[0].source, "local inventory");
        assert!(db.memories("default", false, "", -1)?.is_empty());
        db.edit_memory(MACHINE, new, "Recently ran Linux B", None)?;
        db.snapshot("Linux C", 7)?;
        let notes = db.memories(MACHINE, false, "", -1)?;
        assert_eq!(notes.len(), 3);
        assert_eq!(notes[1].source, "user");
        db.remove_memory(MACHINE, None)?;
        db.snapshot("Linux D", 7)?;
        assert_eq!(db.memories(MACHINE, false, "", -1)?.len(), 1);
        Ok(())
    }
}
