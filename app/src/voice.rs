//! One-shot voice capture. No audio is saved to disk. The wake phrase only
//! populates a draft in the UI and never sends a request or approves an action.
use std::{
    env,
    io::{Read, Write},
    os::unix::process::CommandExt,
    path::PathBuf,
    process::{Command, Stdio},
    sync::mpsc::{self, Receiver, TryRecvError},
    thread,
    time::{Duration, Instant},
};
const RATE: u32 = 16_000;
const MODEL: &str = "/usr/share/nautical/voice/ggml-base.en.bin";
const WAKE_SECONDS: u32 = 4;
const TIMED_SECONDS: u32 = 8;
const HOLD_LIMIT: u32 = 30;
type Result<T> = std::result::Result<T, String>;

fn managed(program: &str) -> Command {
    let mut cmd = Command::new(program);
    // If the UI closes unexpectedly, stop the capturer on Linux as well.
    #[cfg(target_os = "linux")]
    {
        let owner = std::process::id();
        // SAFETY: Linux prctl only accepts integer flags here. The child performs
        // no allocations or locking after fork and before exec.
        unsafe {
            cmd.pre_exec(move || {
                if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM) == -1 {
                    return Err(std::io::Error::last_os_error());
                }
                if libc::getppid() as u32 != owner {
                    libc::_exit(1);
                }
                Ok(())
            });
        }
    }
    cmd
}

fn wav(pcm: &[u8]) -> Vec<u8> {
    let size = pcm.len() as u32;
    let mut out = Vec::with_capacity(pcm.len() + 44);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&(36 + size).to_le_bytes());
    out.extend_from_slice(b"WAVEfmt \x10\0\0\0\x01\0\x01\0");
    out.extend_from_slice(&RATE.to_le_bytes());
    out.extend_from_slice(&(2 * RATE).to_le_bytes());
    out.extend_from_slice(b"\x02\0\x10\0data");
    out.extend_from_slice(&size.to_le_bytes());
    out.extend_from_slice(pcm);
    out
}

fn audible(data: &[u8]) -> bool {
    // Suppress transcriptions generated from near-silence or a click.
    data.len() >= RATE as usize / 2
        && data
            .as_chunks::<2>()
            .0
            .iter()
            .filter(|b| i16::from_le_bytes([b[0], b[1]]).unsigned_abs() > 100)
            .take(200)
            .count()
            >= 200
}

