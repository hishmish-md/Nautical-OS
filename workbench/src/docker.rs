use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

use crate::json;
use crate::status::find_in_path;

pub const ROOTLESS_WRAPPER_PATH: &str = "/usr/lib/nautical/dockerd-rootless.sh";
pub const USER_UNIT_NAME: &str = "docker.service";
pub const EXTERNAL_PACKAGE_UNIT_PATH: &str = "/usr/lib/systemd/user/docker.service";
pub const NAUTICAL_UNIT_PATHS: &[&str] = &[
    "/usr/share/systemd/user/docker.service",
    "/usr/local/share/systemd/user/docker.service",
    "/usr/local/lib/systemd/user/docker.service",
];
pub const MIN_SUBID_COUNT: u64 = 65_536;

#[derive(Debug, Clone)]
pub struct CmdResult {
    pub success: bool,
    pub code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
}

pub trait DockerEnv {
    fn is_linux(&self) -> bool;
    fn platform(&self) -> &'static str;
    fn is_root(&self) -> bool;
    fn uid(&self) -> Option<u32>;
    fn username(&self) -> Option<String>;
    fn xdg_runtime_dir(&self) -> Option<PathBuf>;
    fn env_docker_host(&self) -> Option<String>;
    fn path_exists(&self, path: &Path) -> bool;
    fn is_executable(&self, path: &Path) -> bool;
    fn is_socket_or_file(&self, path: &Path) -> bool;
    fn find_binary(&self, name: &str) -> Option<PathBuf>;
    fn read_file(&self, path: &Path) -> Option<String>;
    fn run_command(&self, program: &str, args: &[&str]) -> Result<CmdResult, String>;
}

pub struct RealDockerEnv;

impl RealDockerEnv {
    pub fn new() -> Self {
        Self
    }
}

impl Default for RealDockerEnv {
    fn default() -> Self {
        Self::new()
    }
}

impl DockerEnv for RealDockerEnv {
    fn is_linux(&self) -> bool {
        cfg!(target_os = "linux")
    }

    fn platform(&self) -> &'static str {
        env::consts::OS
    }

    fn is_root(&self) -> bool {
        self.uid() == Some(0)
    }

    fn uid(&self) -> Option<u32> {
        #[cfg(target_os = "linux")]
        {
            let status = fs::read_to_string("/proc/self/status").ok()?;
            for line in status.lines() {
                if let Some(rest) = line.strip_prefix("Uid:") {
                    let mut parts = rest.split_whitespace();
                    let real = parts.next().and_then(|s| s.parse::<u32>().ok());
                    let eff = parts.next().and_then(|s| s.parse::<u32>().ok());
                    return eff.or(real);
                }
            }
            None
        }
        #[cfg(not(target_os = "linux"))]
        {
            None
        }
    }

    fn username(&self) -> Option<String> {
        if let Ok(u) = env::var("USER") {
            if !u.trim().is_empty() {
                return Some(u);
            }
        }
        if let Ok(u) = env::var("LOGNAME") {
            if !u.trim().is_empty() {
                return Some(u);
            }
        }
        #[cfg(target_os = "linux")]
        if let Some(uid) = self.uid() {
            if let Ok(passwd) = fs::read_to_string("/etc/passwd") {
                let uid_str = uid.to_string();
                for line in passwd.lines() {
                    let mut fields = line.split(':');
                    let name = fields.next();
                    let _pw = fields.next();
                    let f_uid = fields.next();
                    if f_uid == Some(uid_str.as_str()) {
                        if let Some(n) = name {
                            if !n.is_empty() {
                                return Some(n.to_string());
                            }
                        }
                    }
                }
            }
        }
        #[cfg(windows)]
        if let Ok(u) = env::var("USERNAME") {
            if !u.trim().is_empty() {
                return Some(u);
            }
        }
        None
    }

    fn xdg_runtime_dir(&self) -> Option<PathBuf> {
        env::var_os("XDG_RUNTIME_DIR")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
    }

    fn env_docker_host(&self) -> Option<String> {
        env::var("DOCKER_HOST").ok().filter(|v| !v.trim().is_empty())
    }

    fn path_exists(&self, path: &Path) -> bool {
        path.exists()
    }

    fn is_executable(&self, path: &Path) -> bool {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::metadata(path)
                .map(|m| m.is_file() && (m.permissions().mode() & 0o111 != 0))
                .unwrap_or(false)
        }
        #[cfg(not(unix))]
        {
            path.is_file()
        }
    }

    fn is_socket_or_file(&self, path: &Path) -> bool {
        #[cfg(unix)]
        {
            use std::os::unix::fs::FileTypeExt;
            fs::metadata(path)
                .map(|m| m.file_type().is_socket() || m.is_file())
                .unwrap_or(false)
        }
        #[cfg(not(unix))]
        {
            path.exists()
        }
    }

    fn find_binary(&self, name: &str) -> Option<PathBuf> {
        find_in_path(name)
    }

    fn read_file(&self, path: &Path) -> Option<String> {
        fs::read_to_string(path).ok()
    }

    fn run_command(&self, program: &str, args: &[&str]) -> Result<CmdResult, String> {
        let output = Command::new(program)
            .args(args)
            .output()
            .map_err(|e| format!("failed to invoke `{program}`: {e}"))?;
        Ok(CmdResult {
            success: output.status.success(),
            code: output.status.code(),
            stdout: String::from_utf8_lossy(&output.stdout).to_string(),
            stderr: String::from_utf8_lossy(&output.stderr).to_string(),
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CheckStatus {
    Pass,
    Warn,
    Fail,
}

impl CheckStatus {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Pass => "pass",
            Self::Warn => "warn",
            Self::Fail => "fail",
        }
    }
}

#[derive(Debug, Clone)]
pub struct PreflightCheck {
    pub id: &'static str,
    pub label: &'static str,
    pub required: bool,
    pub status: CheckStatus,
    pub detail: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UnitOrigin {
    Nautical,
    CustomOverride,
    ExternalPackage,
    Missing,
    Unavailable,
}

impl UnitOrigin {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Nautical => "nautical",
            Self::CustomOverride => "custom-override",
            Self::ExternalPackage => "external-package",
            Self::Missing => "missing",
            Self::Unavailable => "unavailable",
        }
    }
}

#[derive(Debug, Clone)]
pub struct UserUnitInfo {
    pub unit: &'static str,
    pub load_state: String,
    pub active_state: String,
    pub sub_state: String,
    pub unit_file_state: String,
    pub fragment_path: Option<String>,
    pub drop_in_paths: Vec<String>,
    pub origin: UnitOrigin,
    pub external_package_unit_present: bool,
    pub note: String,
}

#[derive(Debug, Clone)]
pub struct PreflightReport {
    pub platform: &'static str,
    pub is_root: bool,
    pub uid: Option<u32>,
    pub username: Option<String>,
    pub socket_path: String,
    pub docker_host: String,
    pub ready: bool,
    pub checks: Vec<PreflightCheck>,
    pub unit: UserUnitInfo,
}

