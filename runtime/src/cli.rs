use std::path::PathBuf;

use crate::config::ProviderPreference;
use crate::error::{NauticalError, Result};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StartTarget {
    Light,
    Full,
    Custom(Option<String>),
}

impl StartTarget {
    pub fn label(&self) -> String {
        match self {
            Self::Light => "light".into(),
            Self::Full => "full".into(),
            Self::Custom(Some(name)) => format!("custom:{name}"),
            Self::Custom(None) => "custom".into(),
        }
    }
}

#[derive(Debug, Clone)]
pub struct StartOptions {
    pub target: StartTarget,
    pub cpu_only: bool,
    pub provider: Option<ProviderPreference>,
    pub context_length: Option<u32>,
    pub gpu_memory_utilization: Option<f32>,
    pub cpu_threads: Option<u32>,
    pub no_verify: bool,
    pub dry_run: bool,
}

#[derive(Debug, Clone)]
pub struct ImportOptions {
    pub path: PathBuf,
    pub name: Option<String>,
    pub set_default: bool,
    pub no_checksum: bool,
}

#[derive(Debug, Clone)]
pub enum ConfigAction {
    Show,
    Set { key: String, value: String },
    Reset,
}

#[derive(Debug, Clone)]
pub enum Command {
    List,
    Status,
    Start(StartOptions),
    Stop,
    Import(ImportOptions),
    Forget(String),
    Check { json: bool },
    Config(ConfigAction),
    Serve,
    IdleCheck,
    Help,
    Version,
}

pub fn parse_args<I, S>(iter: I) -> Result<Command>
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    let args: Vec<String> = iter.into_iter().map(|s| s.as_ref().to_string()).collect();
    if args.is_empty() {
        return Ok(Command::Help);
    }

    match args[0].as_str() {
        "-h" | "--help" | "help" => Ok(Command::Help),
        "-V" | "--version" | "version" => Ok(Command::Version),
        "list" => {
            ensure_no_extra_args("list", &args[1..])?;
            Ok(Command::List)
        }
        "status" => {
            ensure_no_extra_args("status", &args[1..])?;
            Ok(Command::Status)
        }
        "stop" => {
            ensure_no_extra_args("stop", &args[1..])?;
            Ok(Command::Stop)
        }
        "serve" => {
            ensure_no_extra_args("serve", &args[1..])?;
            Ok(Command::Serve)
        }
        "idle-check" => {
            ensure_no_extra_args("idle-check", &args[1..])?;
            Ok(Command::IdleCheck)
        }
        "start" => parse_start(&args[1..]),
        "import" => parse_import(&args[1..]),
        "forget" => parse_forget(&args[1..]),
        "check" => parse_check(&args[1..]),
        "config" => parse_config(&args[1..]),
        other => Err(NauticalError::InvalidArgs(format!(
            "unknown command '{other}'; run 'nautical-model --help' for usage"
        ))),
    }
}

fn ensure_no_extra_args(cmd: &str, rest: &[String]) -> Result<()> {
    if rest.is_empty() {
        return Ok(());
    }
    if rest.len() == 1 && matches!(rest[0].as_str(), "-h" | "--help") {
        return Err(NauticalError::InvalidArgs(format!(
            "usage: nautical-model {cmd}"
        )));
    }
    Err(NauticalError::InvalidArgs(format!(
        "unexpected argument '{}' for command '{cmd}'",
        rest[0]
    )))
}

