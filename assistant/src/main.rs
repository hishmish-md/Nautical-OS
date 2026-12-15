mod actions;
mod cli;
mod collect;
mod config;
mod docs;
mod engine;
mod evidence;
mod guide;
mod history;
mod host;
mod model;
mod permissions;
mod project;
mod protocol;
mod readings;
mod relevance;
mod reports;
mod store;
mod unit_report;
mod window;

use crate::{
    cli::{Cli, Cmd, Docs},
    config::{Paths, Policy, Prefs, plain},
    engine::{Message, Question, Reply},
    host::Linux,
    model::LocalModel,
    permissions::Guard,
    store::Store,
};
use anyhow::{Result, ensure};
use clap::{CommandFactory, Parser};
use serde_json::{Value, json};
use std::{
    io::{self, IsTerminal, Write},
    process::ExitCode,
};

fn chat(guard: &Guard<'_>, instructions: &str, mut shared: Option<&history::Shared>) -> Result<()> {
    ensure!(
        io::stdin().is_terminal(),
        "Interactive chat requires a terminal. Use ask --stdin for a single question"
    );
    let model = LocalModel::new(guard.prefs)?;
    if let Some(s) = shared {
        s.context()?;
        println!(
            "Sharing this project's opted-in desktop history. /clear stops sharing for this session."
        );
    }
    let mut question = Question {
        query: String::new(),
        history: Vec::new(),
    };
    println!(
        "Nautical · {} · /clear resets this session · /exit closes it",
        guard.project
    );
    loop {
        print!("\nYou › ");
        io::stdout().flush()?;
        question.query.clear();
        if io::stdin().read_line(&mut question.query)? == 0 {
            break;
        }
        match question.query.trim() {
            "/exit" | "/quit" => break,
            "/clear" => {
                question.history.clear();
                shared = None;
                continue;
            }
            "" => continue,
            _ => {}
        }
        if let Some(s) = shared {
            question.history = s.context()?;
        }
        match guard.ask(&model, instructions, &question) {
            Ok((text, data)) => {
                println!("\n{}", plain(&text));
                if let Some(s) = shared {
                    if s.append(&question.query, &text, &data).is_err() {
                        eprintln!("Could not save this exchange to desktop history.");
                    }
                } else if history::retainable(&text, &data) {
                    question.history.push(Message {
                        role: "user".into(),
                        content: config::limit(&config::model_safe(&question.query), 512),
                    });
                    question.history.push(Message {
                        role: "assistant".into(),
                        content: config::limit(&config::model_safe(&text), 512),
                    });
                    if question.history.len() > 8 {
                        question.history.drain(..2);
                    }
                }
            }
            Err(e) => eprintln!("{}", plain(&e.to_string())),
        }
    }
    Ok(())
}