#[derive(Debug, Clone)]
pub struct DockerStatusReport {
    pub platform: &'static str,
    pub is_root: bool,
    pub uid: Option<u32>,
    pub username: Option<String>,
    pub socket_path: String,
    pub socket_present: bool,
    pub docker_host: String,
    pub env_docker_host: Option<String>,
    pub env_docker_host_matches: bool,
    pub unit: UserUnitInfo,
    pub preflight_ready: bool,
    pub failed_checks: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct VerifyReport {
    pub verified: bool,
    pub unit_active: bool,
    pub socket_present: bool,
    pub rootless_confirmed: bool,
    pub server_version: Option<String>,
    pub socket_path: String,
    pub docker_host: String,
    pub detail: String,
}

#[derive(Debug, Clone)]
pub struct LifecycleResult {
    pub action: &'static str,
    pub unit: &'static str,
    pub active_state: String,
    pub socket_path: String,
    pub docker_host: String,
    pub message: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SubIdAllocation {
    pub entries: Vec<(u64, u64)>,
    pub total_count: u64,
}

pub fn expected_socket_path(uid: Option<u32>) -> String {
    match uid {
        Some(u) => format!("/run/user/{u}/docker.sock"),
        None => "/run/user/<uid>/docker.sock".to_string(),
    }
}

pub fn expected_docker_host(uid: Option<u32>) -> String {
    format!("unix://{}", expected_socket_path(uid))
}

pub fn parse_subid_content(content: &str, username: Option<&str>, uid: Option<u32>) -> SubIdAllocation {
    let uid_str = uid.map(|u| u.to_string());
    let mut entries = Vec::new();
    let mut total_count: u64 = 0;

    for raw_line in content.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let mut parts = line.split(':');
        let Some(owner) = parts.next() else { continue };
        let Some(start_s) = parts.next() else { continue };
        let Some(count_s) = parts.next() else { continue };
        if parts.next().is_some() {
            continue;
        }

        let owner_matches = username.is_some_and(|u| owner == u)
            || uid_str.as_deref().is_some_and(|id| owner == id);
        if !owner_matches {
            continue;
        }

        if let (Ok(start), Ok(count)) = (start_s.trim().parse::<u64>(), count_s.trim().parse::<u64>()) {
            if count > 0 {
                entries.push((start, count));
                total_count = total_count.saturating_add(count);
            }
        }
    }

