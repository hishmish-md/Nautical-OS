use crate::{
    cli::{Choice, Diagnose, Docs, Memory, Prompt, input},
    collect,
    config::{GLOBAL, MACHINE, Paths, Policy, Prefs, plain},
    docs,
    engine::{Reply, explain},
    host::Host,
    model::LocalModel,
    reports,
    store::{Store, private_dir},
};
use anyhow::{Context, Result, ensure};
use serde_json::{Value, json};
use std::io::Write;

pub fn diagnose(
    opts: Diagnose,
    paths: &Paths,
    host: &dyn Host,
    prefs: &Prefs,
    policy: &Policy,
) -> Result<Reply> {
    let file = paths.data.join("diagnostics.json");
    ensure!(
        opts.project.is_none() || matches!(opts.mode(), "docker" | "full"),
        "A Compose project requires --docker or --full"
    );
    let (mut message, mut data) = if opts.last {
        let saved = reports::read_saved(&file)?;
        let report = plain(saved["message"].as_str().context("Invalid report")?);
        (
            format!("Previously saved report\n{report}"),
            saved["data"].clone(),
        )
    } else {
        let baseline = opts
            .compare
            .then(|| {
                reports::baseline(
                    &file,
                    opts.mode(),
                    opts.project.as_deref(),
                    opts.service.as_deref(),
                )
            })
            .transpose()?;
        let current = if opts.mode() == "security" {
            collect::security::report(host, paths, prefs, policy)
        } else {
            collect::diagnostic(
                host,
                prefs,
                policy,
                opts.mode(),
                opts.project.as_deref(),
                opts.service.as_deref(),
            )?
        };
        if let Some(saved) = baseline {
            return reports::comparison(&saved, current.1);
        }
        current
    };
    if opts.save {
        if opts.mode() == "security" {
            collect::security::check_destination(&paths.data)?;
        }
        private_dir(&paths.data)?;
        let mut tmp = tempfile::NamedTempFile::new_in(&paths.data)?;
        serde_json::to_writer(tmp.as_file_mut(), &json!({"message":message,"data":data}))?;
        tmp.as_file().sync_all()?;
        tmp.persist(file)?;
    }
    if opts.explain {
        match LocalModel::new(prefs).and_then(|model| explain(&model, prefs.chat_only, &data)) {
            Ok(answer) => {
                message = format!("Local model explanation\n{answer}\n\n{message}");
                data["explanation"] = json!(answer);
            }
            Err(error) => {
                message.push_str(&format!("\n\nLocal explanation unavailable. {error}"));
                data["explanation"] = Value::Null;
                data["explanation_error"] = json!(error.to_string());
            }
        }
    }
    Ok((message, data))
}

pub fn prompt(action: Prompt, paths: &Paths, prefs: &Prefs) -> Result<Reply> {
    let path = paths.config.join("master.md");
    if matches!(action, Prompt::Show) {
        let effective = paths.instructions(prefs)?;
        return Ok((
            effective.clone(),
            json!({"instructions":effective,"path":path}),
        ));
    }
    if matches!(action, Prompt::Init) {
        private_dir(&paths.config)?;
        private_dir(&paths.config.join("personalities"))?;
        for (name, content) in [
            ("master.md", include_str!("../packaging/master.md")),
            (
                "preferences.toml",
                include_str!("../packaging/preferences.toml"),
            ),
            (
                "personalities/professional.md",
                "Use clear, professional English.\n",
            ),
            (
                "personalities/concise.md",
                "Use concise technical language.\n",
            ),
            (
                "personalities/conversational.md",
                "Use a friendly conversational tone.\n",
            ),
            (
                "personalities/educational.md",
                "Explain the evidence step by step.\n",
            ),
            ("personalities/custom.md", "Use my preferred style.\n"),
        ] {
            let f = paths.config.join(name);
            if !f.try_exists()? {
                let mut tmp = tempfile::NamedTempFile::new_in(&paths.config)?;
                write!(tmp, "{content}")?;
                tmp.persist_noclobber(f)?;
            }
        }
    }
    Ok((
        path.display().to_string(),
        json!({"path":path,"config":paths.config}),
    ))
}

