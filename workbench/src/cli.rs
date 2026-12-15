use crate::catalog::ProfileKind;
use crate::templates::TemplateKind;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Command {
    Help(Option<String>),
    Version,
    Status {
        json: bool,
    },
    Catalog {
        profile: Option<ProfileKind>,
        json: bool,
    },
    Create {
        template: TemplateKind,
        directory: String,
    },
    AurStatus {
        json: bool,
    },
    AurOptIn,
    AurOptOut,
    AurReview {
        package: String,
        opt_in_flag: bool,
    },
    AurSave {
        package: String,
        opt_in_flag: bool,
    },
    AurDiff {
        package: String,
        opt_in_flag: bool,
    },
    DockerStatus {
        json: bool,
    },
    DockerPreflight {
        json: bool,
    },
    DockerStart {
        json: bool,
    },
    DockerStop {
        json: bool,
    },
    DockerVerify {
        json: bool,
    },
}

pub fn parse_args<I, S>(args: I) -> Result<Command, String>
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    let items: Vec<String> = args.into_iter().map(|s| s.as_ref().to_string()).collect();
    if items.is_empty() {
        return Ok(Command::Help(None));
    }

    match items[0].as_str() {
        "help" | "-h" | "--help" => {
            let topic = items.get(1).cloned();
            Ok(Command::Help(topic))
        }
        "-V" | "--version" | "version" => Ok(Command::Version),
        "status" => parse_status(&items[1..]),
        "catalog" => parse_catalog(&items[1..]),
        "create" => parse_create(&items[1..]),
        "docker" => parse_docker(&items[1..]),
        "aur" => parse_aur(&items[1..]),
        other => Err(format!(
            "unknown subcommand '{other}'. Run `nautical-workbench help` for usage."
        )),
    }
}

fn parse_status(args: &[String]) -> Result<Command, String> {
    let mut json = false;
    for arg in args {
        match arg.as_str() {
            "--json" => json = true,
            "-h" | "--help" => return Ok(Command::Help(Some("status".to_string()))),
            other => {
                return Err(format!(
                    "unexpected argument '{other}' for `status`. Usage: nautical-workbench status [--json]"
                ));
            }
        }
    }
    Ok(Command::Status { json })
}

fn parse_catalog(args: &[String]) -> Result<Command, String> {
    let mut profile: Option<ProfileKind> = None;
    let mut json = false;
    let mut idx = 0;

    while idx < args.len() {
        let arg = args[idx].as_str();
        match arg {
            "-h" | "--help" => return Ok(Command::Help(Some("catalog".to_string()))),
            "--json" => json = true,
            "--profile" | "-p" => {
                idx += 1;
                let Some(val) = args.get(idx) else {
                    return Err(
                        "missing value for `--profile` (expected: development, hosting, audit)"
                            .to_string(),
                    );
                };
                profile = Some(ProfileKind::parse(val).ok_or_else(|| {
                    format!("unknown profile '{val}' (expected: development, hosting, audit)")
                })?);
            }
            s if s.starts_with("--profile=") => {
                let val = &s["--profile=".len()..];
                profile = Some(ProfileKind::parse(val).ok_or_else(|| {
                    format!("unknown profile '{val}' (expected: development, hosting, audit)")
                })?);
            }
            other if !other.starts_with('-') => {
                if profile.is_some() {
                    return Err(format!("unexpected extra profile argument '{other}'"));
                }
                profile = Some(ProfileKind::parse(other).ok_or_else(|| {
                    format!("unknown profile '{other}' (expected: development, hosting, audit)")
                })?);
            }
            other => {
                return Err(format!(
                    "unexpected flag '{other}' for `catalog`. Usage: nautical-workbench catalog [--profile development|hosting|audit] [--json]"
                ));
            }
        }
        idx += 1;
    }

    Ok(Command::Catalog { profile, json })
}