    SubIdAllocation {
        entries,
        total_count,
    }
}

pub fn inspect_user_unit(env: &dyn DockerEnv) -> UserUnitInfo {
    let external_present = env.path_exists(Path::new(EXTERNAL_PACKAGE_UNIT_PATH));

    if !env.is_linux() {
        return UserUnitInfo {
            unit: USER_UNIT_NAME,
            load_state: "unavailable".to_string(),
            active_state: "unavailable".to_string(),
            sub_state: "unavailable".to_string(),
            unit_file_state: "unavailable".to_string(),
            fragment_path: None,
            drop_in_paths: Vec::new(),
            origin: UnitOrigin::Unavailable,
            external_package_unit_present: external_present,
            note: format!(
                "systemd --user rootless Docker is Linux-only (current OS: {})",
                env.platform()
            ),
        };
    }

    if env.find_binary("systemctl").is_none() {
        return UserUnitInfo {
            unit: USER_UNIT_NAME,
            load_state: "unavailable".to_string(),
            active_state: "unavailable".to_string(),
            sub_state: "unavailable".to_string(),
            unit_file_state: "unavailable".to_string(),
            fragment_path: None,
            drop_in_paths: Vec::new(),
            origin: UnitOrigin::Unavailable,
            external_package_unit_present: external_present,
            note: "systemctl not found in PATH".to_string(),
        };
    }

    let show = env.run_command(
        "systemctl",
        &[
            "--user",
            "show",
            "--no-pager",
            "-p",
            "LoadState",
            "-p",
            "ActiveState",
            "-p",
            "SubState",
            "-p",
            "UnitFileState",
            "-p",
            "FragmentPath",
            "-p",
            "DropInPaths",
            USER_UNIT_NAME,
        ],
    );

    let Ok(res) = show else {
        return UserUnitInfo {
            unit: USER_UNIT_NAME,
            load_state: "unavailable".to_string(),
            active_state: "unavailable".to_string(),
            sub_state: "unavailable".to_string(),
            unit_file_state: "unavailable".to_string(),
            fragment_path: None,
            drop_in_paths: Vec::new(),
            origin: UnitOrigin::Unavailable,
            external_package_unit_present: external_present,
            note: "failed to execute `systemctl --user show`".to_string(),
        };
    };

    if !res.success && res.stdout.trim().is_empty() {
        let err_detail = res.stderr.lines().next().unwrap_or("user systemd manager not reachable").trim();
        return UserUnitInfo {
            unit: USER_UNIT_NAME,
            load_state: "unavailable".to_string(),
            active_state: "unavailable".to_string(),
            sub_state: "unavailable".to_string(),
            unit_file_state: "unavailable".to_string(),
            fragment_path: None,
            drop_in_paths: Vec::new(),
            origin: UnitOrigin::Unavailable,
            external_package_unit_present: external_present,
            note: format!("systemd --user manager unavailable: {err_detail}"),
        };
    }

    let mut load_state = String::new();
    let mut active_state = String::new();
    let mut sub_state = String::new();
    let mut unit_file_state = String::new();
    let mut fragment_path: Option<String> = None;
    let mut drop_in_paths: Vec<String> = Vec::new();

    for line in res.stdout.lines() {
        if let Some((k, v)) = line.split_once('=') {
            let val = v.trim();
            match k.trim() {
                "LoadState" => load_state = val.to_string(),
                "ActiveState" => active_state = val.to_string(),
                "SubState" => sub_state = val.to_string(),
                "UnitFileState" => unit_file_state = val.to_string(),
                "FragmentPath" if !val.is_empty() => fragment_path = Some(val.to_string()),
                "DropInPaths" if !val.is_empty() => {
                    drop_in_paths = val.split_whitespace().map(ToOwned::to_owned).collect();
                }
                _ => {}
            }
        }
    }

    if load_state.is_empty() {
        load_state = "unknown".to_string();
    }
    if active_state.is_empty() {
        active_state = "unknown".to_string();
    }
    if sub_state.is_empty() {
        sub_state = "unknown".to_string();
    }
    if unit_file_state.is_empty() {
        unit_file_state = "unknown".to_string();
    }

    let origin = classify_unit_origin(
        &load_state,
        fragment_path.as_deref(),
        &drop_in_paths,
        env,
    );

    let note = match origin {
        UnitOrigin::Nautical => {
            if external_present {
                format!(
                    "Nautical opt-in user unit active path ({}); separate package unit also present at {}",
                    fragment_path.as_deref().unwrap_or("unknown"),
                    EXTERNAL_PACKAGE_UNIT_PATH
                )
            } else {
                format!(
                    "Nautical opt-in user unit ({}; disabled by default)",
                    fragment_path.as_deref().unwrap_or("unknown")
                )
            }
        }
        UnitOrigin::CustomOverride => {
            if !drop_in_paths.is_empty() {
                format!(
                    "pre-existing custom unit or drop-in override detected (fragment: {}, drop-ins: {}); Nautical will not overwrite or manage it",
                    fragment_path.as_deref().unwrap_or("none"),
                    drop_in_paths.join(", ")
                )
            } else {
                format!(
                    "pre-existing custom unit override detected at {}; Nautical will not overwrite or manage it",
                    fragment_path.as_deref().unwrap_or("unknown")
                )
            }
        }
        UnitOrigin::ExternalPackage => format!(
            "external package-owned unit active at {}; Nautical will not overwrite or manage it",
            EXTERNAL_PACKAGE_UNIT_PATH
        ),
        UnitOrigin::Missing => {
            "user unit docker.service is not installed (expected /usr/share/systemd/user/docker.service)"
                .to_string()
        }
        UnitOrigin::Unavailable => "systemd --user manager unavailable".to_string(),
    };

    UserUnitInfo {
        unit: USER_UNIT_NAME,
        load_state,
        active_state,
        sub_state,
        unit_file_state,
        fragment_path,
        drop_in_paths,
        origin,
        external_package_unit_present: external_present,
        note,
    }
}

fn classify_unit_origin(
    load_state: &str,
    fragment_path: Option<&str>,
    drop_in_paths: &[String],
    env: &dyn DockerEnv,
) -> UnitOrigin {
    if load_state == "not-found" || fragment_path.is_none() {
        return UnitOrigin::Missing;
    }

    let frag = fragment_path.unwrap_or_default();

    if !drop_in_paths.is_empty() {
        return UnitOrigin::CustomOverride;
    }

    if frag == EXTERNAL_PACKAGE_UNIT_PATH {
        return UnitOrigin::ExternalPackage;
    }

    if NAUTICAL_UNIT_PATHS.contains(&frag) {
        if let Some(content) = env.read_file(Path::new(frag)) {
            if !content.contains(ROOTLESS_WRAPPER_PATH) {
                return UnitOrigin::CustomOverride;
            }
        }
        return UnitOrigin::Nautical;
    }

    UnitOrigin::CustomOverride
}

pub fn collect_preflight(env: &dyn DockerEnv) -> PreflightReport {
    let uid = env.uid();
    let username = env.username();
    let is_root = env.is_root();
    let socket_path = expected_socket_path(uid);
    let docker_host = expected_docker_host(uid);
    let unit = inspect_user_unit(env);

    let mut checks = Vec::new();

    // 1. Platform check
    if env.is_linux() {
        checks.push(PreflightCheck {
            id: "platform",
            label: "Linux host",
            required: true,
            status: CheckStatus::Pass,
            detail: format!("running on {}", env.platform()),
        });
    } else {
        checks.push(PreflightCheck {
            id: "platform",
            label: "Linux host",
            required: true,
            status: CheckStatus::Fail,
            detail: format!(
                "rootless Docker user service requires Linux (current OS: {})",
                env.platform()
            ),
        });
    }

    // 2. Non-root check
    if is_root {
        checks.push(PreflightCheck {
            id: "non_root",
            label: "Non-root user",
            required: true,
            status: CheckStatus::Fail,
            detail: "running as root (UID 0); rootless Docker must run in a non-root user session"
                .to_string(),
        });
    } else {
        checks.push(PreflightCheck {
            id: "non_root",
            label: "Non-root user",
            required: true,
            status: CheckStatus::Pass,
            detail: match (username.as_deref(), uid) {
                (Some(u), Some(id)) => format!("non-root user '{u}' (UID {id})"),
                (Some(u), None) => format!("non-root user '{u}'"),
                (None, Some(id)) => format!("non-root UID {id}"),
                (None, None) => "non-root user".to_string(),
            },
        });
    }

    // 3. XDG_RUNTIME_DIR / /run/user/<uid> check
    let expected_runtime_dir = uid.map(|u| PathBuf::from(format!("/run/user/{u}")));
    match (&expected_runtime_dir, env.xdg_runtime_dir()) {
        (Some(expected), Some(xdg)) => {
            if xdg == *expected && env.path_exists(expected) {
                checks.push(PreflightCheck {
                    id: "runtime_dir",
                    label: "User runtime dir",
                    required: true,
                    status: CheckStatus::Pass,
                    detail: format!("{} exists and matches XDG_RUNTIME_DIR", expected.display()),
                });
            } else if !env.path_exists(expected) {
                checks.push(PreflightCheck {
                    id: "runtime_dir",
                    label: "User runtime dir",
                    required: true,
                    status: CheckStatus::Fail,
                    detail: format!(
                        "{} does not exist (XDG_RUNTIME_DIR={})",
                        expected.display(),
                        xdg.display()
                    ),
                });
            } else {
                checks.push(PreflightCheck {
                    id: "runtime_dir",
                    label: "User runtime dir",
                    required: true,
                    status: CheckStatus::Warn,
                    detail: format!(
                        "XDG_RUNTIME_DIR is '{}' (expected '{}'); unit will still bind {}",
                        xdg.display(),
                        expected.display(),
                        socket_path
                    ),
                });
            }
        }
        (Some(expected), None) => {
            if env.path_exists(expected) {
                checks.push(PreflightCheck {
                    id: "runtime_dir",
                    label: "User runtime dir",
                    required: true,
                    status: CheckStatus::Pass,
                    detail: format!("{} exists (XDG_RUNTIME_DIR unset in shell; unit sets %t)", expected.display()),
                });
            } else {
                checks.push(PreflightCheck {
                    id: "runtime_dir",
                    label: "User runtime dir",
                    required: true,
                    status: CheckStatus::Fail,
                    detail: format!("{} does not exist and XDG_RUNTIME_DIR is unset", expected.display()),
                });
            }
        }
        (None, _) => {
            checks.push(PreflightCheck {
                id: "runtime_dir",
                label: "User runtime dir",
                required: true,
                status: CheckStatus::Fail,
                detail: "cannot resolve /run/user/<uid> on this platform".to_string(),
            });
        }
    }

    // 4. Upstream rootless wrapper at /usr/lib/nautical/dockerd-rootless.sh
    let wrapper_path = Path::new(ROOTLESS_WRAPPER_PATH);
    if env.is_executable(wrapper_path) {
        checks.push(PreflightCheck {
            id: "rootless_wrapper",
            label: "Rootless wrapper",
            required: true,
            status: CheckStatus::Pass,
            detail: format!("{ROOTLESS_WRAPPER_PATH} present and executable"),
        });
    } else if env.path_exists(wrapper_path) {
        checks.push(PreflightCheck {
            id: "rootless_wrapper",
            label: "Rootless wrapper",
            required: true,
            status: CheckStatus::Fail,
            detail: format!("{ROOTLESS_WRAPPER_PATH} exists but is not executable"),
        });
    } else {
        checks.push(PreflightCheck {
            id: "rootless_wrapper",
            label: "Rootless wrapper",
            required: true,
            status: CheckStatus::Fail,
            detail: format!("missing {ROOTLESS_WRAPPER_PATH}"),
        });
    }

    // 5. Required supporting binaries
    for (id, label, bin, required) in [
        ("bin_docker", "docker CLI", "docker", true),
        ("bin_dockerd", "dockerd engine", "dockerd", true),
        ("bin_rootlesskit", "rootlesskit", "rootlesskit", true),
        ("bin_slirp4netns", "slirp4netns", "slirp4netns", true),
        ("bin_fuse_overlayfs", "fuse-overlayfs", "fuse-overlayfs", true),
        ("bin_newuidmap", "newuidmap (shadow)", "newuidmap", true),
        ("bin_newgidmap", "newgidmap (shadow)", "newgidmap", true),
        ("bin_systemctl", "systemctl", "systemctl", true),
    ] {
        if let Some(found) = env.find_binary(bin) {
            checks.push(PreflightCheck {
                id,
                label,
                required,
                status: CheckStatus::Pass,
                detail: found.display().to_string(),
            });
        } else {
            checks.push(PreflightCheck {
                id,
                label,
                required,
                status: if required {
                    CheckStatus::Fail
                } else {
                    CheckStatus::Warn
                },
                detail: format!("'{bin}' not found in PATH"),
            });
        }
    }

    // 6. /etc/subuid and /etc/subgid
    for (id, label, file_path) in [
        ("subuid", "/etc/subuid", "/etc/subuid"),
        ("subgid", "/etc/subgid", "/etc/subgid"),
    ] {
        match env.read_file(Path::new(file_path)) {
            Some(content) => {
                let alloc = parse_subid_content(&content, username.as_deref(), uid);
                if alloc.total_count >= MIN_SUBID_COUNT {
                    let ranges: Vec<String> = alloc
                        .entries
                        .iter()
                        .map(|(s, c)| format!("{s}:{c}"))
                        .collect();
                    checks.push(PreflightCheck {
                        id,
                        label,
                        required: true,
                        status: CheckStatus::Pass,
                        detail: format!(
                            "allocated {} subordinate IDs ({})",
                            alloc.total_count,
                            ranges.join(", ")
                        ),
                    });
                } else if alloc.total_count > 0 {
                    checks.push(PreflightCheck {
                        id,
                        label,
                        required: true,
                        status: CheckStatus::Fail,
                        detail: format!(
                            "only {} subordinate IDs allocated in {file_path} (need at least {MIN_SUBID_COUNT})",
                            alloc.total_count
                        ),
                    });
                } else {
                    checks.push(PreflightCheck {
                        id,
                        label,
                        required: true,
                        status: CheckStatus::Fail,
                        detail: format!(
                            "no entry for current user in {file_path} (need at least {MIN_SUBID_COUNT} subordinate IDs)"
                        ),
                    });
                }
            }
            None => {
                checks.push(PreflightCheck {
                    id,
                    label,
                    required: true,
                    status: CheckStatus::Fail,
                    detail: format!("{file_path} is missing or unreadable"),
                });
            }
        }
    }

    // 7. User systemd unit status & override safety
    let (unit_status, unit_detail) = match unit.origin {
        UnitOrigin::Nautical => (CheckStatus::Pass, unit.note.clone()),
        UnitOrigin::CustomOverride => (CheckStatus::Fail, unit.note.clone()),
        UnitOrigin::ExternalPackage => (CheckStatus::Fail, unit.note.clone()),
        UnitOrigin::Missing => (CheckStatus::Fail, unit.note.clone()),
        UnitOrigin::Unavailable => (CheckStatus::Fail, unit.note.clone()),
    };
    checks.push(PreflightCheck {
        id: "user_unit",
        label: "User docker.service",
        required: true,
        status: unit_status,
        detail: unit_detail,
    });

    let ready = checks
        .iter()
        .all(|c| !c.required || c.status != CheckStatus::Fail);

    PreflightReport {
        platform: env.platform(),
        is_root,
        uid,
        username,
        socket_path,
        docker_host,
        ready,
        checks,
        unit,
    }
}

pub fn collect_status(env: &dyn DockerEnv) -> DockerStatusReport {
    let preflight = collect_preflight(env);
    let socket_present = env.is_socket_or_file(Path::new(&preflight.socket_path));
    let env_docker_host = env.env_docker_host();
    let env_docker_host_matches = env_docker_host.as_deref() == Some(preflight.docker_host.as_str());
    let failed_checks = preflight
        .checks
        .iter()
        .filter(|c| c.required && c.status == CheckStatus::Fail)
        .map(|c| format!("{}: {}", c.label, c.detail))
        .collect();

    DockerStatusReport {
        platform: preflight.platform,
        is_root: preflight.is_root,
        uid: preflight.uid,
        username: preflight.username,
        socket_path: preflight.socket_path,
        socket_present,
        docker_host: preflight.docker_host,
        env_docker_host,
        env_docker_host_matches,
        unit: preflight.unit,
        preflight_ready: preflight.ready,
        failed_checks,
    }
}

fn ensure_safe_unit_for_lifecycle(unit: &UserUnitInfo, action: &str) -> Result<(), String> {
    match unit.origin {
        UnitOrigin::Nautical => Ok(()),
        UnitOrigin::CustomOverride => Err(format!(
            "REFUSED to {action} `{USER_UNIT_NAME}`: pre-existing custom unit override or drop-in detected ({}). \
             Nautical keeps session lifecycle fail-safe and never modifies or manages custom user units. \
             Manage your custom unit directly with `systemctl --user {action} {USER_UNIT_NAME}`.",
            unit.note
        )),
        UnitOrigin::ExternalPackage => Err(format!(
            "REFUSED to {action} `{USER_UNIT_NAME}`: active unit is owned by a separate package ({EXTERNAL_PACKAGE_UNIT_PATH}). \
             Nautical will not interfere with externally packaged units. \
             Manage it directly with `systemctl --user {action} {USER_UNIT_NAME}`."
        )),
        UnitOrigin::Missing => Err(format!(
            "cannot {action} `{USER_UNIT_NAME}`: Nautical user unit is not installed (expected /usr/share/systemd/user/docker.service)."
        )),
        UnitOrigin::Unavailable => Err(format!(
            "cannot {action} `{USER_UNIT_NAME}`: {}",
            unit.note
        )),
    }
}

pub fn start_session(env: &dyn DockerEnv) -> Result<LifecycleResult, String> {
    if !env.is_linux() {
        return Err(format!(
            "rootless Docker user session is Linux-only (current OS: {})",
            env.platform()
        ));
    }
    if env.is_root() {
        return Err(
            "REFUSED: running as root (UID 0). Rootless Docker must only be started in a non-root user session."
                .to_string(),
        );
    }

    let preflight = collect_preflight(env);
    ensure_safe_unit_for_lifecycle(&preflight.unit, "start")?;

    if !preflight.ready {
        let reasons: Vec<String> = preflight
            .checks
            .iter()
            .filter(|c| c.required && c.status == CheckStatus::Fail)
            .map(|c| format!("  - {}: {}", c.label, c.detail))
            .collect();
        return Err(format!(
            "rootless Docker preflight failed; refusing to start user session:\n{}",
            reasons.join("\n")
        ));
    }

    let res = env.run_command("systemctl", &["--user", "start", USER_UNIT_NAME])?;
    if !res.success {
        let detail = res.stderr.trim();
        return Err(format!(
            "`systemctl --user start {USER_UNIT_NAME}` failed{}",
            if detail.is_empty() {
                String::new()
            } else {
                format!(": {detail}")
            }
        ));
    }

    let refreshed = inspect_user_unit(env);
    Ok(LifecycleResult {
        action: "start",
        unit: USER_UNIT_NAME,
        active_state: refreshed.active_state,
        socket_path: preflight.socket_path,
        docker_host: preflight.docker_host,
        message: "Started opt-in rootless Docker user session (unit remains disabled by default; system daemon untouched).".to_string(),
    })
}

pub fn stop_session(env: &dyn DockerEnv) -> Result<LifecycleResult, String> {
    if !env.is_linux() {
        return Err(format!(
            "rootless Docker user session is Linux-only (current OS: {})",
            env.platform()
        ));
    }
    if env.is_root() {
        return Err(
            "REFUSED: running as root (UID 0). Rootless Docker user sessions are managed only by non-root users."
                .to_string(),
        );
    }

    let unit = inspect_user_unit(env);
    ensure_safe_unit_for_lifecycle(&unit, "stop")?;

    let res = env.run_command("systemctl", &["--user", "stop", USER_UNIT_NAME])?;
    if !res.success {
        let detail = res.stderr.trim();
        return Err(format!(
            "`systemctl --user stop {USER_UNIT_NAME}` failed{}",
            if detail.is_empty() {
                String::new()
            } else {
                format!(": {detail}")
            }
        ));
    }

    let uid = env.uid();
    let refreshed = inspect_user_unit(env);
    Ok(LifecycleResult {
        action: "stop",
        unit: USER_UNIT_NAME,
        active_state: refreshed.active_state,
        socket_path: expected_socket_path(uid),
        docker_host: expected_docker_host(uid),
        message: "Stopped opt-in rootless Docker user session (system daemon and firewall untouched).".to_string(),
    })
}

pub fn verify_session(env: &dyn DockerEnv) -> VerifyReport {
    let uid = env.uid();
    let socket_path = expected_socket_path(uid);
    let docker_host = expected_docker_host(uid);

    if !env.is_linux() {
        return VerifyReport {
            verified: false,
            unit_active: false,
            socket_present: false,
            rootless_confirmed: false,
            server_version: None,
            socket_path,
            docker_host,
            detail: format!("rootless Docker verification is Linux-only (current OS: {})", env.platform()),
        };
    }

    if env.is_root() {
        return VerifyReport {
            verified: false,
            unit_active: false,
            socket_present: false,
            rootless_confirmed: false,
            server_version: None,
            socket_path,
            docker_host,
            detail: "running as root (UID 0); rootless Docker verification requires a non-root user session".to_string(),
        };
    }

    let unit = inspect_user_unit(env);
    let unit_active = unit.active_state == "active";
    let socket_present = env.is_socket_or_file(Path::new(&socket_path));

    if !unit_active {
        return VerifyReport {
            verified: false,
            unit_active,
            socket_present,
            rootless_confirmed: false,
            server_version: None,
            socket_path,
            docker_host,
            detail: format!(
                "user unit `{USER_UNIT_NAME}` is '{}' (start it with `nautical-workbench docker start`)",
                unit.active_state
            ),
        };
    }

    if !socket_present {
        return VerifyReport {
            verified: false,
            unit_active,
            socket_present,
            rootless_confirmed: false,
            server_version: None,
            socket_path: socket_path.clone(),
            docker_host,
            detail: format!("user socket '{socket_path}' is not present"),
        };
    }

    if env.find_binary("docker").is_none() {
        return VerifyReport {
            verified: false,
            unit_active,
            socket_present,
            rootless_confirmed: false,
            server_version: None,
            socket_path,
            docker_host,
            detail: "`docker` CLI not found in PATH".to_string(),
        };
    }

    let info_res = env.run_command(
        "docker",
        &[
            "--host",
            &docker_host,
            "info",
            "--format",
            "{{.ServerVersion}}|{{.SecurityOptions}}",
        ],
    );

    match info_res {
        Ok(out) if out.success => {
            let line = out.stdout.trim();
            let (ver, sec) = line.split_once('|').unwrap_or((line, ""));
            let server_version = if ver.trim().is_empty() {
                None
            } else {
                Some(ver.trim().to_string())
            };
            let rootless_confirmed = sec.to_ascii_lowercase().contains("rootless");
            if rootless_confirmed {
                VerifyReport {
                    verified: true,
                    unit_active,
                    socket_present,
                    rootless_confirmed,
                    server_version: server_version.clone(),
                    socket_path,
                    docker_host,
                    detail: format!(
                        "rootless Docker daemon responding on user socket (server {})",
                        server_version.as_deref().unwrap_or("unknown")
                    ),
                }
            } else {
                VerifyReport {
                    verified: false,
                    unit_active,
                    socket_present,
                    rootless_confirmed,
                    server_version,
                    socket_path,
                    docker_host,
                    detail: format!(
                        "daemon responded on user socket, but SecurityOptions did not report `rootless` (got: '{}')",
                        sec.trim()
                    ),
                }
            }
        }
        Ok(out) => {
            let err = out.stderr.trim();
            VerifyReport {
                verified: false,
                unit_active,
                socket_present,
                rootless_confirmed: false,
                server_version: None,
                socket_path,
                docker_host,
                detail: format!(
                    "`docker --host ... info` failed{}",
                    if err.is_empty() {
                        String::new()
                    } else {
                        format!(": {err}")
                    }
                ),
            }
        }
        Err(e) => VerifyReport {
            verified: false,
            unit_active,
            socket_present,
            rootless_confirmed: false,
            server_version: None,
            socket_path,
            docker_host,
            detail: e,
        },
    }
}

pub fn render_status_text(report: &DockerStatusReport) -> String {
    let mut out = String::new();
    out.push_str("Nautical Workbench — Rootless Docker (User Session)\n");
    out.push_str("===================================================\n");
    out.push_str(&format!(
        "Platform:         {} ({})\n",
        report.platform,
        if report.is_root {
            "root — blocked for rootless mode"
        } else {
            "non-root user session"
        }
    ));
    out.push_str(&format!(
        "User Unit:        {} ({} / {}, enabled: {})\n",
        report.unit.unit,
        report.unit.active_state,
        report.unit.sub_state,
        report.unit.unit_file_state
    ));
    out.push_str(&format!(
        "Unit Origin:      {} ({})\n",
        report.unit.origin.as_str(),
        report.unit.fragment_path.as_deref().unwrap_or("none")
    ));
    if !report.unit.drop_in_paths.is_empty() {
        out.push_str(&format!(
            "Drop-ins:         {}\n",
            report.unit.drop_in_paths.join(", ")
        ));
    }
    out.push_str(&format!("Unit Note:        {}\n", report.unit.note));
    out.push_str(&format!(
        "User Socket:      {} ({})\n",
        report.socket_path,
        if report.socket_present {
            "present"
        } else {
            "not present"
        }
    ));
    out.push_str(&format!(
        "DOCKER_HOST env:  {}\n",
        match &report.env_docker_host {
            Some(v) if report.env_docker_host_matches => format!("{v} (matches user socket)"),
            Some(v) => format!("{v} (does NOT match {})", report.docker_host),
            None => "unset (Docker CLI defaults to system socket unless DOCKER_HOST is set)"
                .to_string(),
        }
    ));
    out.push_str(&format!(
        "Preflight Ready:  {}\n",
        if report.preflight_ready { "yes" } else { "no" }
    ));

    if !report.failed_checks.is_empty() {
        out.push_str("\nPreflight Issues:\n");
        for issue in &report.failed_checks {
            out.push_str(&format!("  - {issue}\n"));
        }
    }

    out.push_str("\nExplicit DOCKER_HOST Usage (per-shell, never modifies Docker context):\n");
    out.push_str(&format!("  export DOCKER_HOST=\"{}\"\n", report.docker_host));
    out.push_str(&format!(
        "  # or one-shot: DOCKER_HOST=\"{}\" docker ps\n",
        report.docker_host
    ));
    out.push_str("\nSafety Boundaries:\n");
    out.push_str("  - Disabled by default; never auto-enabled.\n");
    out.push_str("  - Never touches system docker.service, docker group, config files, docker context, or firewall.\n");
    out
}

pub fn render_status_json(report: &DockerStatusReport) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!("  \"platform\": {},\n", json::escape_str(report.platform)));
    out.push_str(&format!("  \"is_root\": {},\n", report.is_root));
    out.push_str(&format!(
        "  \"uid\": {},\n",
        report.uid.map(|u| u.to_string()).unwrap_or_else(|| "null".to_string())
    ));
    out.push_str(&format!(
        "  \"username\": {},\n",
        json::opt_str(report.username.as_deref())
    ));
    out.push_str(&format!("  \"socket_path\": {},\n", json::escape_str(&report.socket_path)));
    out.push_str(&format!("  \"socket_present\": {},\n", report.socket_present));
    out.push_str(&format!("  \"docker_host\": {},\n", json::escape_str(&report.docker_host)));
    out.push_str(&format!(
        "  \"env_docker_host\": {},\n",
        json::opt_str(report.env_docker_host.as_deref())
    ));
    out.push_str(&format!(
        "  \"env_docker_host_matches\": {},\n",
        report.env_docker_host_matches
    ));
    out.push_str(&format!(
        "  \"export_command\": {},\n",
        json::escape_str(&format!("export DOCKER_HOST=\"{}\"", report.docker_host))
    ));
    out.push_str("  \"unit\": ");
    out.push_str(&render_unit_json(&report.unit, "  "));
    out.push_str(",\n");
    out.push_str(&format!("  \"preflight_ready\": {},\n", report.preflight_ready));
    let failed_refs: Vec<&str> = report.failed_checks.iter().map(String::as_str).collect();
    out.push_str(&format!(
        "  \"failed_checks\": {}\n",
        json::str_array(&failed_refs)
    ));
    out.push_str("}\n");
    out
}

