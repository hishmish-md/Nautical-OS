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
                    return Err("missing value for `--profile` (expected: development, hosting, audit)".to_string());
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
                    return Err("missing value for `--template` (expected: rust, python, web, compose)".to_string());
                };
                template = Some(TemplateKind::parse(val).ok_or_else(|| {
                    format!("unknown template '{val}' (expected: rust, python, web, compose)")
                })?);
            }
            s if s.starts_with("--template=") => {
                let val = &s["--template=".len()..];
                template = Some(TemplateKind::parse(val).ok_or_else(|| {
                    format!("unknown template '{val}' (expected: rust, python, web, compose)")
                })?);
            }
            other if other.starts_with('-') => {
                return Err(format!(
                    "unexpected flag '{other}' for `create`. Usage: nautical-workbench create --template rust|python|web|compose <new-directory>"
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
        "missing required `--template rust|python|web|compose` flag. Usage: nautical-workbench create --template <kind> <new-directory>".to_string()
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
                    other => {
                        return Err(format!("unexpected argument '{other}' for `aur status`"));
                    }
                }
            }
            Ok(Command::AurStatus { json })
        }
        "opt-in" => {
            if args.len() > 1 {
                return Err(format!("unexpected argument '{}' for `aur opt-in`", args[1]));
            }
            Ok(Command::AurOptIn)
        }
        "opt-out" => {
            if args.len() > 1 {
                return Err(format!("unexpected argument '{}' for `aur opt-out`", args[1]));
            }
            Ok(Command::AurOptOut)
        }
        "review" => {
            let mut opt_in_flag = false;
            let mut package: Option<String> = None;
            for a in &args[1..] {
                match a.as_str() {
                    "--opt-in" => opt_in_flag = true,
                    "-h" | "--help" => return Ok(Command::Help(Some("aur".to_string()))),
                    other if other.starts_with('-') => {
                        return Err(format!(
                            "unexpected flag '{other}' for `aur review`. Usage: nautical-workbench aur review [--opt-in] <pkg>"
                        ));
                    }
                    pkg => {
                        if package.is_some() {
                            return Err(format!("unexpected extra package argument '{pkg}'"));
                        }
                        package = Some(pkg.to_string());
                    }
                }
            }
            let package = package.ok_or_else(|| {
                "missing <pkg> argument. Usage: nautical-workbench aur review [--opt-in] <pkg>"
                    .to_string()
            })?;
            Ok(Command::AurReview {
                package,
                opt_in_flag,
            })
        }
        other => Err(format!(
            "unknown `aur` action '{other}' (expected: status, opt-in, opt-out, review)"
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
  nautical-workbench create --template rust|python|web|compose <new-directory>

SAFETY DEFAULTS:
  - Writes ONLY into a new or empty directory (never overwrites existing files)
  - Binds servers and container ports to 127.0.0.1 (loopback) by default
  - Zero telemetry, zero privilege escalation, non-root container defaults
"
        .to_string(),
        Some("aur") => "\
nautical-workbench aur — Manual, opt-in, read-only AUR PKGBUILD review helper

USAGE:
  nautical-workbench aur status [--json]
  nautical-workbench aur opt-in
  nautical-workbench aur opt-out
  nautical-workbench aur review [--opt-in] <pkg>

SECURITY REQUIREMENTS FOR `aur review`:
  1. Must run as a non-root user (refused for root / UID 0)
  2. Must be explicitly opted in via `aur opt-in` or `--opt-in`
  3. Must run inside an interactive local TTY (refused in pipes/SSH/daemons)
  4. Package name is strictly validated against Arch PKGBUILD naming rules
  5. Fetches ONLY https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=<pkg>
     using `curl --disable` (no user config), HTTPS-only, no redirects,
     bounded size and timeout
  6. Renders control characters harmlessly; NEVER executes or installs code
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
  create --template rust|python|web|compose <dir> Create local starter in empty dir
  aur status|opt-in|opt-out|review <pkg>          Manual opt-in AUR PKGBUILD review
  version                                         Show version

PRINCIPLES:
  - No administrative or network actions by default
  - No telemetry, no offensive tools, no fake results
  - Loopback-only (127.0.0.1) starter templates
  - Manual, non-root, local-TTY-only read-only AUR review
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
    }

    #[test]
    fn rejects_invalid_create_usage() {
        assert!(parse_args(["create", "only-dir"]).is_err());
        assert!(parse_args(["create", "--template", "rust"]).is_err());
        assert!(parse_args(["create", "--template", "unknown", "dir"]).is_err());
    }
}
