//! Restricted transport for fixed-program Linux collectors.
//! No shell or user-controlled executable path is accepted.
use crate::config::{limit, sanitize};
use anyhow::{Context, Result, bail, ensure};
use std::{
    fs,
    io::{self, Read},
    process::{Command, Stdio},
    thread,
};

#[derive(Debug)]
pub struct Output {
    pub code: i32,
    pub out: String,
    pub err: String,
    pub truncated: bool,
}
impl Output {
    pub fn success(self) -> Result<String> {
        ensure!(
            self.code == 0,
            "{}",
            if self.err.trim().is_empty() {
                format!("Command exited with status {}", self.code)
            } else {
                limit(&sanitize(self.err.trim()), 240)
            }
        );
        ensure!(!self.truncated, "Output exceeded the size limit");
        Ok(self.out)
    }
}
pub trait Host {
    fn run(&self, exe: &str, args: &[&str], seconds: u32, cap: usize) -> Result<Output>;
    fn file(&self, path: &str) -> Result<String>;
    fn uid(&self) -> u32;
    fn rootless_socket(&self) -> Result<String>;
    fn cmd(&self, exe: &str, args: &[&str]) -> Result<Output> {
        self.run(exe, args, 4, 65536)
    }
    fn get(&self, exe: &str, args: &[&str]) -> Result<String> {
        self.cmd(exe, args)?.success()
    }
}
pub struct Linux;

#[cfg(unix)]
pub fn euid() -> u32 {
    // SAFETY: the kernel reads the effective identity without side effects.
    unsafe { libc::geteuid() }
}
#[cfg(not(unix))]
pub fn euid() -> u32 {
    u32::MAX
}

fn capture(mut pipe: impl Read, cap: usize) -> Result<(String, bool)> {
    let mut buf = Vec::new();
    (&mut pipe).take(cap as u64 + 1).read_to_end(&mut buf)?;
    let over = buf.len() > cap;
    if over {
        buf.truncate(cap);
        io::copy(&mut pipe, &mut io::sink())?;
    }
    Ok((String::from_utf8_lossy(&buf).trim_end().to_owned(), over))
}

impl Host for Linux {
    fn uid(&self) -> u32 {
        euid()
    }
    fn file(&self, path: &str) -> Result<String> {
        let mut f = fs::File::open(path).with_context(|| format!("{path} unavailable"))?;
        let mut s = String::new();
        Read::by_ref(&mut f).take(65536).read_to_string(&mut s)?;
        Ok(s.trim_end().to_owned())
    }

    fn rootless_socket(&self) -> Result<String> {
        #[cfg(unix)]
        {
            use std::os::unix::fs::{FileTypeExt, MetadataExt};
            let uid = self.uid();
            ensure!(
                uid != 0,
                "Container access requires an unprivileged account"
            );
            let path = format!("/run/user/{uid}/docker.sock");
            let md = fs::symlink_metadata(&path)
                .context("No rootless Docker socket is available for this user")?;
            ensure!(
                md.file_type().is_socket() && md.uid() == uid,
                "Rootless socket ownership check failed"
            );
            Ok(format!("unix://{path}"))
        }
        #[cfg(not(unix))]
        bail!("Linux user socket unavailable")
    }

    fn run(&self, exe: &str, args: &[&str], seconds: u32, cap: usize) -> Result<Output> {
        ensure!(cfg!(target_os = "linux"), "Requires Linux");
        ensure!(
            matches!(
                exe,
                "systemctl"
                    | "journalctl"
                    | "pacman"
                    | "df"
                    | "nvidia-smi"
                    | "lspci"
                    | "hyprctl"
                    | "docker"
                    | "systemd-analyze"
                    | "curl"
                    | "vercmp"
                    | "uname"
                    | "findmnt"
            ),
            "Executable outside the collector set"
        );
        let runtime_dir = format!("/run/user/{}", self.uid());
        let mut cmd = Command::new("/usr/bin/timeout");
        cmd.arg("--kill-after=2s")
            .arg(format!("{seconds}s"))
            .arg(format!("/usr/bin/{exe}"))
            .args(args)
            .env_clear()
            .env("PATH", "/usr/bin")
            .env("LC_ALL", "C")
            .env("HOME", "/nonexistent")
            .env("PAGER", "cat")
            .env("SYSTEMD_COLORS", "0")
            .env("SYSTEMD_PAGER", "cat")
            .env("XDG_RUNTIME_DIR", &runtime_dir)
            .env(
                "DBUS_SESSION_BUS_ADDRESS",
                format!("unix:path={runtime_dir}/bus"),
            )
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if exe == "hyprctl" {
            for k in ["HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY"] {
                if let Ok(v) = std::env::var(k)
                    && v.len() <= 160
                    && v.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
                {
                    cmd.env(k, v);
                }
            }
        }
        let mut child = cmd
            .spawn()
            .with_context(|| format!("Cannot launch bounded {exe} collector"))?;
        let stdout = child.stdout.take().context("Missing collector output")?;
        let stderr = child.stderr.take().context("Missing diagnostic output")?;
        let thread = thread::spawn(move || capture(stderr, cap.min(65536)));
        let data = capture(stdout, cap);
        let status = child.wait()?;
        let errors = thread
            .join()
            .map_err(|_| anyhow::anyhow!("Diagnostic reader failed"))?;
        let code = status.code().unwrap_or(-1);
        match code {
            124 | 137 => bail!("{exe} timed out after {seconds}s"),
            126 | 127 => bail!("{exe} is unavailable on this installation"),
            _ => {}
        }
        let (out, trunc1) = data?;
        let (err, trunc2) = errors?;
        Ok(Output {
            code,
            out,
            err,
            truncated: trunc1 || trunc2,
        })
    }
}

#[cfg(test)]
pub mod fixture {
    use super::*;
    use std::cell::RefCell;
    use std::collections::BTreeMap;
    #[derive(Default)]
    pub struct Fake {
        pub files: BTreeMap<String, String>,
        pub calls: RefCell<Vec<String>>,
        pub outputs: BTreeMap<String, (i32, String, String)>,
    }
    impl Fake {
        pub fn with(mut self, key: &str, out: &str) -> Self {
            self.outputs
                .insert(key.into(), (0, out.into(), String::new()));
            self
        }
        pub fn file_with(mut self, path: &str, out: &str) -> Self {
            self.files.insert(path.into(), out.into());
            self
        }
    }
    impl Host for Fake {
        fn run(&self, program: &str, args: &[&str], _: u32, _: usize) -> Result<Output> {
            let key = format!("{program} {}", args.join(" "));
            self.calls.borrow_mut().push(key.clone());
            let (code, out, err) = self
                .outputs
                .get(&key)
                .or_else(|| self.outputs.get(program))
                .with_context(|| format!("No fixture for {key}"))?;
            Ok(Output {
                code: *code,
                out: out.clone(),
                err: err.clone(),
                truncated: false,
            })
        }
        fn uid(&self) -> u32 {
            1000
        }
        fn file(&self, p: &str) -> Result<String> {
            self.files.get(p).cloned().context("Missing fixture")
        }
        fn rootless_socket(&self) -> Result<String> {
            Ok("unix:///run/user/1000/docker.sock".into())
        }
    }
}