pub fn render_preflight_text(report: &PreflightReport) -> String {
    let mut out = String::new();
    out.push_str("Nautical Workbench — Rootless Docker Preflight\n");
    out.push_str("==============================================\n");
    out.push_str(&format!(
        "Ready:        {}\n",
        if report.ready { "yes" } else { "no" }
    ));
    out.push_str(&format!("User Socket:  {}\n", report.socket_path));
    out.push_str(&format!("DOCKER_HOST:  {}\n\n", report.docker_host));
    out.push_str("Checks:\n");
    for c in &report.checks {
        out.push_str(&format!(
            "  [{:<4}] {:<20} {}\n",
            c.status.as_str().to_ascii_uppercase(),
            c.label,
            c.detail
        ));
    }
    if report.ready {
        out.push_str("\nNext Steps:\n");
        out.push_str("  nautical-workbench docker start\n");
        out.push_str(&format!("  export DOCKER_HOST=\"{}\"\n", report.docker_host));
        out.push_str("  nautical-workbench docker verify\n");
    }
    out
}

pub fn render_preflight_json(report: &PreflightReport) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!("  \"platform\": {},\n", json::escape_str(report.platform)));
    out.push_str(&format!("  \"is_root\": {},\n", report.is_root));
    out.push_str(&format!("  \"ready\": {},\n", report.ready));
    out.push_str(&format!("  \"socket_path\": {},\n", json::escape_str(&report.socket_path)));
    out.push_str(&format!("  \"docker_host\": {},\n", json::escape_str(&report.docker_host)));
    out.push_str("  \"unit\": ");
    out.push_str(&render_unit_json(&report.unit, "  "));
    out.push_str(",\n");
    out.push_str("  \"checks\": [\n");
    for (idx, c) in report.checks.iter().enumerate() {
        let comma = if idx + 1 < report.checks.len() { "," } else { "" };
        out.push_str(&format!(
            "    {{\"id\": {}, \"label\": {}, \"required\": {}, \"status\": {}, \"detail\": {}}}{}\n",
            json::escape_str(c.id),
            json::escape_str(c.label),
            c.required,
            json::escape_str(c.status.as_str()),
            json::escape_str(&c.detail),
            comma
        ));
    }
    out.push_str("  ]\n");
    out.push_str("}\n");
    out
}