fn run(cli: Cli) -> Result<Reply> {
    let host = Linux;
    let command = match cli.command {
        Cmd::Guide { id } => return guide::browse(id.as_deref()),
        Cmd::Completions { shell } => {
            ensure!(!cli.json, "Completions require plain output");
            let mut output = Vec::new();
            clap_complete::generate(shell, &mut Cli::command(), "nautical", &mut output);
            return Ok((String::from_utf8(output)?, Value::Null));
        }
        Cmd::Docs {
            action: Docs::Validate { sha256, path },
        } => {
            let data = docs::validate(&path, sha256.as_deref())?;
            return Ok((
                format!(
                    "Valid source · {} sections · SHA256 {}{}",
                    data["sections"],
                    data["sha256"].as_str().unwrap_or_default(),
                    if data["sensitive_lines_detected"] == true {
                        "\nSensitive text detected. Review before indexing."
                    } else {
                        ""
                    }
                ),
                data,
            ));
        }
        command => command,
    };
    let paths = Paths::detect()?;
    if let Cmd::History { project, action } = command {
        return history::Shared::new(&paths, &project.project)?.action(action);
    }
    if let Cmd::Memory(cmd) = &command
        && cmd.action == cli::Choice::Scan
    {
        return project::scan(cmd, &paths);
    }
    let policy = Policy::load()?;
    if let Cmd::Docs {
        action: Docs::Discover(opts),
    } = command
    {
        return actions::discover(opts, &paths, &policy);
    }
    // These fixed checks use only policy-controlled collectors. Skip assistant
    // preferences and model configuration when inspecting their metadata.
    let prefs = match &command {
        Cmd::Diagnose(opts) if !opts.explain && (opts.mode() == "security" || opts.last) => {
            Prefs::default()
        }
        _ => Prefs::load(&paths)?,
    };
    let command = match command {
        Cmd::Status => {
            let model = LocalModel::new(&prefs)?;
            let status = model.ready();
            let ready = matches!(status, Ok(true));
            let state = match status {
                Ok(true) => "available".into(),
                Ok(false) => "not loaded".into(),
                Err(e) => e.to_string(),
            };
            let data = json!({"ready":ready,"endpoint":prefs.endpoint,"model":prefs.model,"personality":prefs.personality,
                "memory":prefs.memory,"retrieval":prefs.retrieval,"chat_only":prefs.chat_only,
                "context_length":prefs.context_length,"max_tokens":window::Window(prefs.context_length).output(),"runtime_hint":prefs.runtime,
                "version":env!("CARGO_PKG_VERSION"),"state":state});
            return Ok((
                format!(
                    "Local model {} · {state}\nEndpoint {}\nContext {} tokens · response up to {} tokens\nOffline commands include diagnose, docs and memory.",
                    prefs.model,
                    prefs.endpoint,
                    prefs.context_length,
                    window::Window(prefs.context_length).output()
                ),
                data,
            ));
        }
        Cmd::Diagnose(opts) => return actions::diagnose(opts, &paths, &host, &prefs, &policy),
        Cmd::Prompt { action } => return actions::prompt(action, &paths, &prefs),
        Cmd::Operations => {
            let rows=protocol::REGISTRY.iter().map(|spec|json!({
                "operation":spec.name,"signature":spec.signature(),"permission":spec.scope,"decisions":spec.decisions,
                "enabled":spec.enabled(&prefs,&policy),"model_callable":spec.enabled(&prefs,&policy)&&!prefs.chat_only
            })).collect::<Vec<_>>();
            let text = rows
                .iter()
                .map(|r| {
                    format!(
                        "{} · {}",
                        if r["enabled"] == true {
                            "enabled"
                        } else {
                            "disabled"
                        },
                        r["signature"].as_str().unwrap_or_default()
                    )
                })
                .collect::<Vec<_>>()
                .join("\n");
            return Ok((text, json!({"operations":rows})));
        }
        other => other,
    };
    let store = Store::open(&paths.data)?;
    let project = match &command {
        Cmd::Ask(ask) => &ask.project.project,
        Cmd::Chat { project: p, .. }
        | Cmd::Audit(p)
        | Cmd::Inspect { project: p, .. }
        | Cmd::Plan { project: p, .. }
        | Cmd::Approve { project: p, .. }
        | Cmd::Cancel { project: p, .. } => &p.project,
        _ => "default",
    };
    let guard = Guard {
        host: &host,
        store: &store,
        prefs: &prefs,
        policy: &policy,
        project,
    };
    match command {
        Cmd::Ask(ref ask) => {
            let mut question = ask.question()?;
            let shared = ask
                .shared_history
                .then(|| history::Shared::new(&paths, guard.project))
                .transpose()?;
            if let Some(s) = &shared {
                question.history = s.context()?;
            }
            let (text, mut data) = guard.ask(
                &LocalModel::new(&prefs)?,
                &paths.instructions(&prefs)?,
                &question,
            )?;
            if let Some(s) = shared {
                match s.append(&question.query, &text, &data) {
                    Ok(saved) => data["history_saved"] = json!(saved),
                    Err(_) => {
                        data["history_saved"] = json!(false);
                        data["history_error"] =
                            json!("Could not save this exchange to desktop history");
                        if !cli.json {
                            eprintln!("Could not save this exchange to desktop history.")
                        }
                    }
                }
            }
            Ok((text, data))
        }
        Cmd::Chat { shared_history, .. } => {
            ensure!(!cli.json, "Use ask --request-stdin for a JSON conversation");
            let shared = shared_history
                .then(|| history::Shared::new(&paths, guard.project))
                .transpose()?;
            chat(&guard, &paths.instructions(&prefs)?, shared.as_ref())?;
            Ok((String::new(), Value::Null))
        }
        Cmd::Memory(cmd) => actions::memory(cmd, &store, &prefs, &host, &policy),
        Cmd::Docs { action } => actions::document(action, &host, &store, &policy),
        Cmd::Inspect {
            ref operation,
            ref arguments,
            ..
        } => {
            ensure!(arguments.len() <= 16384, "Argument object exceeds 16 KiB");
            let spec = protocol::find(operation)?;
            let args = serde_json::from_str(arguments)?;
            let data = guard.read(spec.op, &args)?;
            Ok((serde_json::to_string_pretty(&data)?, data))
        }
        Cmd::Plan {
            ref action,
            ref target,
            ..
        } => {
            ensure!(
                (action == "update") == target.is_none(),
                "Supply a target for install, remove or restart. Update takes no target"
            );
            let p = guard.plan(action, target.as_deref().unwrap_or("pacman"))?;
            Ok((p.display(), json!({"preview":p})))
        }
        Cmd::Approve {
            ref id, confirm, ..
        } => {
            let data = guard.approve(id, confirm, !cli.json)?;
            let summary = if data["verified"] == true {
                "Requested outcome verified."
            } else {
                "Verification inconclusive. Check the current state before retrying."
            };
            Ok((
                format!("{summary}\n{}", serde_json::to_string_pretty(&data)?),
                data,
            ))
        }
        Cmd::Cancel { ref id, .. } => {
            guard.cancel(id)?;
            Ok(("Proposal cancelled.".into(), json!({"cancelled":true})))
        }
        Cmd::Audit(_) => {
            let events = store.audit_log(guard.project)?;
            Ok((
                serde_json::to_string_pretty(&events)?,
                json!({"events":events}),
            ))
        }
        _ => unreachable!("Early-return commands handled before opening private data"),
    }
}