fn parse_start(args: &[String]) -> Result<Command> {
    if args.is_empty() {
        return Err(NauticalError::InvalidArgs(
            "usage: nautical-model start <light|full|custom> [--cpu] [--provider <name>] [--name <custom_name>] [--context <n>] [--gpu-memory <f>] [--threads <n>] [--no-verify] [--dry-run]".into(),
        ));
    }

    let mut target = match args[0].as_str() {
        "light" => StartTarget::Light,
        "full" => StartTarget::Full,
        "custom" => StartTarget::Custom(None),
        other => {
            if let Some(name) = other.strip_prefix("custom:") {
                StartTarget::Custom(Some(name.to_string()))
            } else {
                return Err(NauticalError::InvalidArgs(format!(
                    "invalid start target '{other}'; expected 'light', 'full', or 'custom'"
                )));
            }
        }
    };

    let mut opts = StartOptions {
        target: StartTarget::Light,
        cpu_only: false,
        provider: None,
        context_length: None,
        gpu_memory_utilization: None,
        cpu_threads: None,
        no_verify: false,
        dry_run: false,
    };

    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--cpu" => {
                opts.cpu_only = true;
                i += 1;
            }
            "--no-verify" => {
                opts.no_verify = true;
                i += 1;
            }
            "--dry-run" => {
                opts.dry_run = true;
                i += 1;
            }
            "--name" => {
                let val = next_val(args, &mut i, "--name")?;
                match &mut target {
                    StartTarget::Custom(slot) => *slot = Some(val),
                    _ => {
                        return Err(NauticalError::InvalidArgs(
                            "--name is only valid with 'start custom'".into(),
                        ));
                    }
                }
            }
            "--provider" => {
                let val = next_val(args, &mut i, "--provider")?;
                opts.provider = Some(ProviderPreference::parse(&val)?);
            }
            "--context" => {
                let val = next_val(args, &mut i, "--context")?;
                let parsed = val.parse::<u32>().map_err(|_| {
                    NauticalError::InvalidArgs(format!("invalid --context value '{val}'"))
                })?;
                if !(256..=131_072).contains(&parsed) {
                    return Err(NauticalError::InvalidArgs(
                        "--context must be between 256 and 131072".into(),
                    ));
                }
                opts.context_length = Some(parsed);
            }
            "--gpu-memory" => {
                let val = next_val(args, &mut i, "--gpu-memory")?;
                let parsed = val.parse::<f32>().map_err(|_| {
                    NauticalError::InvalidArgs(format!("invalid --gpu-memory value '{val}'"))
                })?;
                if !(0.10..=0.98).contains(&parsed) || !parsed.is_finite() {
                    return Err(NauticalError::InvalidArgs(
                        "--gpu-memory must be between 0.10 and 0.98".into(),
                    ));
                }
                opts.gpu_memory_utilization = Some(parsed);
            }
            "--threads" => {
                let val = next_val(args, &mut i, "--threads")?;
                let parsed = val.parse::<u32>().map_err(|_| {
                    NauticalError::InvalidArgs(format!("invalid --threads value '{val}'"))
                })?;
                if !(1..=256).contains(&parsed) {
                    return Err(NauticalError::InvalidArgs(
                        "--threads must be between 1 and 256".into(),
                    ));
                }
                opts.cpu_threads = Some(parsed);
            }
            other if !other.starts_with('-') && matches!(target, StartTarget::Custom(None)) => {
                target = StartTarget::Custom(Some(other.to_string()));
                i += 1;
            }
            other => {
                return Err(NauticalError::InvalidArgs(format!(
                    "unknown option '{other}' for 'start'"
                )));
            }
        }
    }

    opts.target = target;
    Ok(Command::Start(opts))
}

fn parse_import(args: &[String]) -> Result<Command> {
    if args.is_empty() {
        return Err(NauticalError::InvalidArgs(
            "usage: nautical-model import <PATH> [--name <alias>] [--set-default] [--no-checksum]"
                .into(),
        ));
    }

    let mut path: Option<PathBuf> = None;
    let mut name: Option<String> = None;
    let mut set_default = false;
    let mut no_checksum = false;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--name" => {
                name = Some(next_val(args, &mut i, "--name")?);
            }
            "--set-default" => {
                set_default = true;
                i += 1;
            }
            "--no-checksum" => {
                no_checksum = true;
                i += 1;
            }
            other if other.starts_with('-') => {
                return Err(NauticalError::InvalidArgs(format!(
                    "unknown option '{other}' for 'import'"
                )));
            }
            positional => {
                if path.is_some() {
                    return Err(NauticalError::InvalidArgs(format!(
                        "unexpected extra positional argument '{positional}' for 'import'"
                    )));
                }
                path = Some(PathBuf::from(positional));
                i += 1;
            }
        }
    }

    let path = path.ok_or_else(|| {
        NauticalError::InvalidArgs("missing model PATH for 'import'".into())
    })?;

    Ok(Command::Import(ImportOptions {
        path,
        name,
        set_default,
        no_checksum,
    }))
}

