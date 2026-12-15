use crate::{
    config::slug,
    engine::{Message, Question},
};
use anyhow::{Context, Result, ensure};
use clap::{Args, Parser, Subcommand, ValueEnum};
use std::io::Read;

#[derive(Parser)]
#[command(
    name = "nautical",
    version,
    about = "Nautical local assistant and Linux diagnostics",
    long_about = "Ask the local model, check this computer, and search local manuals. No model is required for diagnostics or the knowledge index. Only an explicit approval command can apply a proposed system change."
)]
pub struct Cli {
    /// Return a single JSON object with ok, message and data.
    #[arg(long, global = true)]
    pub json: bool,
    #[command(subcommand)]
    pub command: Cmd,
}
#[derive(Subcommand)]
pub enum Cmd {
    /// Ask a question using the local model or offline diagnostics.
    Ask(Ask),
    /// Start a session. History stays in memory unless explicitly shared.
    Chat {
        #[command(flatten)]
        project: Project,
        /// Read and append to this project's opted-in desktop conversation.
        #[arg(long)]
        shared_history: bool,
    },
    /// Control desktop history retention or inspect one project's conversation.
    History {
        #[command(flatten)]
        project: Project,
        #[arg(value_enum, default_value = "status")]
        action: HistoryAction,
    },
    /// Check the local model endpoint and effective preferences.
    Status,
    /// Run deterministic checks without inference.
    Diagnose(Diagnose),
    /// Show known operations, arguments and effective permissions.
    Operations,
    /// Run one typed read-only operation with an optional JSON argument object.
    Inspect {
        #[command(flatten)]
        project: Project,
        operation: String,
        #[arg(default_value = "{}")]
        arguments: String,
    },
    /// Review, edit or forget durable notes.
    Memory(Memory),
    /// Browse the built-in offline quick reference, optionally by topic ID.
    Guide {
        /// Topic ID from the reference list.
        id: Option<String>,
    },
    /// Work with manuals and local documentation.
    Docs {
        #[command(subcommand)]
        action: Docs,
    },
    /// View the effective instructions or install starter preferences.
    Prompt {
        #[arg(value_enum, default_value = "show")]
        action: Prompt,
    },
    /// Preview one permitted action. Changes require separate confirmation.
    Plan {
        #[command(flatten)]
        project: Project,
        #[arg(value_parser=["install","remove","restart","update"])]
        action: String,
        /// Exact package or system service. Omit for a full update.
        target: Option<String>,
    },
    /// Apply an unexpired action after reviewing the exact preview.
    Approve {
        #[command(flatten)]
        project: Project,
        /// Indicate you have read the preview and consent to this change.
        #[arg(long)]
        confirm: bool,
        /// One-use confirmation code from the preview.
        id: String,
    },
    /// Discard a pending action, invalidating its confirmation code.
    Cancel {
        #[command(flatten)]
        project: Project,
        id: String,
    },
    /// Show the last 50 maintenance audit events for this project.
    Audit(Project),
    /// Print static shell completions for the requested shell.
    Completions { shell: clap_complete::Shell },
}
#[derive(Args)]
pub struct Project {
    /// Isolate notes, audit and confirmations by project.
    #[arg(long,default_value="default",value_parser=slug)]
    pub project: String,
}

pub fn stdin_text() -> Result<String> {
    let mut text = String::new();
    std::io::stdin()
        .lock()
        .take(65537)
        .read_to_string(&mut text)?;
    ensure!(
        text.len() <= 65536,
        "Standard input exceeds the 64 KiB limit"
    );
    Ok(text)
}
pub fn input(args: &[String], stdin: bool) -> Result<String> {
    if stdin {
        ensure!(
            args.is_empty(),
            "Choose standard input or arguments, not both"
        );
        stdin_text()
    } else {
        ensure!(!args.is_empty(), "Supply text after -- or use --stdin");
        Ok(args.join(" "))
    }
}
#[derive(Args)]
pub struct Ask {
    #[command(flatten)]
    pub project: Project,
    /// Read the current question as plain text from standard input.
    #[arg(long, group = "source")]
    pub stdin: bool,
    /// Read an array of previous user and assistant messages from standard input.
    #[arg(long, group = "source")]
    pub history_stdin: bool,
    /// Read a JSON object with query and optional history from standard input.
    #[arg(long, group = "source")]
    pub request_stdin: bool,
    /// Use this project's desktop history. Requires explicit retention consent.
    #[arg(long,conflicts_with_all=["history_stdin","request_stdin"])]
    pub shared_history: bool,
    /// Text of the current question.
    #[arg(value_name = "TEXT")]
    pub text: Vec<String>,
}
#[derive(Clone, Copy, Debug, ValueEnum, PartialEq, Eq)]
pub enum HistoryAction {
    Status,
    List,
    Clear,
    Enable,
    Disable,
}
impl Ask {
    pub fn question(&self) -> Result<Question> {
        if self.request_stdin {
            ensure!(
                self.text.is_empty(),
                "The JSON request must include the question"
            );
            return serde_json::from_str(&stdin_text()?).context("Invalid JSON request");
        }
        let history: Vec<Message> = if self.history_stdin {
            serde_json::from_str(&stdin_text()?).context("Expected a history array")?
        } else {
            vec![]
        };
        Ok(Question {
            query: input(&self.text, self.stdin)?,
            history,
        })
    }
}