fn print_json(ok: bool, message: &str, data: Value) {
    let _ = writeln!(
        io::stdout().lock(),
        "{}",
        json!({"ok":ok,"message":plain(message),"data":data})
    );
}
fn main() -> ExitCode {
    let cli = match Cli::try_parse() {
        Ok(cli) => cli,
        Err(error) => {
            if error.use_stderr() {
                let args: Vec<_> = std::env::args_os()
                    .skip(1)
                    .take_while(|arg| arg != "--")
                    .collect();
                let json = args.iter().any(|arg| arg == "--json");
                // Clap diagnostics may echo malformed paths or unexpected arguments.
                if args
                    .iter()
                    .find(|a| *a != "--json")
                    .is_some_and(|a| a == "memory")
                    && args.iter().any(|a| {
                        a == "scan"
                            || a == "--path"
                            || a == "--path-stdin"
                            || a.as_encoded_bytes().starts_with(b"--path=")
                    })
                {
                    let usage = "Invalid project scan arguments. Use memory scan --project NAME with --path DIRECTORY or --path-stdin. See memory --help";
                    if json {
                        print_json(false, usage, Value::Null);
                    } else {
                        eprintln!("nautical: {usage}");
                    }
                    return ExitCode::from(2);
                }
                if json {
                    print_json(false, &error.to_string(), Value::Null);
                    return ExitCode::from(2);
                }
            }
            let _ = error.print();
            return ExitCode::from(error.exit_code() as u8);
        }
    };
    let as_json = cli.json;
    match run(cli) {
        Ok((message, data)) => {
            if as_json {
                print_json(true, &message, data)
            } else if !message.is_empty() {
                let _ = writeln!(io::stdout().lock(), "{}", plain(&message));
            }
            ExitCode::SUCCESS
        }
        Err(error) => {
            let message = plain(&format!("{error:#}"));
            if as_json {
                print_json(false, &message, Value::Null)
            } else {
                eprintln!("nautical: {message}")
            }
            ExitCode::FAILURE
        }
    }
}