pub fn render_lifecycle_text(res: &LifecycleResult) -> String {
    let mut out = String::new();
    out.push_str(&format!("{}\n", res.message));
    out.push_str(&format!("  Unit:        {} ({})\n", res.unit, res.active_state));
    out.push_str(&format!("  User Socket: {}\n", res.socket_path));
    if res.action == "start" {
        out.push_str("\nUse this shell with rootless Docker (no context changes):\n");
        out.push_str(&format!("  export DOCKER_HOST=\"{}\"\n", res.docker_host));
        out.push_str("  nautical-workbench docker verify\n");
    }
    out
}

pub fn render_lifecycle_json(res: &LifecycleResult) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!("  \"action\": {},\n", json::escape_str(res.action)));
    out.push_str(&format!("  \"unit\": {},\n", json::escape_str(res.unit)));
    out.push_str(&format!("  \"active_state\": {},\n", json::escape_str(&res.active_state)));
    out.push_str(&format!("  \"socket_path\": {},\n", json::escape_str(&res.socket_path)));
    out.push_str(&format!("  \"docker_host\": {},\n", json::escape_str(&res.docker_host)));
    out.push_str(&format!(
        "  \"export_command\": {},\n",
        json::escape_str(&format!("export DOCKER_HOST=\"{}\"", res.docker_host))
    ));
    out.push_str(&format!("  \"message\": {}\n", json::escape_str(&res.message)));
    out.push_str("}\n");
    out
}

