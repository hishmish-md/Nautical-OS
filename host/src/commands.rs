//! Fixed local read operations. Collectors never invoke a shell, inherit
//! client configuration, request authentication or report raw stderr.
use std::{
    fs,
    io::Read,
    os::unix::{
        fs::{FileTypeExt, MetadataExt, PermissionsExt},
        process::CommandExt,
    },
    path::Path,
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Missing {
    Absent,
    Access,
    Timeout,
    Invalid,
    NotRunning,
}

impl Missing {
    pub fn text(self) -> &'static str {
        match self {
            Self::Absent => "Not installed",
            Self::Access => "Not accessible",
            Self::Timeout => "Check timed out",
            Self::Invalid => "Status unavailable",
            Self::NotRunning => "Service inactive",
        }
    }
}

pub type Check<T> = Result<T, Missing>;

pub fn installed(path: &str) -> bool {
    fs::metadata(path).is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
}

fn uid() -> u32 {
    // SAFETY: getuid takes no arguments and returns the real local user ID.
    unsafe { libc::getuid() }
}

pub fn is_root() -> bool {
    uid() == 0
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Scope {
    System,
    User,
}
impl Scope {
    pub fn title(self) -> &'static str {
        match self {
            Self::User => "Your session",
            Self::System => "System",
        }
    }

    fn socket(self) -> String {
        match self {
            Self::User => format!("/run/user/{}/docker.sock", uid()),
            Self::System => "/run/docker.sock".into(),
        }
    }

    pub fn socket_available(self) -> Check<()> {
        // The user explicitly selects one of these two local endpoints. Docker
        // contexts and discoverable endpoints never supply connection targets.
        let user = uid();
        if user == 0 {
            return Err(Missing::Access);
        }
        let path = self.socket();
        let meta = fs::symlink_metadata(&path).map_err(|_| Missing::Access)?;
        let owner = if self == Self::User { user } else { 0 };
        if !meta.file_type().is_socket() || meta.uid() != owner {
            return Err(Missing::Access);
        }
        let path = std::ffi::CString::new(path).map_err(|_| Missing::Invalid)?;
        // SAFETY: access checks the current real user's permission on this
        // NUL-terminated local path. It never opens or writes the socket.
        if unsafe { libc::access(path.as_ptr(), libc::W_OK) } == 0 {
            Ok(())
        } else {
            Err(Missing::Access)
        }
    }
}

fn probe(path: &'static str) -> Command {
    let mut cmd = Command::new(path);
    cmd.env_clear()
        .env("PATH", "/usr/bin")
        .env("LANG", "C")
        .env("LC_ALL", "C")
        .env("HOME", "/proc/self")
        .env("CARGO_NET_OFFLINE", "true")
        .env("RUSTUP_NO_UPDATE_CHECK", "1")
        .env("GOTOOLCHAIN", "local")
        .env("GOENV", "off")
        .env("GOPROXY", "off")
        .env("UV_OFFLINE", "1")
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env("DOCKER_CONFIG", "/proc/self/nautical-empty")
        .env("DOCKER_HOST", "unix:///proc/self/nautical-disabled.sock")
        .env("CONTAINER_HOST", "unix:///proc/self/nautical-disabled.sock")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .current_dir("/")
        .process_group(0);
    cmd
}

fn kill_group(child: &mut std::process::Child) {
    // SAFETY: process_group(0) makes this unreaped child the leader
    // of its own group, containing only our short-lived probe.
    let pgid = child.id() as i32;
    if pgid > 1 {
        unsafe {
            libc::kill(-pgid, libc::SIGKILL);
        }
    }
    let _ = child.wait();
}

fn run(cmd: Command, seconds: u64) -> Check<String> {
    run_bounded(cmd, seconds, 384 * 1024, None)
}

fn run_bounded(
    mut cmd: Command,
    seconds: u64,
    max_bytes: u64,
    cancel: Option<&AtomicBool>,
) -> Check<String> {
    if cancel.is_some_and(|flag| flag.load(Ordering::Relaxed)) {
        return Err(Missing::Timeout);
    }
    let mut child = cmd.spawn().map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            Missing::Absent
        } else {
            Missing::Access
        }
    })?;
    let output = child.stdout.take().ok_or(Missing::Invalid)?;
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut bytes = Vec::new();
        let result = output
            .take(max_bytes.saturating_add(1))
            .read_to_end(&mut bytes)
            .map(|_| bytes);
        let _ = tx.send(result);
    });
    let limit = Duration::from_secs(seconds);
    let start = Instant::now();
    loop {
        if cancel.is_some_and(|flag| flag.load(Ordering::Relaxed)) {
            kill_group(&mut child);
            return Err(Missing::Timeout);
        }
        match child.try_wait() {
            Ok(Some(exit)) => {
                if !exit.success() {
                    return Err(Missing::Access);
                }
                break;
            }
            Ok(None) if start.elapsed() < limit => thread::sleep(Duration::from_millis(25)),
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(Missing::Invalid);
            }
            Ok(None) => {
                kill_group(&mut child);
                return Err(Missing::Timeout);
            }
        }
    }
    let bytes = rx
        .recv_timeout(Duration::from_millis(300))
        .map_err(|_| Missing::Timeout)?
        .map_err(|_| Missing::Invalid)?;
    if cancel.is_some_and(|flag| flag.load(Ordering::Relaxed)) {
        return Err(Missing::Timeout);
    }
    if bytes.len() as u64 > max_bytes {
        return Err(Missing::Invalid);
    }
    String::from_utf8(bytes).map_err(|_| Missing::Invalid)
}

