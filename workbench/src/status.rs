use std::env;
use std::path::{Path, PathBuf};
use std::process::Command;

use crate::aur::{self, AurContext};
use crate::docker::{self, DockerEnv, RealDockerEnv};
use crate::json;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ToolState {
    Installed,
    Missing,
}

impl ToolState {
    pub fn as_str(&self) -> &'static str {
        match self {
            ToolState::Installed => "installed",
            ToolState::Missing => "missing",
        }
    }
}

#[derive(Debug, Clone)]
pub struct ToolStatus {
    pub name: &'static str,
    pub binary: &'static str,
    pub state: ToolState,
    pub version: Option<String>,
    pub detail: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ServiceState {
    Running,
    Disabled,
    InactiveEnabled,
    Inactive,
    NotInstalled,
    Unavailable,
}

impl ServiceState {
    pub fn as_str(&self) -> &'static str {
        match self {
            ServiceState::Running => "running",
            ServiceState::Disabled => "disabled",
            ServiceState::InactiveEnabled => "enabled (stopped)",
            ServiceState::Inactive => "inactive",
            ServiceState::NotInstalled => "not-installed",
            ServiceState::Unavailable => "unavailable",
        }
    }
}

#[derive(Debug, Clone)]
pub struct ServiceStatus {
    pub unit: &'static str,
    pub state: ServiceState,
    pub note: String,
}

#[derive(Debug, Clone)]
pub struct StatusReport {
    pub platform: &'static str,
    pub tools: Vec<ToolStatus>,
    pub services: Vec<ServiceStatus>,
    pub aur_opted_in: bool,
    pub aur_state_path: Option<PathBuf>,
    pub is_root: bool,
    pub is_local_tty: bool,
    pub rootless_docker_unit_state: String,
    pub rootless_docker_unit_origin: String,
    pub rootless_docker_socket: String,
}

pub fn collect_status() -> StatusReport {
    let tools = vec![
        probe_tool("rust", &[("rustc", &["--version"])]),
        probe_tool("cargo", &[("cargo", &["--version"])]),
        probe_tool("uv", &[("uv", &["--version"])]),
        probe_tool("python", &[("python3", &["--version"]), ("python", &["--version"])]),
        probe_tool("go", &[("go", &["version"])]),
        probe_tool("node", &[("node", &["--version"])]),
        probe_tool("docker", &[("docker", &["--version"])]),
        probe_tool(
            "compose",
            &[
                ("docker", &["compose", "version"]),
                ("docker-compose", &["--version"]),
                ("podman", &["compose", "version"]),
            ],
        ),
        probe_tool("git", &[("git", &["--version"])]),
        probe_tool("nftables", &[("nft", &["--version"])]),
        probe_tool("ufw", &[("ufw", &["--version"])]),
    ];

    let services = vec![
        probe_service("docker.service"),
        probe_service("nftables.service"),
        probe_service("ufw.service"),
    ];

    let ctx = AurContext::detect();
    let aur_state_path = aur::state_file_path().ok();
    let aur_opted_in = aur_state_path
        .as_ref()
        .map(|p| aur::is_opted_in_at(p))
        .unwrap_or(false);

    let docker_env = RealDockerEnv::new();
    let rootless_unit = docker::inspect_user_unit(&docker_env);
    let rootless_socket = docker::expected_socket_path(docker_env.uid());

    StatusReport {
        platform: env::consts::OS,
        tools,
        services,
        aur_opted_in,
        aur_state_path,
        is_root: ctx.is_root,
        is_local_tty: ctx.is_local_tty,
        rootless_docker_unit_state: rootless_unit.active_state,
        rootless_docker_unit_origin: rootless_unit.origin.as_str().to_string(),
        rootless_docker_socket: rootless_socket,
    }
}

fn probe_tool(name: &'static str, candidates: &[(&'static str, &[&str])]) -> ToolStatus {
    for &(bin, args) in candidates {
        if let Some(found_path) = find_in_path(bin) {
            match Command::new(&found_path).args(args).output() {
                Ok(output) if output.status.success() => {
                    let stdout = String::from_utf8_lossy(&output.stdout);
                    let stderr = String::from_utf8_lossy(&output.stderr);
                    let first_line = stdout
                        .lines()
                        .chain(stderr.lines())
                        .map(str::trim)
                        .find(|l| !l.is_empty())
                        .map(ToOwned::to_owned);
                    return ToolStatus {
                        name,
                        binary: bin,
                        state: ToolState::Installed,
                        version: first_line,
                        detail: Some(found_path.display().to_string()),
                    };
                }
                Ok(output) => {
                    // For multi-command probes like `docker compose version`, if docker exists
                    // but compose subcommand fails, continue trying fallback candidates.
                    if candidates.len() > 1 {
                        continue;
                    }
                    let code = output
                        .status
                        .code()
                        .map(|c| format!("exit code {c}"))
                        .unwrap_or_else(|| "terminated by signal".to_string());
                    return ToolStatus {
                        name,
                        binary: bin,
                        state: ToolState::Installed,
                        version: None,
                        detail: Some(format!("{} (probe returned {code})", found_path.display())),
                    };
                }
                Err(_) => continue,
            }
        }
    }

    let primary = candidates.first().map(|(b, _)| *b).unwrap_or(name);
    ToolStatus {
        name,
        binary: primary,
        state: ToolState::Missing,
        version: None,
        detail: None,
    }
}