pub fn render_verify_text(report: &VerifyReport) -> String {
    let mut out = String::new();
    out.push_str("Nautical Workbench — Rootless Docker Verification\n");
    out.push_str("=================================================\n");
    out.push_str(&format!(
        "Verified:           {}\n",
        if report.verified { "PASS" } else { "FAIL" }
    ));
    out.push_str(&format!(
        "User Unit Active:   {}\n",
        if report.unit_active { "yes" } else { "no" }
    ));
    out.push_str(&format!(
        "User Socket Ready:  {} ({})\n",
        if report.socket_present { "yes" } else { "no" },
        report.socket_path
    ));
    out.push_str(&format!(
        "Rootless Confirmed: {}\n",
        if report.rootless_confirmed { "yes" } else { "no" }
    ));
    out.push_str(&format!(
        "Server Version:     {}\n",
        report.server_version.as_deref().unwrap_or("-")
    ));
    out.push_str(&format!("Detail:             {}\n", report.detail));
    out.push_str("\nExplicit DOCKER_HOST Usage:\n");
    out.push_str(&format!("  export DOCKER_HOST=\"{}\"\n", report.docker_host));
    out
}

pub fn render_verify_json(report: &VerifyReport) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!("  \"verified\": {},\n", report.verified));
    out.push_str(&format!("  \"unit_active\": {},\n", report.unit_active));
    out.push_str(&format!("  \"socket_present\": {},\n", report.socket_present));
    out.push_str(&format!("  \"rootless_confirmed\": {},\n", report.rootless_confirmed));
    out.push_str(&format!(
        "  \"server_version\": {},\n",
        json::opt_str(report.server_version.as_deref())
    ));
    out.push_str(&format!("  \"socket_path\": {},\n", json::escape_str(&report.socket_path)));
    out.push_str(&format!("  \"docker_host\": {},\n", json::escape_str(&report.docker_host)));
    out.push_str(&format!(
        "  \"export_command\": {},\n",
        json::escape_str(&format!("export DOCKER_HOST=\"{}\"", report.docker_host))
    ));
    out.push_str(&format!("  \"detail\": {}\n", json::escape_str(&report.detail)));
    out.push_str("}\n");
    out
}