fn capture(stop: &Receiver<bool>, max: u32, wake: bool) -> Result<Vec<u8>> {
    let mut child = managed("arecord")
        .args([
            "-q",
            "-r",
            "16000",
            "-f",
            "S16_LE",
            "-t",
            "raw",
            "-c",
            "1",
            "-d",
            &max.to_string(),
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "Microphone support needs arecord from alsa-utils.")?;
    let source = child.stdout.take().ok_or("Cannot open the audio stream.")?;
    let thread = thread::spawn(move || {
        let mut out = Vec::new();
        source
            .take(2 * max as u64 * RATE as u64)
            .read_to_end(&mut out)
            .map(|_| out)
    });
    let start = Instant::now();
    loop {
        match child.try_wait().map_err(|e| e.to_string())? {
            Some(status) if !status.success() => {
                return Err(
                    "Check your default recording device and microphone permissions.".into(),
                );
            }
            Some(_) => break,
            None => {}
        }
        let signal = stop.try_recv();
        if !matches!(signal, Err(TryRecvError::Empty))
            || start.elapsed() > Duration::from_secs(max as u64 + 2)
        {
            let _ = child.kill();
            let _ = child.wait();
            if wake || signal != Ok(true) {
                return Err("Listening stopped.".into());
            }
            break;
        }
        thread::sleep(Duration::from_millis(35));
    }
    thread
        .join()
        .map_err(|_| "Audio reader stopped.")?
        .map_err(|_| "Could not read microphone input.".into())
}

fn transcribe(pcm: &[u8]) -> Result<String> {
    if !audible(pcm) {
        return Ok(String::new());
    }
    let model = env::var_os("NAUTICAL_WHISPER_MODEL")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(MODEL));
    let model = std::fs::canonicalize(model)
        .map_err(|_| "The offline English voice pack is unavailable.")?;
    // The packaged whisper-cli requires an explicit output format for stdin.
    // Keep the child's working directory read-only if a different build treats
    // the dash as a filename instead of standard output.
    let mut cli = managed("whisper-cli")
        .current_dir("/proc/self")
        .arg("-m")
        .arg(model)
        .args([
            "-f", "-", "-l", "en", "-ng", "-nt", "-np", "-t", "4", "-otxt", "-of", "-",
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "Install whisper-cli to use local speech recognition.")?;
    let mut input = cli.stdin.take().ok_or("Cannot open the speech input.")?;
    let data = wav(pcm);
    let sender = thread::spawn(move || input.write_all(&data));
    let result = cli.wait_with_output().map_err(|e| e.to_string())?;
    if !result.status.success() || !matches!(sender.join(), Ok(Ok(_))) {
        return Err("Speech recognition failed. Check the installed English voice pack.".into());
    }
    let transcript = String::from_utf8_lossy(&result.stdout)
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    Ok(transcript)
}

fn after_wake(text: &str) -> Option<String> {
    let mut words = text.split_whitespace();
    let first = words.next()?.trim_matches(|c: char| !c.is_alphabetic());
    let second = words.next()?.trim_matches(|c: char| !c.is_alphabetic());
    if first.eq_ignore_ascii_case("hey") && second.eq_ignore_ascii_case("nautical") {
        Some(words.collect::<Vec<_>>().join(" "))
    } else {
        None
    }
}

fn run() -> Result<String> {
    let mode = env::args().nth(1).unwrap_or_default();
    if matches!(mode.as_str(), "--help" | "-h") {
        return Ok("nautical-voice listen|hold|wake\nRecords English speech locally. Send stop followed by a newline to finish. Output is only a transcript.".into());
    }
    if !matches!(mode.as_str(), "listen" | "hold" | "wake") {
        return Err("Use listen, hold or wake.".into());
    }
    let model = env::var_os("NAUTICAL_WHISPER_MODEL")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(MODEL));
    if !model.is_file() {
        return Err("The offline English voice pack is missing.".into());
    }
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut s = String::new();
        let _ = std::io::stdin().read_line(&mut s);
        let _ = tx.send(s.trim() == "stop");
    });
    if mode == "wake" {
        let start = Instant::now();
        loop {
            if start.elapsed() > Duration::from_secs(29 * 60) {
                return Err("Wake listening timed out.".into());
            }
            let line = transcribe(&capture(&rx, WAKE_SECONDS, true)?)?;
            if let Some(draft) = after_wake(&line) {
                if !draft.is_empty() {
                    return Ok(draft);
                }
                let _ = managed("espeak-ng")
                    .args(["-v", "en", "Listening."])
                    .status();
                break;
            }
        }
    }
    let max = if mode == "hold" {
        HOLD_LIMIT
    } else {
        TIMED_SECONDS
    };
    let text = transcribe(&capture(&rx, max, false)?)?;
    if text.is_empty() {
        return Err("No speech detected. Try moving closer to the microphone.".into());
    }
    Ok(text)
}

fn main() {
    match run() {
        Ok(line) => println!("{line}"),
        Err(msg) => {
            eprintln!("{msg}");
            std::process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn wave() {
        let out = wav(&[1, 2, 3, 4]);
        assert_eq!(&out[36..40], b"data");
        assert_eq!(out.len(), 48);
        assert_eq!(u32::from_le_bytes(out[24..28].try_into().unwrap()), 16000);
        assert_eq!(&out[44..], &[1, 2, 3, 4]);
        assert!(!audible(&vec![0; 48000]));
    }
    /// Requires the real offline model and tools. Never opens an input device.
    #[test]
    #[ignore = "requires whisper-cli, the English model, eSpeak NG and FFmpeg"]
    fn generated_english() {
        let mut speaker = Command::new("espeak-ng")
            .args([
                "-v",
                "en-us",
                "-s",
                "138",
                "--stdout",
                "Hey Nautical, show my disk space.",
            ])
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let pcm = Command::new("ffmpeg")
            .args([
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "wav",
                "-i",
                "-",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ])
            .stdin(speaker.stdout.take().unwrap())
            .output()
            .unwrap();
        assert!(speaker.wait().unwrap().success() && pcm.status.success());
        let text = transcribe(&pcm.stdout).unwrap();
        let draft = after_wake(&text).expect("Expected the local wake phrase");
        assert!(draft.to_lowercase().contains("disk space"));
    }
    #[test]
    fn wake_phrase() {
        assert_eq!(
            after_wake("Hey, Nautical. Is this working?").as_deref(),
            Some("Is this working?")
        );
        assert_eq!(after_wake("HEY NAUTICAL!").as_deref(), Some(""));
        assert_eq!(after_wake("It says hey Nautical."), None);
        assert_eq!(after_wake("Hey Nautically"), None);
    }
}