fn probe_service(unit: &'static str) -> ServiceStatus {
    if cfg!(not(target_os = "linux")) {
        return ServiceStatus {
            unit,
            state: ServiceState::Unavailable,
            note: format!("systemd service inspection is Linux-only (current OS: {})", env::consts::OS),
        };
    }

    let Some(systemctl) = find_in_path("systemctl") else {
        return ServiceStatus {
            unit,
            state: ServiceState::Unavailable,
            note: "systemctl not found in PATH".to_string(),
        };
    };

    let active_out = Command::new(&systemctl)
        .args(["is-active", unit])
        .output();
    let enabled_out = Command::new(&systemctl)
        .args(["is-enabled", unit])
        .output();

    let active_str = active_out
        .ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .unwrap_or_default();
    let enabled_str = enabled_out
        .ok()
        .map(|o| {
            let s = String::from_utf8_lossy(&o.stdout).trim().to_string();
            if s.is_empty() {
                String::from_utf8_lossy(&o.stderr).trim().to_string()
            } else {
                s
            }
        })
        .unwrap_or_default();

    if active_str == "active" {
        return ServiceStatus {
            unit,
            state: ServiceState::Running,
            note: format!("active ({})", if enabled_str.is_empty() { "unknown" } else { &enabled_str }),
        };
    }

    if enabled_str.contains("not-found") || enabled_str.contains("No such file") {
        return ServiceStatus {
            unit,
            state: ServiceState::NotInstalled,
            note: "unit file not installed".to_string(),
        };
    }

    if enabled_str == "disabled" || enabled_str == "masked" {
        return ServiceStatus {
            unit,
            state: ServiceState::Disabled,
            note: format!("{} / {}", if active_str.is_empty() { "inactive" } else { &active_str }, enabled_str),
        };
    }

    if enabled_str == "enabled" || enabled_str == "static" {
        return ServiceStatus {
            unit,
            state: ServiceState::InactiveEnabled,
            note: format!("{} / {}", if active_str.is_empty() { "inactive" } else { &active_str }, enabled_str),
        };
    }

    if active_str == "inactive" || active_str == "failed" {
        return ServiceStatus {
            unit,
            state: ServiceState::Inactive,
            note: format!("{} ({})", active_str, if enabled_str.is_empty() { "unknown" } else { &enabled_str }),
        };
    }

    ServiceStatus {
        unit,
        state: ServiceState::Unavailable,
        note: "systemd manager not reachable (offline/container/chroot)".to_string(),
    }
}

pub fn find_in_path(binary: &str) -> Option<PathBuf> {
    let path_var = env::var_os("PATH")?;
    let exts: Vec<String> = if cfg!(windows) {
        env::var("PATHEXT")
            .unwrap_or_else(|_| ".EXE;.CMD;.BAT;.COM".to_string())
            .split(';')
            .filter(|s| !s.is_empty())
            .map(|s| s.to_ascii_lowercase())
            .collect()
    } else {
        vec![String::new()]
    };

    for dir in env::split_paths(&path_var) {
        if dir.as_os_str().is_empty() {
            continue;
        }
        let direct = dir.join(binary);
        if is_executable_file(&direct) {
            return Some(direct);
        }
        if cfg!(windows) {
            for ext in &exts {
                let candidate = dir.join(format!("{binary}{ext}"));
                if is_executable_file(&candidate) {
                    return Some(candidate);
                }
            }
        }
    }
    None
}

fn is_executable_file(path: &Path) -> bool {
    path.is_file()
}