fn parse_forget(args: &[String]) -> Result<Command> {
    if args.is_empty() {
        return Err(NauticalError::InvalidArgs(
            "usage: nautical-model forget <alias>".into(),
        ));
    }
    if args.len() > 1 {
        return Err(NauticalError::InvalidArgs(format!(
            "unexpected argument '{}' for 'forget'; usage: nautical-model forget <alias>",
            args[1]
        )));
    }
    if args[0].starts_with('-') {
        return Err(NauticalError::InvalidArgs(format!(
            "unknown option '{}' for 'forget'; usage: nautical-model forget <alias>",
            args[0]
        )));
    }
    Ok(Command::Forget(args[0].clone()))
}

fn parse_check(args: &[String]) -> Result<Command> {
    let mut json = false;
    for arg in args {
        match arg.as_str() {
            "--json" => json = true,
            other => {
                return Err(NauticalError::InvalidArgs(format!(
                    "unknown option '{other}' for 'check'; usage: nautical-model check [--json]"
                )));
            }
        }
    }
    Ok(Command::Check { json })
}

fn parse_config(args: &[String]) -> Result<Command> {
    if args.is_empty() || args[0] == "show" {
        if args.len() > 1 {
            return Err(NauticalError::InvalidArgs(
                "usage: nautical-model config [show | set <key> <value> | reset]".into(),
            ));
        }
        return Ok(Command::Config(ConfigAction::Show));
    }
    match args[0].as_str() {
        "reset" => {
            if args.len() > 1 {
                return Err(NauticalError::InvalidArgs(
                    "usage: nautical-model config reset".into(),
                ));
            }
            Ok(Command::Config(ConfigAction::Reset))
        }
        "set" => {
            if args.len() != 3 {
                return Err(NauticalError::InvalidArgs(
                    "usage: nautical-model config set <key> <value>".into(),
                ));
            }
            Ok(Command::Config(ConfigAction::Set {
                key: args[1].clone(),
                value: args[2].clone(),
            }))
        }
        other => Err(NauticalError::InvalidArgs(format!(
            "unknown config subcommand '{other}'; expected show, set, or reset"
        ))),
    }
}

fn next_val(args: &[String], i: &mut usize, flag: &str) -> Result<String> {
    if *i + 1 >= args.len() {
        return Err(NauticalError::InvalidArgs(format!(
            "option '{flag}' requires a value"
        )));
    }
    let val = args[*i + 1].clone();
    *i += 2;
    Ok(val)
}

pub fn help_text() -> &'static str {
    "\
nautical-model - Local AI model management and serving controller for Nautical OS

USAGE:
  nautical-model list
  nautical-model status
  nautical-model start <light|full|custom> [OPTIONS]
  nautical-model stop
  nautical-model import <PATH> [OPTIONS]
  nautical-model forget <alias>
  nautical-model check [--json]
  nautical-model config [show | set <key> <value> | reset]

COMMANDS:
  list                  List built-in and imported models plus runtime providers
  status                Show serving status, endpoint, health, and resource settings
  start <target>        Start or switch to 'light', 'full', or 'custom'
  stop                  Reliably stop the running model service (No-AI mode)
  import <PATH>         Validate and register a local HF directory or .gguf file
  forget <alias>        Remove a user-imported alias from config (never deletes files)
  check [--json]        Run bounded read-only synthetic checks on running loopback model
  config                View or update per-user resource and runtime preferences
  serve                 Internal entrypoint invoked by nautical-model.service
  idle-check            Internal entrypoint invoked by nautical-model-idle.timer

START OPTIONS:
  --cpu                 Force CPU serving (llama-server for GGUF or CPU vLLM)
  --provider <name>     Override provider: auto, vllm-gpu, vllm-cpu, llama-server
  --name <alias>        Select a specific imported custom model (with 'start custom')
  --context <tokens>    Override max context length (256..131072)
  --gpu-memory <ratio>  Override GPU memory utilization (0.10..0.98)
  --threads <count>     Override CPU thread count (1..256)
  --no-verify           Skip checksum verification on start
  --dry-run             Validate and print launch plan without starting service

IMPORT OPTIONS:
  --name <alias>        Custom model name (defaults to directory/file name)
  --set-default         Set as the default model for 'start custom'
  --no-checksum         Skip SHA-256 checksum computation during import

ENDPOINTS & DEFAULTS:
  Endpoint:     http://127.0.0.1:8787/v1/chat/completions (loopback only)
  Model alias:  nautical
  Systemdir:    /var/lib/nautical/models/{light,full} (+ optional light.gguf, full.gguf)
  User config:  ~/.config/nautical/model.toml
"
}