fn parse_create(args: &[String]) -> Result<Command, String> {
    let mut template: Option<TemplateKind> = None;
    let mut directory: Option<String> = None;
    let mut idx = 0;

    while idx < args.len() {
        let arg = args[idx].as_str();
        match arg {
            "-h" | "--help" => return Ok(Command::Help(Some("create".to_string()))),
            "--template" | "-t" => {
                idx += 1;
                let Some(val) = args.get(idx) else {
                    return Err("missing value for `--template` (expected: rust, python, web, compose, host-demo)".to_string());
                };
                template = Some(TemplateKind::parse(val).ok_or_else(|| {
                    format!("unknown template '{val}' (expected: rust, python, web, compose, host-demo)")
                })?);
            }
            s if s.starts_with("--template=") => {
                let val = &s["--template=".len()..];
                template = Some(TemplateKind::parse(val).ok_or_else(|| {
                    format!("unknown template '{val}' (expected: rust, python, web, compose, host-demo)")
                })?);
            }
            other if other.starts_with('-') => {
                return Err(format!(
                    "unexpected flag '{other}' for `create`. Usage: nautical-workbench create --template rust|python|web|compose|host-demo <new-directory>"
                ));
            }
            dir => {
                if directory.is_some() {
                    return Err(format!(
                        "unexpected extra positional argument '{dir}'. Expected a single <new-directory>."
                    ));
                }
                directory = Some(dir.to_string());
            }
        }
        idx += 1;
    }

    let template = template.ok_or_else(|| {
        "missing required `--template rust|python|web|compose|host-demo` flag. Usage: nautical-workbench create --template <kind> <new-directory>".to_string()
    })?;
    let directory = directory.ok_or_else(|| {
        "missing required <new-directory> argument. Usage: nautical-workbench create --template <kind> <new-directory>".to_string()
    })?;

    Ok(Command::Create {
        template,
        directory,
    })
}

fn parse_aur(args: &[String]) -> Result<Command, String> {
    if args.is_empty() {
        return Ok(Command::Help(Some("aur".to_string())));
    }

    match args[0].as_str() {
        "-h" | "--help" | "help" => Ok(Command::Help(Some("aur".to_string()))),
        "status" => {
            let mut json = false;
            for a in &args[1..] {
                match a.as_str() {
                    "--json" => json = true,
                    _ => return Err("Expected `aur status [--json]`.".into()),
                }
            }
            Ok(Command::AurStatus { json })
        }
        "opt-in" => {
            if args.len() > 1 {
                return Err("Unexpected argument for `aur opt-in`.".into());
            }
            Ok(Command::AurOptIn)
        }
        "opt-out" => {
            if args.len() > 1 {
                return Err("Unexpected argument for `aur opt-out`.".into());
            }
            Ok(Command::AurOptOut)
        }
        action @ ("review" | "diff") => {
            let mut opt_in_flag = false;
            let mut save = false;
            let mut package: Option<String> = None;
            for a in &args[1..] {
                match a.as_str() {
                    "--opt-in" if !opt_in_flag => opt_in_flag = true,
                    "--save" if action == "review" && !save => save = true,
                    "-h" | "--help" => return Ok(Command::Help(Some("aur".to_string()))),
                    other if other.starts_with('-') => {
                        return Err(format!("Unexpected or repeated flag for `aur {action}`. See `nautical-workbench help aur`."));
                    }
                    pkg => {
                        if package.is_some() {
                            return Err("Supply one AUR package base name.".into());
                        }
                        package = Some(pkg.to_string());
                    }
                }
            }
            let package = package.ok_or("Supply one AUR package base name.")?;
            crate::aur::validate_package_name(&package)?;
            Ok(if action == "diff" {
                Command::AurDiff {
                    package,
                    opt_in_flag,
                }
            } else if save {
                Command::AurSave {
                    package,
                    opt_in_flag,
                }
            } else {
                Command::AurReview {
                    package,
                    opt_in_flag,
                }
            })
        }
        _ => Err("Unknown AUR action. Choose status, opt-in, opt-out, review or diff.".into()),
    }
}

