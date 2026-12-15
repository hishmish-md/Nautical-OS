//! The checkers have distinct JSON and exit-code contracts. Capture only
//! complete, bounded stdout. Never pass their raw output to a GTK widget.
use super::{Issue, Kind, Report};
use crate::bridge::Stop;
use std::{
    io::{ErrorKind, Read},
    os::{
        fd::OwnedFd,
        unix::{net::UnixStream, process::CommandExt},
    },
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant},
};

const MAX_BYTES: usize = 256 * 1024;

impl Kind {
    fn args(self) -> &'static [&'static str] {
        match self {
            Self::Model => &["check", "--json"],
            Self::Hardware => &["--json"],
        }
    }

    pub fn run(self, stop: &Stop) -> Result<Report, Issue> {
        let mut cmd = Command::new(self.program());
        cmd.args(self.args())
            .current_dir("/")
            .env("PATH", "/usr/bin")
            .env("PYTHONNOUSERSITE", "1")
            .env_remove("PYTHONHOME")
            .env_remove("PYTHONPATH");
        let (exit, data) = capture(cmd, stop, Duration::from_secs(Self::SECONDS))?;
        if stop.cancelled() {
            return Err(Issue::Cancelled);
        }
        if data.is_empty() && exit != 0 {
            return Err(Issue::Failed);
        }
        self.decode(exit, &data)
    }
}

// Only signal our fresh, unreaped process group. This also stops bounded
// utility queries started by the hardware helper.
fn terminate(child: &mut Child) {
    if let Ok(pid) = libc::pid_t::try_from(child.id())
        && pid > 1
    {
        // SAFETY: process_group(0) made this child the group leader. It has
        // not yet been reaped, so its PID cannot have been reused.
        unsafe { libc::kill(-pid, libc::SIGKILL) };
    }
    let _ = child.kill();
    let _ = child.wait();
}

pub(super) fn capture(
    mut command: Command,
    stop: &Stop,
    limit: Duration,
) -> Result<(i32, Vec<u8>), Issue> {
    if stop.cancelled() {
        return Err(Issue::Cancelled);
    }
    let start = Instant::now();
    // A nonblocking reader keeps one deadline for process exit and output,
    // even if a helper stalls with a partial report or leaves an open pipe.
    let (mut input, writer) = UnixStream::pair().map_err(|_| Issue::Failed)?;
    input.set_nonblocking(true).map_err(|_| Issue::Failed)?;
    let mut child = command
        .process_group(0)
        .stdin(Stdio::null())
        .stdout(Stdio::from(OwnedFd::from(writer)))
        .stderr(Stdio::null())
        .spawn()
        .map_err(|error| match error.kind() {
            ErrorKind::NotFound | ErrorKind::PermissionDenied => Issue::Unavailable,
            _ => Issue::Failed,
        })?;
    drop(command);
    let mut data = Vec::new();
    loop {
        let elapsed = start.elapsed();
        if stop.cancelled() || elapsed >= limit {
            terminate(&mut child);
            return Err(if stop.cancelled() {
                Issue::Cancelled
            } else {
                Issue::Timeout
            });
        }
        let exit = child.try_wait().map_err(|_| Issue::Failed)?;
        let remaining = MAX_BYTES + 1 - data.len();
        let read = (&mut input).take(remaining as u64).read_to_end(&mut data);
        let eof = read.is_ok();
        if data.len() > MAX_BYTES || read.is_err_and(|e| e.kind() != ErrorKind::WouldBlock) {
            if exit.is_none() {
                terminate(&mut child);
            }
            return Err(Issue::Invalid);
        }
        if let Some(status) = exit {
            let code = status.code().ok_or(Issue::Failed)?;
            return if eof {
                Ok((code, data))
            } else {
                Err(Issue::Invalid)
            };
        }
        thread::sleep(Duration::from_millis(35).min(limit.saturating_sub(start.elapsed())));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fixed_commands_only() {
        assert_eq!(Kind::Model.program(), "/usr/bin/nautical-model");
        assert_eq!(Kind::Model.args(), ["check", "--json"]);
        assert_eq!(Kind::Hardware.program(), "/usr/bin/nautical-hardware-check");
        assert_eq!(Kind::Hardware.args(), ["--json"]);
    }

    #[test]
    fn absent_and_cancelled() {
        let stop = Stop::default();
        let command = || Command::new("/nonexistent/nautical-check-fixture");
        assert_eq!(
            capture(command(), &stop, Duration::from_secs(1)),
            Err(Issue::Unavailable)
        );
        stop.cancel();
        assert_eq!(
            capture(command(), &stop, Duration::from_secs(1)),
            Err(Issue::Cancelled)
        );
    }

    #[test]
    fn synthetic_workers_have_a_deadline_and_can_be_cancelled() {
        let sleepy = || {
            let mut cmd = Command::new("/usr/bin/sleep");
            cmd.arg("10");
            cmd
        };
        let start = Instant::now();
        let stop = Stop::default();
        assert_eq!(
            capture(sleepy(), &stop, Duration::from_millis(80)),
            Err(Issue::Timeout)
        );
        let copy = stop.clone();
        let cancel = thread::spawn(move || {
            thread::sleep(Duration::from_millis(50));
            copy.cancel();
        });
        assert_eq!(
            capture(sleepy(), &stop, Duration::from_secs(5)),
            Err(Issue::Cancelled)
        );
        cancel.join().unwrap();
        assert!(start.elapsed() < Duration::from_secs(3));
    }

    #[test]
    fn bounded_raw_bytes_and_exit_code() {
        let mut command = Command::new("/usr/bin/printf");
        command.arg(r"ok\000ok");
        let result = capture(command, &Stop::default(), Duration::from_secs(2));
        assert_eq!(result.unwrap(), (0, b"ok\0ok".to_vec()));
        let oversized = tempfile::NamedTempFile::new().unwrap();
        oversized.as_file().set_len(MAX_BYTES as u64 + 1).unwrap();
        let mut large = Command::new("/usr/bin/cat");
        large.arg(oversized.path());
        assert_eq!(
            capture(large, &Stop::default(), Duration::from_secs(2)),
            Err(Issue::Invalid)
        );
    }
}