pub fn memory(
    cmd: Memory,
    store: &Store,
    prefs: &Prefs,
    host: &dyn Host,
    policy: &Policy,
) -> Result<Reply> {
    use Choice::*;
    ensure!(
        !cmd.save && !cmd.path_stdin && cmd.path.is_none() && cmd.expect.is_none(),
        "Path, save and expected preview options apply only to memory scan"
    );
    let project = cmd.project.as_deref().unwrap_or("default");
    let scope = if cmd.global {
        GLOBAL
    } else if cmd.machine {
        MACHINE
    } else {
        project
    };
    let label = match scope {
        GLOBAL => "global",
        MACHINE => "machine",
        _ => scope,
    };
    let editing = matches!(cmd.action, Add | Edit);
    let kind = crate::store::scope_type(scope);
    ensure!(
        matches!(cmd.action, Edit | Delete) == cmd.id.is_some(),
        "Only edit and delete require --id"
    );
    ensure!(
        editing
            || (cmd.action == Search && cmd.ttl_days.is_none())
            || ((cmd.ttl_days.is_none() || cmd.action == Snapshot)
                && !cmd.stdin
                && cmd.text.is_empty()),
        "Unexpected text or expiry option"
    );
    ensure!(
        (!editing && cmd.action != Snapshot) || prefs.memory,
        "Memory is disabled in preferences. You can still review and remove existing entries"
    );
    match cmd.action {
        Scan => anyhow::bail!("Project preview must be requested directly"),
        Snapshot => {
            ensure!(
                !cmd.global && project == "default",
                "Inventory is shared machine memory. Omit project and global options"
            );
            let days = cmd.ttl_days.unwrap_or(7);
            let text = collect::inventory(host, prefs, policy)?;
            let id = store.snapshot(&text, days)?;
            Ok((
                format!("Saved machine inventory #{id} for {days} days.\n{text}"),
                json!({"id":id,"scope":"machine","scope_type":"machine","text":text,"ttl_days":days}),
            ))
        }
        List | Export | Search => {
            let query = if cmd.action == Search {
                let text = input(&cmd.text, cmd.stdin)?;
                ensure!(
                    !text.trim().is_empty() && text.len() <= 1024,
                    "Enter 1–1024 bytes of search text"
                );
                text
            } else {
                String::new()
            };
            let entries = store.memories(scope, false, query.trim(), -1)?;
            let data = json!({"scope":label,"scope_type":kind,"entries":entries});
            let summary = if cmd.action == Export {
                serde_json::to_string_pretty(&data)?
            } else if entries.is_empty() {
                format!("No saved memories in {label}.")
            } else {
                entries
                    .iter()
                    .map(|m| format!("#{} · {}", m.id, plain(&m.text)))
                    .collect::<Vec<_>>()
                    .join("\n")
            };
            Ok((summary, data))
        }
        Overview => {
            let data = store.overview()?;
            Ok((serde_json::to_string_pretty(&data)?, data))
        }
        Map => {
            ensure!(
                cmd.project.is_none() && !cmd.global && !cmd.machine,
                "Use memory map without a project, global or machine filter"
            );
            ensure!(
                prefs.memory && policy.permits("memory.lookup"),
                "Project comparison requires memory and memory lookup permission"
            );
            crate::project::map::compare(store)
        }
        Add | Edit => {
            let text = input(&cmd.text, cmd.stdin)?;
            let id = if let Some(id) = cmd.id {
                store.edit_memory(scope, id, &text, cmd.ttl_days)?;
                id
            } else {
                store.add_memory(scope, &text, cmd.ttl_days)?
            };
            Ok((
                format!("Saved memory #{id} in {label}."),
                json!({"id":id,"scope":label,"scope_type":kind}),
            ))
        }
        Delete | Clear => {
            let count = store.remove_memory(scope, cmd.id)?;
            Ok((
                format!("Removed {count} entries from {label}."),
                json!({"deleted":count,"scope":label,"scope_type":kind}),
            ))
        }
    }
}

