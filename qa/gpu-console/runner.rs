use crate::display::guard_display_text;
use crate::protocol::AllowedCommand;
use std::io::{self, ErrorKind, Read, Write};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

pub const MAX_CAPTURE_BYTES: usize = 65_536;
pub const MAX_DISPLAY_BYTES: usize = 32_768;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RunOutput {
    pub stdout: String,
    pub stderr: String,
    pub truncated: bool,
    pub exit_code: Option<i32>,
    pub success: bool,
    pub elapsed: Duration,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RunError {
    NotFound { bin: &'static str },
    PermissionDenied { bin: &'static str },
    Io { bin: &'static str, detail: String },
}

impl RunError {
    pub fn message(&self) -> String {
        match self {
            Self::NotFound { bin } => {
                format!("Required helper {bin} was not found in this environment.")
            }
            Self::PermissionDenied { bin } => {
                format!("Permission was denied when starting {bin}.")
            }
            Self::Io { bin, detail } => {
                format!("Could not run {bin}. {detail}")
            }
        }
    }
}

pub trait Executor {
    fn execute(
        &mut self,
        cmd: AllowedCommand,
        stdin_payload: Option<&[u8]>,
    ) -> Result<RunOutput, RunError>;
}

pub struct ProcessExecutor;

impl Executor for ProcessExecutor {
    fn execute(
        &mut self,
        cmd: AllowedCommand,
        stdin_payload: Option<&[u8]>,
    ) -> Result<RunOutput, RunError> {
        run_allowed(cmd, stdin_payload)
    }
}

pub fn run_allowed(
    cmd: AllowedCommand,
    stdin_payload: Option<&[u8]>,
) -> Result<RunOutput, RunError> {
    let (bin, args) = cmd.spec();
    let started = Instant::now();

    let mut command = Command::new(bin);
    command
        .args(args)
        .stdin(if stdin_payload.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    let mut child = command.spawn().map_err(|err| map_io_error(bin, err))?;
    let mut child_stdin = child.stdin.take();
    let child_stdout = child.stdout.take();
    let child_stderr = child.stderr.take();

    let (raw_out, out_capped, raw_err, err_capped) = thread::scope(|scope| {
        let writer = stdin_payload.map(|payload| {
            let mut pipe = child_stdin.take();
            scope.spawn(move || {
                if let Some(ref mut stdin) = pipe {
                    let _ = stdin.write_all(payload);
                    let _ = stdin.flush();
                }
                drop(pipe);
            })
        });

        let out_handle = scope.spawn(move || read_bounded_pipe(child_stdout, MAX_CAPTURE_BYTES));
        let err_handle = scope.spawn(move || read_bounded_pipe(child_stderr, MAX_CAPTURE_BYTES));

        if let Some(handle) = writer {
            let _ = handle.join();
        }
        let (out_bytes, out_truncated) = out_handle.join().unwrap_or_default();
        let (err_bytes, err_truncated) = err_handle.join().unwrap_or_default();
        (out_bytes, out_truncated, err_bytes, err_truncated)
    });

    let status = child.wait().map_err(|err| map_io_error(bin, err))?;
    let elapsed = started.elapsed();

    let out_lossy = String::from_utf8_lossy(&raw_out);
    let err_lossy = String::from_utf8_lossy(&raw_err);
    let (stdout, out_display_trunc) = guard_display_text(&out_lossy, MAX_DISPLAY_BYTES);
    let (stderr, err_display_trunc) = guard_display_text(&err_lossy, MAX_DISPLAY_BYTES);

    Ok(RunOutput {
        stdout,
        stderr,
        truncated: out_capped || err_capped || out_display_trunc || err_display_trunc,
        exit_code: status.code(),
        success: status.success(),
        elapsed,
    })
}

fn read_bounded_pipe<R: Read>(pipe: Option<R>, limit: usize) -> (Vec<u8>, bool) {
    let Some(mut reader) = pipe else {
        return (Vec::new(), false);
    };
    let mut buf = Vec::new();
    let mut bounded = (&mut reader).take((limit + 1) as u64);
    let _ = bounded.read_to_end(&mut buf);
    let truncated = if buf.len() > limit {
        buf.truncate(limit);
        let _ = io::copy(&mut reader, &mut io::sink());
        true
    } else {
        false
    };
    (buf, truncated)
}

fn map_io_error(bin: &'static str, err: io::Error) -> RunError {
    match err.kind() {
        ErrorKind::NotFound => RunError::NotFound { bin },
        ErrorKind::PermissionDenied => RunError::PermissionDenied { bin },
        _ => RunError::Io {
            bin,
            detail: err.to_string(),
        },
    }
}