#[derive(Args)]
pub struct Diagnose {
    /// Memory, failed units, root filesystem capacity and inodes (default).
    #[arg(long, group = "mode")]
    quick: bool,
    /// General system checks, selected packages and firewall services.
    #[arg(long, group = "mode")]
    full: bool,
    /// Graphics, driver, video memory and DRM.
    #[arg(long, group = "mode")]
    gpu: bool,
    /// Free space and inode availability.
    #[arg(long, group = "mode")]
    storage: bool,
    /// Local rootless containers.
    #[arg(long, group = "mode")]
    docker: bool,
    /// Restrict --docker or --full to one local Docker Compose project.
    #[arg(long)]
    pub project: Option<String>,
    /// Restrict the Compose project to one service.
    #[arg(long, requires = "project")]
    pub service: Option<String>,
    /// Hyprland, portals and user audio services.
    #[arg(long, group = "mode")]
    desktop: bool,
    /// Firmware mode, boot time and failed services.
    #[arg(long, group = "mode")]
    boot: bool,
    /// Local package integrity, firewall unit state and Nautical privacy metadata.
    #[arg(long, group = "mode", conflicts_with = "project")]
    security: bool,
    /// Save the latest report to private per-user data storage.
    #[arg(long, conflicts_with = "last")]
    pub save: bool,
    /// Compare live checks against the saved report in this mode and scope, without saving.
    #[arg(long,conflicts_with_all=["last","save","explain"])]
    pub compare: bool,
    /// Ask the local model to explain this report without any additional tools.
    #[arg(long)]
    pub explain: bool,
    /// Show the last saved report without running checks.
    #[arg(long, group = "mode")]
    pub last: bool,
}
impl Diagnose {
    pub fn mode(&self) -> &'static str {
        if self.full {
            "full"
        } else if self.gpu {
            "gpu"
        } else if self.storage {
            "storage"
        } else if self.docker {
            "docker"
        } else if self.desktop {
            "desktop"
        } else if self.boot {
            "boot"
        } else if self.security {
            "security"
        } else {
            "quick"
        }
    }
}
#[derive(Clone, Copy, ValueEnum, PartialEq, Eq)]
pub enum Choice {
    List,
    /// Search active notes in the selected scope for the supplied words.
    Search,
    Add,
    Edit,
    Delete,
    Clear,
    Export,
    Overview,
    /// Compare toolchains and deployment markers in saved project inventories.
    Map,
    Snapshot,
    /// Preview project markers in a chosen directory. Add --save to remember them.
    Scan,
}
#[derive(Args)]
pub struct Memory {
    #[arg(value_enum)]
    pub action: Choice,
    /// Project for these notes. Defaults to default, required explicitly for scan.
    #[arg(long,value_parser=slug)]
    pub project: Option<String>,
    /// Use personal notes accessible across projects.
    #[arg(long, conflicts_with = "project")]
    pub global: bool,
    /// Use notes and inventory about this computer, accessible across projects.
    #[arg(long,conflicts_with_all=["global","project"])]
    pub machine: bool,
    /// Existing record number for edit or delete.
    #[arg(long)]
    pub id: Option<i64>,
    /// Expire this record in 1 to 3650 days.
    #[arg(long)]
    pub ttl_days: Option<u32>,
    /// Read new text from standard input.
    #[arg(long)]
    pub stdin: bool,
    /// Chosen project directory for scan. No file contents are read.
    #[arg(long,value_name="DIRECTORY",value_hint=clap::ValueHint::DirPath,conflicts_with="path_stdin")]
    pub path: Option<std::path::PathBuf>,
    /// Read one directory path from standard input for scan.
    #[arg(long, conflicts_with = "stdin")]
    pub path_stdin: bool,
    /// Save a scan to this project's notes. Default expiry is seven days.
    #[arg(long)]
    pub save: bool,
    /// Only save if the directory and marker summary still match this preview.
    #[arg(long, value_name = "SHA256", requires = "save")]
    pub expect: Option<String>,
    #[arg(value_name = "TEXT")]
    pub text: Vec<String>,
}