fn manager(scope: Scope) -> Command {
    let mut cmd = probe("/usr/bin/systemctl");
    cmd.args(["--no-ask-password", "--no-pager"]);
    if scope == Scope::User {
        let dir = format!("/run/user/{}", uid());
        cmd.env("XDG_RUNTIME_DIR", &dir)
            .env("DBUS_SESSION_BUS_ADDRESS", format!("unix:path={dir}/bus"))
            .arg("--user");
    }
    cmd
}

pub fn failed(scope: Scope) -> Check<u32> {
    let mut cmd = manager(scope);
    cmd.args(["show", "--property=NFailedUnits", "--value"]);
    run(cmd, 3)?.trim().parse().map_err(|_| Missing::Invalid)
}

pub fn units(scope: Scope, names: &[&'static str]) -> Check<String> {
    let mut cmd = manager(scope);
    cmd.args([
        "show",
        "--property=Id,LoadState,ActiveState,UnitFileState",
        "--",
    ])
    .args(names);
    run(cmd, 3)
}

pub fn workbench() -> Check<String> {
    let mut cmd = probe("/usr/bin/nautical-workbench");
    cmd.args(["status", "--json"]);
    run(cmd, 6)
}

pub const DOCKER_PATH: &str = "/usr/bin/docker";

fn docker_command(scope: Scope) -> Command {
    let mut cmd = probe(DOCKER_PATH);
    let endpoint = format!("unix://{}", scope.socket());
    cmd.env("DOCKER_HOST", &endpoint).args([
        "--host",
        &endpoint,
        "container",
        "ls",
        "--all",
        "--format",
        "{{.State}}\t{{.Status}}",
    ]);
    cmd
}

/// Called only after an explicit local count request and a fresh service check.
pub fn docker(scope: Scope) -> Check<String> {
    scope.socket_available()?;
    run(docker_command(scope), 5)
}

pub const NVIDIA_SMI_PATH: &str = "/usr/bin/nvidia-smi";
pub const NVIDIA_OUTPUT_LIMIT: u64 = 4096;

fn nvidia_command() -> Command {
    let mut cmd = probe(NVIDIA_SMI_PATH);
    cmd.args([
        "-i",
        "0",
        "--query-gpu=memory.total,memory.used,utilization.gpu",
        "--format=csv,noheader,nounits",
    ]);
    cmd
}

/// Called only after an explicit button press and successful NVIDIA preflight.
pub fn nvidia_memory(cancel: &AtomicBool) -> Check<String> {
    if is_root() {
        return Err(Missing::Access);
    }
    run_bounded(nvidia_command(), 3, NVIDIA_OUTPUT_LIMIT, Some(cancel))
}

#[derive(Clone, Copy)]
pub enum Link {
    Handbook,
    Hosting,
    Development,
    RecoveryGuide,
    Diagnostics,
    Recovery,
}
impl Link {
    fn target(self) -> (&'static str, &'static [&'static str]) {
        match self {
            Self::Handbook => ("/usr/bin/nautical-handbook", &[]),
            Self::Hosting => (
                "/usr/bin/nautical-handbook",
                &["--page", "packages-containers"],
            ),
            Self::Development => ("/usr/bin/nautical-handbook", &["--page", "development"]),
            Self::RecoveryGuide => ("/usr/bin/nautical-handbook", &["--page", "recovery"]),
            Self::Diagnostics => ("/usr/bin/nautical-ui", &["--diagnostics"]),
            Self::Recovery => ("/usr/bin/nautical-recovery", &["--gui"]),
        }
    }
    pub fn available(self) -> bool {
        installed(self.target().0)
    }
    pub fn launch(self) -> Check<()> {
        let (path, args) = self.target();
        let mut child = Command::new(Path::new(path))
            .args(args)
            .env_remove("NAUTICAL_HANDBOOK_DIR")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .current_dir("/")
            .spawn()
            .map_err(|_| Missing::Absent)?;
        thread::spawn(move || {
            let _ = child.wait();
        });
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fixed_docker_scope() {
        let cmd = docker_command(Scope::System);
        assert_eq!(cmd.get_program(), DOCKER_PATH);
        assert_eq!(DOCKER_PATH, "/usr/bin/docker");
        let args: Vec<_> = cmd.get_args().collect();
        assert_eq!(
            args,
            [
                "--host",
                "unix:///run/docker.sock",
                "container",
                "ls",
                "--all",
                "--format",
                "{{.State}}\t{{.Status}}"
            ]
        );
        assert!(
            docker_command(Scope::User)
                .get_args()
                .nth(1)
                .unwrap()
                .to_string_lossy()
                .starts_with("unix:///run/user/")
        );
        assert!(
            cmd.get_envs()
                .all(|(key, _)| key != "DOCKER_CONTEXT" && key != "DOCKER_TLS_VERIFY")
        );
    }

    #[test]
    fn fixed_nvidia_probe() {
        let cmd = nvidia_command();
        assert_eq!(cmd.get_program(), NVIDIA_SMI_PATH);
        let args: Vec<_> = cmd.get_args().collect();
        assert_eq!(
            args,
            [
                "-i",
                "0",
                "--query-gpu=memory.total,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ]
        );
        assert!(
            cmd.get_envs()
                .any(|(k, v)| k == "PATH" && v == Some(std::ffi::OsStr::new("/usr/bin")))
        );
        assert!(
            cmd.get_envs()
                .any(|(k, v)| k == "LC_ALL" && v == Some(std::ffi::OsStr::new("C")))
        );
    }
}