fn render_unit_json(unit: &UserUnitInfo, indent: &str) -> String {
    let drop_refs: Vec<&str> = unit.drop_in_paths.iter().map(String::as_str).collect();
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!("{indent}  \"unit\": {},\n", json::escape_str(unit.unit)));
    out.push_str(&format!("{indent}  \"load_state\": {},\n", json::escape_str(&unit.load_state)));
    out.push_str(&format!("{indent}  \"active_state\": {},\n", json::escape_str(&unit.active_state)));
    out.push_str(&format!("{indent}  \"sub_state\": {},\n", json::escape_str(&unit.sub_state)));
    out.push_str(&format!("{indent}  \"unit_file_state\": {},\n", json::escape_str(&unit.unit_file_state)));
    out.push_str(&format!(
        "{indent}  \"fragment_path\": {},\n",
        json::opt_str(unit.fragment_path.as_deref())
    ));
    out.push_str(&format!(
        "{indent}  \"drop_in_paths\": {},\n",
        json::str_array(&drop_refs)
    ));
    out.push_str(&format!(
        "{indent}  \"origin\": {},\n",
        json::escape_str(unit.origin.as_str())
    ));
    out.push_str(&format!(
        "{indent}  \"external_package_unit_present\": {},\n",
        unit.external_package_unit_present
    ));
    out.push_str(&format!("{indent}  \"note\": {}\n", json::escape_str(&unit.note)));
    out.push_str(&format!("{indent}}}"));
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::collections::{HashMap, HashSet};

    struct MockEnv {
        is_linux: bool,
        is_root: bool,
        uid: Option<u32>,
        username: Option<String>,
        xdg_runtime_dir: Option<PathBuf>,
        env_docker_host: Option<String>,
        existing_paths: HashSet<String>,
        executable_paths: HashSet<String>,
        sockets: HashSet<String>,
        binaries: HashMap<String, PathBuf>,
        files: HashMap<String, String>,
        commands: HashMap<String, CmdResult>,
        invoked: RefCell<Vec<String>>,
    }

    impl MockEnv {
        fn healthy_linux() -> Self {
            let mut existing_paths = HashSet::new();
            existing_paths.insert("/run/user/1000".to_string());
            existing_paths.insert(ROOTLESS_WRAPPER_PATH.to_string());
            existing_paths.insert("/usr/share/systemd/user/docker.service".to_string());

            let mut executable_paths = HashSet::new();
            executable_paths.insert(ROOTLESS_WRAPPER_PATH.to_string());

            let mut binaries = HashMap::new();
            for bin in [
                "docker",
                "dockerd",
                "rootlesskit",
                "slirp4netns",
                "fuse-overlayfs",
                "newuidmap",
                "newgidmap",
                "systemctl",
            ] {
                binaries.insert(bin.to_string(), PathBuf::from(format!("/usr/bin/{bin}")));
            }

            let mut files = HashMap::new();
            files.insert("/etc/subuid".to_string(), "alice:100000:65536\n".to_string());
            files.insert("/etc/subgid".to_string(), "alice:100000:65536\n".to_string());
            files.insert(
                "/usr/share/systemd/user/docker.service".to_string(),
                format!("ExecStart={ROOTLESS_WRAPPER_PATH} --host=unix://%t/docker.sock\n"),
            );

            let mut commands = HashMap::new();
            commands.insert(
                "systemctl --user show --no-pager -p LoadState -p ActiveState -p SubState -p UnitFileState -p FragmentPath -p DropInPaths docker.service".to_string(),
                CmdResult {
                    success: true,
                    code: Some(0),
                    stdout: "LoadState=loaded\nActiveState=inactive\nSubState=dead\nUnitFileState=disabled\nFragmentPath=/usr/share/systemd/user/docker.service\nDropInPaths=\n".to_string(),
                    stderr: String::new(),
                },
            );
            commands.insert(
                "systemctl --user start docker.service".to_string(),
                CmdResult {
                    success: true,
                    code: Some(0),
                    stdout: String::new(),
                    stderr: String::new(),
                },
            );
            commands.insert(
                "systemctl --user stop docker.service".to_string(),
                CmdResult {
                    success: true,
                    code: Some(0),
                    stdout: String::new(),
                    stderr: String::new(),
                },
            );

            Self {
                is_linux: true,
                is_root: false,
                uid: Some(1000),
                username: Some("alice".to_string()),
                xdg_runtime_dir: Some(PathBuf::from("/run/user/1000")),
                env_docker_host: None,
                existing_paths,
                executable_paths,
                sockets: HashSet::new(),
                binaries,
                files,
                commands,
                invoked: RefCell::new(Vec::new()),
            }
        }
    }

    impl DockerEnv for MockEnv {
        fn is_linux(&self) -> bool {
            self.is_linux
        }
        fn platform(&self) -> &'static str {
            if self.is_linux { "linux" } else { "windows" }
        }
        fn is_root(&self) -> bool {
            self.is_root
        }
        fn uid(&self) -> Option<u32> {
            self.uid
        }
        fn username(&self) -> Option<String> {
            self.username.clone()
        }
        fn xdg_runtime_dir(&self) -> Option<PathBuf> {
            self.xdg_runtime_dir.clone()
        }
        fn env_docker_host(&self) -> Option<String> {
            self.env_docker_host.clone()
        }
        fn path_exists(&self, path: &Path) -> bool {
            let key = path.to_string_lossy().replace('\\', "/");
            self.existing_paths.contains(&key)
        }
        fn is_executable(&self, path: &Path) -> bool {
            let key = path.to_string_lossy().replace('\\', "/");
            self.executable_paths.contains(&key)
        }
        fn is_socket_or_file(&self, path: &Path) -> bool {
            let key = path.to_string_lossy().replace('\\', "/");
            self.sockets.contains(&key)
        }
        fn find_binary(&self, name: &str) -> Option<PathBuf> {
            self.binaries.get(name).cloned()
        }
        fn read_file(&self, path: &Path) -> Option<String> {
            let key = path.to_string_lossy().replace('\\', "/");
            self.files.get(&key).cloned()
        }
        fn run_command(&self, program: &str, args: &[&str]) -> Result<CmdResult, String> {
            let key = format!("{program} {}", args.join(" "));
            self.invoked.borrow_mut().push(key.clone());
            self.commands
                .get(&key)
                .cloned()
                .ok_or_else(|| format!("unexpected command in mock: {key}"))
        }
    }

    #[test]
    fn parses_subid_by_username_or_uid_and_enforces_minimum() {
        let content = "# comment\nroot:100000:65536\nalice:200000:65536\n";
        let ok = parse_subid_content(content, Some("alice"), Some(1000));
        assert_eq!(ok.total_count, 65_536);

        let by_uid = parse_subid_content("1000:100000:65536\n", Some("alice"), Some(1000));
        assert_eq!(by_uid.total_count, 65_536);

        let small = parse_subid_content("alice:100000:1000\n", Some("alice"), Some(1000));
        assert_eq!(small.total_count, 1000);
        assert!(small.total_count < MIN_SUBID_COUNT);
    }

    #[test]
    fn healthy_preflight_and_start_stop_only_use_user_systemctl() {
        let env = MockEnv::healthy_linux();
        let pre = collect_preflight(&env);
        assert!(pre.ready, "expected ready preflight: {:?}", pre.checks);
        assert_eq!(pre.socket_path, "/run/user/1000/docker.sock");
        assert_eq!(pre.docker_host, "unix:///run/user/1000/docker.sock");

        let started = start_session(&env).unwrap();
        assert_eq!(started.action, "start");
        let stopped = stop_session(&env).unwrap();
        assert_eq!(stopped.action, "stop");

        let invoked = env.invoked.borrow();
        assert!(invoked.iter().any(|c| c == "systemctl --user start docker.service"));
        assert!(invoked.iter().any(|c| c == "systemctl --user stop docker.service"));
        assert!(!invoked.iter().any(|c| c.contains("enable")));
        assert!(!invoked.iter().any(|c| c.contains("context")));
    }

    #[test]
    fn refuses_start_and_stop_on_preexisting_custom_unit_override() {
        let mut env = MockEnv::healthy_linux();
        env.commands.insert(
            "systemctl --user show --no-pager -p LoadState -p ActiveState -p SubState -p UnitFileState -p FragmentPath -p DropInPaths docker.service".to_string(),
            CmdResult {
                success: true,
                code: Some(0),
                stdout: "LoadState=loaded\nActiveState=inactive\nSubState=dead\nUnitFileState=disabled\nFragmentPath=/home/alice/.config/systemd/user/docker.service\nDropInPaths=\n".to_string(),
                stderr: String::new(),
            },
        );

        let pre = collect_preflight(&env);
        assert!(!pre.ready);
        assert_eq!(pre.unit.origin, UnitOrigin::CustomOverride);

        let err_start = start_session(&env).unwrap_err();
        assert!(err_start.contains("REFUSED"));
        assert!(err_start.contains("custom unit override"));

        let err_stop = stop_session(&env).unwrap_err();
        assert!(err_stop.contains("REFUSED"));
        assert!(err_stop.contains("custom unit override"));
    }

    #[test]
    fn refuses_start_on_external_package_unit_and_dropins() {
        let mut env = MockEnv::healthy_linux();
        env.existing_paths.insert(EXTERNAL_PACKAGE_UNIT_PATH.to_string());
        env.commands.insert(
            "systemctl --user show --no-pager -p LoadState -p ActiveState -p SubState -p UnitFileState -p FragmentPath -p DropInPaths docker.service".to_string(),
            CmdResult {
                success: true,
                code: Some(0),
                stdout: format!(
                    "LoadState=loaded\nActiveState=inactive\nSubState=dead\nUnitFileState=disabled\nFragmentPath={EXTERNAL_PACKAGE_UNIT_PATH}\nDropInPaths=\n"
                ),
                stderr: String::new(),
            },
        );

        let err = start_session(&env).unwrap_err();
        assert!(err.contains("REFUSED"));
        assert!(err.contains(EXTERNAL_PACKAGE_UNIT_PATH));

        // Drop-in override on Nautical unit also refuses
        env.commands.insert(
            "systemctl --user show --no-pager -p LoadState -p ActiveState -p SubState -p UnitFileState -p FragmentPath -p DropInPaths docker.service".to_string(),
            CmdResult {
                success: true,
                code: Some(0),
                stdout: "LoadState=loaded\nActiveState=inactive\nSubState=dead\nUnitFileState=disabled\nFragmentPath=/usr/share/systemd/user/docker.service\nDropInPaths=/home/alice/.config/systemd/user/docker.service.d/override.conf\n".to_string(),
                stderr: String::new(),
            },
        );
        let err_dropin = start_session(&env).unwrap_err();
        assert!(err_dropin.contains("REFUSED"));
        assert!(err_dropin.contains("override.conf"));
    }

    #[test]
    fn refuses_root_and_missing_subuid_or_binaries() {
        let mut root_env = MockEnv::healthy_linux();
        root_env.is_root = true;
        root_env.uid = Some(0);
        assert!(start_session(&root_env).unwrap_err().contains("root"));
        assert!(stop_session(&root_env).unwrap_err().contains("root"));

        let mut missing_env = MockEnv::healthy_linux();
        missing_env.binaries.remove("slirp4netns");
        missing_env.files.insert("/etc/subuid".to_string(), "other:100000:65536\n".to_string());
        let pre = collect_preflight(&missing_env);
        assert!(!pre.ready);
        let err = start_session(&missing_env).unwrap_err();
        assert!(err.contains("slirp4netns"));
        assert!(err.contains("/etc/subuid"));
    }

    #[test]
    fn verify_confirms_rootless_security_option_via_explicit_host() {
        let mut env = MockEnv::healthy_linux();
        env.sockets.insert("/run/user/1000/docker.sock".to_string());
        env.commands.insert(
            "systemctl --user show --no-pager -p LoadState -p ActiveState -p SubState -p UnitFileState -p FragmentPath -p DropInPaths docker.service".to_string(),
            CmdResult {
                success: true,
                code: Some(0),
                stdout: "LoadState=loaded\nActiveState=active\nSubState=running\nUnitFileState=disabled\nFragmentPath=/usr/share/systemd/user/docker.service\nDropInPaths=\n".to_string(),
                stderr: String::new(),
            },
        );
        env.commands.insert(
            "docker --host unix:///run/user/1000/docker.sock info --format {{.ServerVersion}}|{{.SecurityOptions}}".to_string(),
            CmdResult {
                success: true,
                code: Some(0),
                stdout: "29.10.2|[name=seccomp,profile=builtin name=rootless name=cgroupns]\n".to_string(),
                stderr: String::new(),
            },
        );

        let ver = verify_session(&env);
        assert!(ver.verified);
        assert!(ver.rootless_confirmed);
        assert_eq!(ver.server_version.as_deref(), Some("29.10.2"));

        let text = render_verify_text(&ver);
        assert!(text.contains("PASS"));
        assert!(text.contains("export DOCKER_HOST=\"unix:///run/user/1000/docker.sock\""));

        let json_out = render_verify_json(&ver);
        assert!(json_out.contains("\"verified\": true"));
        assert!(json_out.contains("\"rootless_confirmed\": true"));
    }

    #[test]
    fn status_renders_text_and_json_with_explicit_docker_host() {
        let env = MockEnv::healthy_linux();
        let report = collect_status(&env);
        let text = render_status_text(&report);
        assert!(text.contains("export DOCKER_HOST=\"unix:///run/user/1000/docker.sock\""));
        assert!(text.contains("Disabled by default"));

        let json_out = render_status_json(&report);
        assert!(json_out.contains("\"socket_path\": \"/run/user/1000/docker.sock\""));
        assert!(json_out.contains("\"origin\": \"nautical\""));
        assert!(json_out.contains("\"preflight_ready\": true"));
    }
}