fn parse_docker(args: &[String]) -> Result<Command, String> {
    if args.is_empty() {
        return Ok(Command::Help(Some("docker".to_string())));
    }

    let action = args[0].as_str();
    if matches!(action, "-h" | "--help" | "help") {
        return Ok(Command::Help(Some("docker".to_string())));
    }

    let mut json = false;
    for a in &args[1..] {
        match a.as_str() {
            "--json" => json = true,
            "-h" | "--help" => return Ok(Command::Help(Some("docker".to_string()))),
            other => {
                return Err(format!(
                    "unexpected argument '{other}' for `docker {action}`. Usage: nautical-workbench docker {action} [--json]"
                ));
            }
        }
    }

    match action {
        "status" => Ok(Command::DockerStatus { json }),
        "preflight" => Ok(Command::DockerPreflight { json }),
        "start" => Ok(Command::DockerStart { json }),
        "stop" => Ok(Command::DockerStop { json }),
        "verify" => Ok(Command::DockerVerify { json }),
        other => Err(format!(
            "unknown `docker` action '{other}' (expected: status, preflight, start, stop, verify)"
        )),
    }
}

pub fn render_help(topic: Option<&str>) -> String {
    match topic.map(|s| s.to_ascii_lowercase()).as_deref() {
        Some("status") => "\
nautical-workbench status — Offline environment and service status check

USAGE:
  nautical-workbench status [--json]

DESCRIPTION:
  Inspects local PATH for rust, cargo, uv, python, go, node, docker, compose,
  git, nftables, and ufw, and performs a read-only systemd unit check for
  docker.service, nftables.service, and ufw.service on Linux.

  Performs NO network requests and NO administrative changes.
"
        .to_string(),
        Some("catalog") => "\
nautical-workbench catalog — Curated distro profiles for development, hosting, and defensive audits

USAGE:
  nautical-workbench catalog [--profile development|hosting|audit] [--json]

PROFILES:
  development (dev)   Compilers, runtimes, editors from Nautical packages
  hosting             Loopback-first containers, Podman/Docker guidance, firewalls
  audit (defensive)   Strictly defensive local inspection and verification tools
"
        .to_string(),
        Some("create") => "\
nautical-workbench create — Scaffold an offline, loopback-only local starter project

USAGE:
  nautical-workbench create --template rust|python|web|compose|host-demo <new-directory>

TEMPLATES:
  rust        Zero-dependency loopback HTTP starter (127.0.0.1:8080)
  python      Python stdlib loopback HTTP starter + unittest (127.0.0.1:8000)
  web         Static HTML/CSS/JS starter with Python/Node loopback server
  compose     Hardened loopback-only Containerfile + compose.yaml starter
  host-demo   Offline loopback hosting demo with start/status/test/stop script (127.0.0.1:8088)

SAFETY DEFAULTS:
  - Writes ONLY into a new or empty directory (never overwrites existing files)
  - Binds servers and container ports to 127.0.0.1 (loopback) by default
  - Zero telemetry, zero privilege escalation, non-root container defaults
"
        .to_string(),
        Some("docker") => "\
nautical-workbench docker — Opt-in user-session rootless Docker manager

USAGE:
  nautical-workbench docker status [--json]
  nautical-workbench docker preflight [--json]
  nautical-workbench docker start [--json]
  nautical-workbench docker stop [--json]
  nautical-workbench docker verify [--json]

SAFETY GUARANTEES:
  - Manages ONLY the user session unit `systemctl --user start|stop docker.service`
  - Disabled by default; never auto-enabled
  - Uses ONLY the user's own socket at `/run/user/<uid>/docker.sock`
  - Refuses to start/stop if a pre-existing custom unit override or external unit is active
  - NEVER touches system `docker.service`, `docker` group, root privileges,
    config files, current Docker context, or host firewall

EXPLICIT DOCKER_HOST USAGE:
  export DOCKER_HOST=\"unix:///run/user/$(id -u)/docker.sock\"
"
        .to_string(),
        Some("aur") => "\
nautical-workbench aur — Inspect and compare untrusted PKGBUILD text

USAGE:
  nautical-workbench aur status [--json]
  nautical-workbench aur opt-in
  nautical-workbench aur opt-out
  nautical-workbench aur review [--opt-in] [--save] <pkg>
  nautical-workbench aur diff [--opt-in] <pkg>

Use a local terminal as a regular user. Pass --opt-in for one request or
use aur opt-in to remember consent. Both review and diff fetch one recipe
from aur.archlinux.org over HTTPS. No redirects. Limit 256 KiB and 20 s.
Review prints escaped text. With --save, type SAVE <pkg> after reading it
to create a private comparison copy. An existing copy is never replaced.
Diff shows removed (-) and added (+) lines. Opt-out leaves copies in
$XDG_CONFIG_HOME/nautical-workbench/aur-baselines/ (default under ~/.config).
No command executes, builds, installs or approves a recipe.
"
        .to_string(),
        _ => "\
nautical-workbench — Offline-first developer, hosting, audit, and opt-in AUR CLI

USAGE:
  nautical-workbench <command> [options]

COMMANDS:
  help [command]                                  Show help information
  status [--json]                                 Offline toolchain & service check
  catalog [--profile dev|hosting|audit] [--json]  Show curated distro profiles
  create --template rust|python|web|compose|host-demo <dir>  Create local starter in empty dir
  docker status|preflight|start|stop|verify       Opt-in rootless Docker user manager
  aur status|opt-in|opt-out|review|diff           Opt-in AUR review and comparison
  version                                         Show version

PRINCIPLES:
  - No administrative or network actions by default
  - No telemetry, no offensive tools, no fake results
  - Loopback-only (127.0.0.1) starter templates
  - Manual AUR review for regular users in a local terminal
"
        .to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_all_primary_commands() {
        assert_eq!(parse_args(["help"]).unwrap(), Command::Help(None));
        assert_eq!(
            parse_args(["status", "--json"]).unwrap(),
            Command::Status { json: true }
        );
        assert_eq!(
            parse_args(["catalog", "--profile", "hosting"]).unwrap(),
            Command::Catalog {
                profile: Some(ProfileKind::Hosting),
                json: false
            }
        );
        assert_eq!(
            parse_args(["create", "--template", "rust", "demo"]).unwrap(),
            Command::Create {
                template: TemplateKind::Rust,
                directory: "demo".to_string()
            }
        );
        assert_eq!(
            parse_args(["aur", "review", "--opt-in", "yay-bin"]).unwrap(),
            Command::AurReview {
                package: "yay-bin".to_string(),
                opt_in_flag: true
            }
        );
        assert_eq!(
            parse_args(["docker", "status", "--json"]).unwrap(),
            Command::DockerStatus { json: true }
        );
        assert_eq!(
            parse_args(["docker", "preflight"]).unwrap(),
            Command::DockerPreflight { json: false }
        );
        assert_eq!(
            parse_args(["docker", "start"]).unwrap(),
            Command::DockerStart { json: false }
        );
        assert_eq!(
            parse_args(["docker", "stop", "--json"]).unwrap(),
            Command::DockerStop { json: true }
        );
        assert_eq!(
            parse_args(["docker", "verify"]).unwrap(),
            Command::DockerVerify { json: false }
        );
        assert_eq!(
            parse_args(["create", "--template", "host-demo", "my-demo"]).unwrap(),
            Command::Create {
                template: TemplateKind::HostDemo,
                directory: "my-demo".to_string()
            }
        );
    }

    #[test]
    fn aur_baseline_flags_are_explicit_and_bounded() {
        assert_eq!(
            parse_args(["aur", "review", "demo", "--save", "--opt-in"]).unwrap(),
            Command::AurSave {
                package: "demo".into(),
                opt_in_flag: true
            }
        );
        assert_eq!(
            parse_args(["aur", "diff", "--opt-in", "demo"]).unwrap(),
            Command::AurDiff {
                package: "demo".into(),
                opt_in_flag: true
            }
        );
        for args in [
            vec!["aur", "diff", "demo", "--save"],
            vec!["aur", "review", "--save", "--save", "demo"],
            vec!["aur", "review", "demo", "--save", "file"],
            vec!["aur", "diff", "demo", "--opt-in", "--opt-in"],
            vec!["aur", "review", "../demo"],
            vec!["aur", "review", "--save"],
            vec!["aur", "diff", "demo", "--force"],
        ] {
            assert!(parse_args(args).is_err());
        }
    }

    #[test]
    fn rejects_invalid_docker_actions() {
        assert!(parse_args(["docker", "enable"]).is_err());
        assert!(parse_args(["docker", "status", "--unknown"]).is_err());
    }

    #[test]
    fn rejects_invalid_create_usage() {
        assert!(parse_args(["create", "only-dir"]).is_err());
        assert!(parse_args(["create", "--template", "rust"]).is_err());
        assert!(parse_args(["create", "--template", "unknown", "dir"]).is_err());
    }
}