/// Enter before Store::open. Discovery must not create, migrate or prune data.
pub fn discover(opts: crate::cli::Discover, paths: &Paths, policy: &Policy) -> Result<Reply> {
    ensure!(
        policy.permits("documentation.search") && policy.permits("documentation.read"),
        "Local manual discovery requires documentation search and reading"
    );
    let query = if opts.stdin {
        input(&opts.text, true)?
    } else {
        opts.text.join(" ")
    };
    docs::discover::browse(
        &paths.data,
        &query,
        usize::from(opts.offset),
        usize::from(opts.limit),
    )
}

pub fn document(cmd: Docs, host: &dyn Host, store: &Store, policy: &Policy) -> Result<Reply> {
    use Docs::*;
    match cmd {
        Discover(_) => unreachable!("Discovery bypasses the writable data store"),
        Search {
            tool,
            version,
            stdin,
            text,
        } => {
            ensure!(
                policy.permits("documentation.search"),
                "Document search is disabled"
            );
            let q = input(&text, stdin)?;
            let rows = docs::search(host, store, q.trim(), tool.as_deref(), version.as_deref())?;
            let message = if rows.is_empty() {
                "No matching documents. Specify --tool NAME to index an installed manual or import a local file.".into()
            } else {
                rows.iter()
                    .map(|doc| {
                        format!(
                            "{} {} · {} · {}\n{}\n{}",
                            doc.tool, doc.version, doc.title, doc.doc_id, doc.source, doc.excerpt
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n\n")
            };
            Ok((message, json!({"results":rows})))
        }
        Read { id } => {
            ensure!(
                policy.permits("documentation.read"),
                "Document reading is disabled"
            );
            let row = docs::read_doc(host, store, &id)?;
            Ok((
                format!(
                    "{} {} · {}\n{}\n\n{}",
                    row.tool, row.version, row.title, row.source, row.excerpt
                ),
                serde_json::to_value(row)?,
            ))
        }
        Index { tool } => {
            let ver = docs::refresh(host, store, &tool)?
                .context("No installed manual or README found for this tool")?;
            Ok((
                format!("Indexed {tool} {ver}."),
                json!({"tool":tool,"version":ver}),
            ))
        }
        Import {
            tool,
            version,
            license,
            path,
        } => {
            let v = docs::import(store, &path, tool.as_deref(), &version, &license)?;
            Ok((
                format!(
                    "Imported {} sections for {} {version}.",
                    v["sections"],
                    v["tool"].as_str().unwrap_or_default()
                ),
                v,
            ))
        }
        Fetch {
            tool,
            version,
            license,
            url,
        } => {
            let v = docs::fetch(host, store, policy, &url, &tool, &version, &license)?;
            Ok((
                format!("Indexed {} sections for {tool} {version}.", v["sections"]),
                v,
            ))
        }
        Sources => {
            let rows = store.list_sources()?;
            let message = if rows.is_empty() {
                "No indexed sources.".into()
            } else {
                rows.iter()
                    .map(|r| {
                        format!(
                            "{} · {} {} · {}",
                            r["id"].as_str().unwrap_or_default(),
                            r["tool"].as_str().unwrap_or_default(),
                            r["version"].as_str().unwrap_or_default(),
                            r["source"].as_str().unwrap_or_default()
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            };
            Ok((message, json!({"sources":rows})))
        }
        Forget { id } => {
            store.forget_source(&id)?;
            Ok((
                "Removed this source and its sections.".into(),
                json!({"id":id}),
            ))
        }
        Validate { .. } => unreachable!("Document validation is independent of the database"),
    }
}
