use std::env;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use crate::error::{NauticalError, Result};
use crate::http_probe::check_port_open;
use crate::paths::{SYSTEMD_IDLE_TIMER_NAME, SYSTEMD_SERVICE_NAME};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SystemdUnitState {
    Active,
    Activating,
    Deactivating,
    Inactive,
    Failed,
    Unavailable,
}

impl SystemdUnitState {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Active => "active",
            Self::Activating => "activating",
            Self::Deactivating => "deactivating",
            Self::Inactive => "inactive",
            Self::Failed => "failed",
            Self::Unavailable => "unavailable",
        }
    }
}

pub fn is_systemd_user_available() -> bool {
    if env::var("NAUTICAL_NO_SYSTEMD")
        .map(|v| matches!(v.trim(), "1" | "true" | "yes"))
        .unwrap_or(false)
    {
        return false;
    }
    #[cfg(not(unix))]
    {
        false
    }
    #[cfg(unix)]
    {
        Command::new("systemctl")
            .args(["--user", "show-environment"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    }
}

pub fn query_unit_state(unit: &str) -> SystemdUnitState {
    if !is_systemd_user_available() {
        return SystemdUnitState::Unavailable;
    }
    let output = Command::new("systemctl")
        .args(["--user", "is-active", unit])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output();

    let Ok(out) = output else {
        return SystemdUnitState::Unavailable;
    };
    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
    match text.as_str() {
        "active" => SystemdUnitState::Active,
        "activating" | "reloading" => SystemdUnitState::Activating,
        "deactivating" => SystemdUnitState::Deactivating,
        "failed" => SystemdUnitState::Failed,
        "inactive" | "dead" => SystemdUnitState::Inactive,
        _ => SystemdUnitState::Inactive,
    }
}

pub fn start_model_service(enable_idle_timer: bool) -> Result<()> {
    run_systemctl(&["--user", "restart", SYSTEMD_SERVICE_NAME])?;
    if enable_idle_timer {
        // Restart (rather than start) so the idle timer countdown resets cleanly on model restart.
        let _ = run_systemctl(&["--user", "restart", SYSTEMD_IDLE_TIMER_NAME]);
    } else {
        stop_idle_timer();
    }
    Ok(())
}

pub fn stop_idle_timer() {
    if is_systemd_user_available() {
        let _ = run_systemctl(&["--user", "stop", SYSTEMD_IDLE_TIMER_NAME]);
    }
}

pub fn stop_model_service(port: u16) -> Result<()> {
    stop_idle_timer();
    run_systemctl(&["--user", "stop", SYSTEMD_SERVICE_NAME])?;

    // Wait reliably until both systemd reports inactive and loopback port is closed.
    let deadline = Instant::now() + Duration::from_secs(15);
    while Instant::now() < deadline {
        let state = query_unit_state(SYSTEMD_SERVICE_NAME);
        let stopped = matches!(
            state,
            SystemdUnitState::Inactive | SystemdUnitState::Failed | SystemdUnitState::Unavailable
        );
        if stopped && !check_port_open(port) {
            return Ok(());
        }
        thread::sleep(Duration::from_millis(200));
    }

    if check_port_open(port) {
        return Err(NauticalError::Service(format!(
            "timed out waiting for loopback port {port} to close after stopping {SYSTEMD_SERVICE_NAME}"
        )));
    }
    Ok(())
}

fn run_systemctl(args: &[&str]) -> Result<()> {
    let output = Command::new("systemctl")
        .args(args)
        .stdin(Stdio::null())
        .output()
        .map_err(|e| NauticalError::io("failed to execute systemctl", e))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
        return Err(NauticalError::Service(format!(
            "systemctl {} failed: {}",
            args.join(" "),
            if stderr.is_empty() {
                format!("exit code {:?}", output.status.code())
            } else {
                stderr
            }
        )));
    }
    Ok(())
}

/// Terminates a directly tracked PID (used only when running outside systemd user session).
#[cfg(unix)]
pub fn stop_pid_reliably(pid: u32, port: u16) -> Result<()> {
    // Send SIGTERM via kill(1) without shell execution.
    let _ = Command::new("kill")
        .args(["-TERM", &pid.to_string()])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();

    let deadline = Instant::now() + Duration::from_secs(10);
    while Instant::now() < deadline {
        let alive = Command::new("kill")
            .args(["-0", &pid.to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false);
        if !alive && !check_port_open(port) {
            return Ok(());
        }
        thread::sleep(Duration::from_millis(150));
    }

    let _ = Command::new("kill")
        .args(["-KILL", &pid.to_string()])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
    Ok(())
}

#[cfg(not(unix))]
pub fn stop_pid_reliably(_pid: u32, _port: u16) -> Result<()> {
    Ok(())
}