#[derive(Args)]
pub struct Discover {
    /// Read search terms from standard input. An empty query lists titles.
    #[arg(long, conflicts_with = "text")]
    pub stdin: bool,
    /// Skip this many matching tools (0–12000).
    #[arg(long, default_value_t = 0, value_parser = clap::value_parser!(u16).range(0..=12000))]
    pub offset: u16,
    /// Return up to this many tools (1–30).
    #[arg(long, default_value_t = 12, value_parser = clap::value_parser!(u8).range(1..=30))]
    pub limit: u8,
    /// Match all terms against manual names and short descriptions.
    #[arg(value_name = "SEARCH")]
    pub text: Vec<String>,
}

#[derive(Subcommand)]
pub enum Docs {
    /// Browse installed manuals without indexing them or invoking any tool.
    Discover(Discover),
    /// Search indexed documents, refreshing a matching local manual on demand.
    Search {
        #[arg(long)]
        tool: Option<String>,
        #[arg(long)]
        version: Option<String>,
        #[arg(long)]
        stdin: bool,
        #[arg(value_name = "TEXT")]
        text: Vec<String>,
    },
    /// Read an indexed section by its current document ID.
    Read { id: String },
    /// Parse a UTF-8 manual, Markdown, HTML or plain text file (2 MiB limit).
    Import {
        #[arg(long)]
        tool: Option<String>,
        #[arg(long, default_value = "unversioned")]
        version: String,
        #[arg(long, default_value = "Local reference")]
        license: String,
        path: std::path::PathBuf,
    },
    /// Parse a source and optionally verify its expanded SHA256 without indexing.
    Validate {
        #[arg(long)]
        sha256: Option<String>,
        path: std::path::PathBuf,
    },
    /// Fetch a single HTTPS manual from an approved documentation host.
    Fetch {
        #[arg(long)]
        tool: String,
        #[arg(long, default_value = "unversioned")]
        version: String,
        #[arg(long, default_value = "See original publisher terms")]
        license: String,
        url: String,
    },
    /// Index an installed package's manual without running the program.
    Index { tool: String },
    /// List all indexed sources and versions.
    Sources,
    /// Remove one source and its searchable sections.
    Forget { id: String },
}

#[derive(Clone, Copy, ValueEnum)]
pub enum Prompt {
    Show,
    Init,
    Path,
}

#[cfg(test)]
mod tests {
    use super::*;
    use clap::CommandFactory;
    #[test]
    fn cli_contract() {
        Cli::command().debug_assert();
        for args in [
            "--json ask --project Home -- hello",
            "--json ask --project=-home --request-stdin",
            "ask --history-stdin -- --query",
            "--json memory list --global",
            "memory edit --id 1 --project Work --stdin",
            "memory add --project Work -- text",
            "memory overview",
            "memory list --machine",
            "memory snapshot --ttl-days 7",
            "diagnose --quick --save",
            "diagnose --quick --compare",
            "diagnose --security",
            "diagnose --security --save",
            "diagnose --security --compare",
            "diagnose --security --explain",
            "diagnose --docker --project harbor --service web --compare",
            "diagnose --quick --explain",
            "diagnose --last --explain",
            "docs discover",
            "docs discover --offset 12000 --limit 30 --stdin",
            "--json docs discover --limit 1 -- git branch",
            "docs search --tool docker -- inspect",
            "docs import -- file.md",
            "docs fetch --tool pacman --version 7 -- https://man.archlinux.org/man/pacman.8",
            "approve --project home --confirm -- abc",
            "cancel --project home -- abc",
        ] {
            Cli::try_parse_from(std::iter::once("nautical").chain(args.split_whitespace()))
                .unwrap();
        }
        for args in [
            "diagnose --full --quick",
            "diagnose --security --full",
            "diagnose --security --project test",
            "diagnose --security --last",
            "diagnose --compare --save",
            "diagnose --compare --last",
            "diagnose --compare --explain",
            "docs discover --stdin -- git",
            "docs discover --limit 0",
            "docs discover --limit 31",
            "docs discover --offset 12001",
            "memory clear --global --project work",
            "ask --project .. -- q",
            "ask --stdin --request-stdin",
            "plan execute anything",
        ] {
            assert!(
                Cli::try_parse_from(std::iter::once("nautical").chain(args.split_whitespace()))
                    .is_err()
            );
        }
    }
}