pub fn render_text(report: &StatusReport) -> String {
    let mut out = String::new();
    out.push_str("Nautical Workbench — Offline Environment Status\n");
    out.push_str("===============================================\n");
    out.push_str(&format!("Platform: {} (no network or admin actions performed)\n\n", report.platform));

    out.push_str("Toolchain & Utilities:\n");
    for t in &report.tools {
        let ver = t.version.as_deref().unwrap_or("-");
        out.push_str(&format!(
            "  {:<10} {:<10} {}\n",
            t.name,
            t.state.as_str(),
            ver
        ));
    }

    out.push_str("\nServices (read-only check):\n");
    for s in &report.services {
        out.push_str(&format!(
            "  {:<18} {:<18} {}\n",
            s.unit,
            s.state.as_str(),
            s.note
        ));
    }

    out.push_str("\nRootless Docker (user session, opt-in):\n");
    out.push_str(&format!(
        "  docker.service (user)  {} (origin: {}, socket: {})\n",
        report.rootless_docker_unit_state,
        report.rootless_docker_unit_origin,
        report.rootless_docker_socket
    ));
    out.push_str("  Manage with: `nautical-workbench docker status|preflight|start|stop|verify`\n");

    out.push_str("\nSafety & AUR Review Context:\n");
    out.push_str(&format!(
        "  AUR opt-in:   {} ({})\n",
        if report.aur_opted_in { "enabled" } else { "disabled (default)" },
        report
            .aur_state_path
            .as_ref()
            .map(|p| p.display().to_string())
            .unwrap_or_else(|| "unavailable".to_string())
    ));
    out.push_str(&format!(
        "  Privilege:    {}\n",
        if report.is_root { "root (AUR review blocked)" } else { "non-root" }
    ));
    out.push_str(&format!(
        "  Local TTY:    {}\n",
        if report.is_local_tty { "yes" } else { "no (non-interactive or remote session)" }
    ));

    out
}

pub fn render_json(report: &StatusReport) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!("  \"platform\": {},\n", json::escape_str(report.platform)));
    out.push_str("  \"offline\": true,\n");
    out.push_str("  \"tools\": [\n");
    for (idx, t) in report.tools.iter().enumerate() {
        let comma = if idx + 1 < report.tools.len() { "," } else { "" };
        out.push_str(&format!(
            "    {{\"name\": {}, \"binary\": {}, \"state\": {}, \"version\": {}, \"path\": {}}}{}\n",
            json::escape_str(t.name),
            json::escape_str(t.binary),
            json::escape_str(t.state.as_str()),
            json::opt_str(t.version.as_deref()),
            json::opt_str(t.detail.as_deref()),
            comma
        ));
    }
    out.push_str("  ],\n");
    out.push_str("  \"services\": [\n");
    for (idx, s) in report.services.iter().enumerate() {
        let comma = if idx + 1 < report.services.len() { "," } else { "" };
        out.push_str(&format!(
            "    {{\"unit\": {}, \"state\": {}, \"note\": {}}}{}\n",
            json::escape_str(s.unit),
            json::escape_str(s.state.as_str()),
            json::escape_str(&s.note),
            comma
        ));
    }
    out.push_str("  ],\n");
    out.push_str("  \"rootless_docker\": {\n");
    out.push_str("    \"unit\": \"docker.service\",\n");
    out.push_str(&format!(
        "    \"active_state\": {},\n",
        json::escape_str(&report.rootless_docker_unit_state)
    ));
    out.push_str(&format!(
        "    \"origin\": {},\n",
        json::escape_str(&report.rootless_docker_unit_origin)
    ));
    out.push_str(&format!(
        "    \"socket_path\": {}\n",
        json::escape_str(&report.rootless_docker_socket)
    ));
    out.push_str("  },\n");
    out.push_str("  \"aur\": {\n");
    out.push_str(&format!("    \"opted_in\": {},\n", report.aur_opted_in));
    out.push_str(&format!(
        "    \"state_path\": {},\n",
        json::opt_str(report.aur_state_path.as_ref().and_then(|p| p.to_str()))
    ));
    out.push_str(&format!("    \"is_root\": {},\n", report.is_root));
    out.push_str(&format!("    \"is_local_tty\": {}\n", report.is_local_tty));
    out.push_str("  }\n");
    out.push_str("}\n");
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn status_report_contains_all_required_tools() {
        let report = collect_status();
        let names: Vec<&str> = report.tools.iter().map(|t| t.name).collect();
        for required in [
            "rust", "cargo", "uv", "python", "go", "node", "docker", "compose", "git", "nftables",
            "ufw",
        ] {
            assert!(
                names.contains(&required),
                "missing required tool check: {required}"
            );
        }
    }

    #[test]
    fn status_report_renders_text_and_json() {
        let report = collect_status();
        let text = render_text(&report);
        assert!(text.contains("Toolchain & Utilities:"));
        assert!(text.contains("Services (read-only check):"));
        let json_out = render_json(&report);
        assert!(json_out.contains("\"offline\": true"));
        assert!(json_out.contains("\"nftables\""));
    }
}
