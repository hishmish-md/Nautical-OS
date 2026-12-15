mod display;
mod protocol;
mod runner;

use display::{Style, format_duration};
use protocol::{
    AllowedCommand, InputAction, MAX_QUERY_BYTES, SessionHistory, SlashCommand, encode_ask_request,
    parse_input,
};
use runner::{Executor, ProcessExecutor, RunOutput};
use std::env;
use std::io::{self, BufRead, IsTerminal, Write};
use std::process::ExitCode;

const MAX_INPUT_LINE_BYTES: usize = MAX_QUERY_BYTES + 256;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Mode {
    Light,
    Full,
}

impl Mode {
    fn label(self) -> &'static str {
        match self {
            Self::Light => "Light",
            Self::Full => "Full",
        }
    }

    fn prompt_name(self) -> &'static str {
        match self {
            Self::Light => "light",
            Self::Full => "full",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum CliAction {
    Run(Mode),
    Help,
    UsageError,
}

fn parse_cli_args<I, S>(args: I) -> CliAction
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    let items: Vec<String> = args.into_iter().map(|s| s.as_ref().to_owned()).collect();
    match items.as_slice() {
        [flag] if flag == "-h" || flag == "--help" => CliAction::Help,
        [mode] if mode == "light" => CliAction::Run(Mode::Light),
        [mode] if mode == "full" => CliAction::Run(Mode::Full),
        _ => CliAction::UsageError,
    }
}

enum LineRead {
    Eof,
    Line(String),
    TooLong,
}

fn read_bounded_line<R: BufRead>(reader: &mut R, max_bytes: usize) -> io::Result<LineRead> {
    let mut raw = Vec::new();
    let mut overflow = false;

    loop {
        let available = reader.fill_buf()?;
        if available.is_empty() {
            if raw.is_empty() && !overflow {
                return Ok(LineRead::Eof);
            }
            break;
        }
        let newline_pos = available.iter().position(|&b| b == b'\n');
        let chunk = match newline_pos {
            Some(pos) => &available[..=pos],
            None => available,
        };
        if !overflow {
            if raw.len() + chunk.len() <= max_bytes {
                raw.extend_from_slice(chunk);
            } else {
                overflow = true;
                raw.clear();
            }
        }
        let consumed = chunk.len();
        reader.consume(consumed);
        if newline_pos.is_some() {
            break;
        }
    }

    if overflow {
        Ok(LineRead::TooLong)
    } else {
        Ok(LineRead::Line(String::from_utf8_lossy(&raw).into_owned()))
    }
}

fn usage_text() -> &'static str {
    "\
Usage
  /lab/console light
  /lab/console full

Start this console after the launcher prepares the matching local model in an isolated environment."
}

fn welcome_lines(mode: Mode, style: Style) -> String {
    let header = style.accent(&format!("Nautical GPU Console  ·  {}", mode.label()));
    let rule = style.dim("------------------------------------------------------------");
    let limits_title = style.bold("Local session");
    let tips_title = style.bold("Commands");
    format!(
        "{header}\n\
{rule}\n\
{limits_title}\n\
  This chat uses your GPU. Readings describe the isolated Linux session.\n\
  It can read local manuals and system information. It cannot make admin changes,\n\
  control a VM, access Windows folders or reach the internet.\n\
  Verify advice before acting. Keep secrets out of prompts and scrollback.\n\
  Use /quit to release the GPU and discard this session.\n\
\n\
{tips_title}\n\
  Type a question or use /help, /examples, /status, /check, /quick, /clear, or /quit.\n"
    )
}

fn help_text(style: Style) -> String {
    let title = style.bold("Available commands");
    let note = style.dim("All other slash commands are rejected locally and never forwarded.");
    format!(
        "{title}\n\
  /help       Show this command reference and console limits\n\
  /examples   Show sample read-only questions to try\n\
  /status     Run /lab/nautical-model status\n\
  /check      Run /lab/nautical-model check\n\
  /quick      Run /lab/nautical diagnose --quick\n\
  /clear      Clear in-memory conversation history for this session\n\
  /quit       Exit the console cleanly (/exit also works)\n\
\n\
{note}\n"
    )
}

fn examples_text(style: Style) -> String {
    let title = style.bold("Suggested questions");
    let hint = style.dim("Copy or type any question below to test the assistant.");
    format!(
        "{title}\n\
  1. What is the difference between a hard link and a symbolic link in Linux?\n\
  2. What is a Linux process group? Give a short example.\n\
  3. Which package owns /usr/bin/pacman?\n\
  4. What does pacman -Qi show according to the installed manual?\n\
  5. Explain what the tar -x and -f flags do using local documentation.\n\
  6. How much RAM is available right now?\n\
\n\
{hint}\n"
    )
}

fn print_progress(stderr: &mut dyn Write, style: Style, interactive: bool, label: &str) {
    if !interactive {
        return;
    }
    let msg = style.dim(&format!("{label}..."));
    if style.enabled {
        let _ = write!(stderr, "\r{msg}");
    } else {
        let _ = writeln!(stderr, "{msg}");
    }
    let _ = stderr.flush();
}

fn clear_progress(stderr: &mut dyn Write, style: Style, interactive: bool) {
    if interactive && style.enabled {
        let _ = write!(stderr, "\r\x1b[2K");
        let _ = stderr.flush();
    }
}

fn render_output(
    out: &mut dyn Write,
    style: Style,
    cmd: AllowedCommand,
    result: &RunOutput,
    interactive: bool,
) -> io::Result<()> {
    let elapsed = format_duration(result.elapsed);
    let body = if result.success {
        result.stdout.trim()
    } else if !result.stderr.trim().is_empty() {
        result.stderr.trim()
    } else {
        result.stdout.trim()
    };

    if interactive {
        let status_tag = if result.success {
            style.ok(cmd.label())
        } else {
            let code_note = match result.exit_code {
                Some(code) => format!("{} failed (exit {code})", cmd.label()),
                None => format!("{} terminated by signal", cmd.label()),
            };
            style.err(&code_note)
        };
        let timing = style.dim(&format!("({elapsed})"));
        writeln!(out, "\n{status_tag} {timing}")?;
    } else if !result.success {
        let code_note = match result.exit_code {
            Some(code) => format!("{} failed (exit {code}, {elapsed})", cmd.label()),
            None => format!("{} terminated by signal ({elapsed})", cmd.label()),
        };
        writeln!(out, "{code_note}")?;
    }

    if body.is_empty() {
        if result.success {
            writeln!(out, "{}", style.dim("No output returned."))?;
        } else {
            writeln!(out, "{}", style.err("No error details were returned."))?;
        }
    } else {
        writeln!(out, "{body}")?;
    }

    if result.success && !result.stderr.trim().is_empty() {
        writeln!(out, "{}", style.warn(result.stderr.trim()))?;
    }
    if result.truncated {
        writeln!(
            out,
            "{}",
            style.warn("Output was shortened to stay within the console display limit.")
        )?;
    }
    if !interactive && result.success {
        writeln!(out, "{}", style.dim(&format!("[{} {elapsed}]", cmd.label())))?;
    }
    out.flush()
}

fn run_session<R, W, E, X>(
    mode: Mode,
    interactive: bool,
    out_style: Style,
    err_style: Style,
    reader: &mut R,
    stdout: &mut W,
    stderr: &mut E,
    executor: &mut X,
) -> io::Result<ExitCode>
where
    R: BufRead,
    W: Write,
    E: Write,
    X: Executor,
{
    let mut history = SessionHistory::new();
    let mut had_failure = false;

    if interactive {
        write!(stdout, "{}", welcome_lines(mode, out_style))?;
        stdout.flush()?;
    }

    loop {
        if interactive {
            let prompt = out_style.accent(&format!("{} > ", mode.prompt_name()));
            write!(stdout, "\n{prompt}")?;
            stdout.flush()?;
        }

        let line = match read_bounded_line(reader, MAX_INPUT_LINE_BYTES)? {
            LineRead::Eof => {
                if interactive {
                    writeln!(
                        stdout,
                        "\n{}",
                        out_style.dim(
                            "Closing console. The launcher will stop the model and remove the temporary home."
                        )
                    )?;
                }
                break;
            }
            LineRead::TooLong => {
                had_failure = true;
                let msg = format!(
                    "Input line exceeded the {MAX_QUERY_BYTES} byte limit and was not sent."
                );
                writeln!(stderr, "{}", err_style.err(&msg))?;
                stderr.flush()?;
                continue;
            }
            LineRead::Line(text) => text,
        };

        match parse_input(&line) {
            InputAction::Empty => continue,
            InputAction::Slash(SlashCommand::Quit) => {
                if interactive {
                    writeln!(
                        stdout,
                        "{}",
                        out_style.dim(
                            "Closing console. The launcher will stop the model and remove the temporary home."
                        )
                    )?;
                }
                break;
            }
            InputAction::Slash(SlashCommand::Help) => {
                write!(stdout, "{}", help_text(out_style))?;
                stdout.flush()?;
            }
            InputAction::Slash(SlashCommand::Examples) => {
                write!(stdout, "{}", examples_text(out_style))?;
                stdout.flush()?;
            }
            InputAction::Slash(SlashCommand::Clear) => {
                let cleared = history.turns();
                history.clear();
                let msg = if cleared == 0 {
                    "Session history is already empty.".to_owned()
                } else {
                    format!("Cleared {cleared} turn(s) of in-memory session history.")
                };
                writeln!(stdout, "{}", out_style.ok(&msg))?;
                stdout.flush()?;
            }
            InputAction::Slash(SlashCommand::Status) => {
                had_failure |= !run_fixed_command(
                    AllowedCommand::ModelStatus,
                    None,
                    interactive,
                    out_style,
                    err_style,
                    stdout,
                    stderr,
                    executor,
                )?;
            }
            InputAction::Slash(SlashCommand::Check) => {
                had_failure |= !run_fixed_command(
                    AllowedCommand::ModelCheck,
                    None,
                    interactive,
                    out_style,
                    err_style,
                    stdout,
                    stderr,
                    executor,
                )?;
            }
            InputAction::Slash(SlashCommand::Quick) => {
                had_failure |= !run_fixed_command(
                    AllowedCommand::QuickDiagnose,
                    None,
                    interactive,
                    out_style,
                    err_style,
                    stdout,
                    stderr,
                    executor,
                )?;
            }
            InputAction::SlashArgsRejected { command } => {
                had_failure = true;
                let msg = format!(
                    "{command} does not accept arguments in this console. Nothing was run. Type /help for supported commands."
                );
                writeln!(stderr, "{}", err_style.warn(&msg))?;
                stderr.flush()?;
            }
            InputAction::UnsupportedSlash { command } => {
                had_failure = true;
                let msg = format!(
                    "{command} is not supported in this read-only console. Nothing was forwarded or run. Type /help for supported commands."
                );
                writeln!(stderr, "{}", err_style.warn(&msg))?;
                stderr.flush()?;
            }
            InputAction::Question(query) => {
                let payload = match encode_ask_request(&query, history.as_slice()) {
                    Ok(json) => json,
                    Err(err) => {
                        had_failure = true;
                        writeln!(stderr, "{}", err_style.err(&err.message()))?;
                        stderr.flush()?;
                        continue;
                    }
                };
                print_progress(stderr, err_style, interactive, "Waiting for assistant");
                let exec_result = executor.execute(AllowedCommand::Ask, Some(payload.as_bytes()));
                clear_progress(stderr, err_style, interactive);

                match exec_result {
                    Ok(output) => {
                        render_output(stdout, out_style, AllowedCommand::Ask, &output, interactive)?;
                        if output.success {
                            history.push_turn(&query, &output.stdout);
                        } else {
                            had_failure = true;
                        }
                    }
                    Err(err) => {
                        had_failure = true;
                        writeln!(stderr, "{}", err_style.err(&err.message()))?;
                        stderr.flush()?;
                    }
                }
            }
        }
    }

    if !interactive && had_failure {
        Ok(ExitCode::FAILURE)
    } else {
        Ok(ExitCode::SUCCESS)
    }
}

#[allow(clippy::too_many_arguments)]
fn run_fixed_command<W, E, X>(
    cmd: AllowedCommand,
    stdin_payload: Option<&[u8]>,
    interactive: bool,
    out_style: Style,
    err_style: Style,
    stdout: &mut W,
    stderr: &mut E,
    executor: &mut X,
) -> io::Result<bool>
where
    W: Write,
    E: Write,
    X: Executor,
{
    print_progress(stderr, err_style, interactive, cmd.label());
    let exec_result = executor.execute(cmd, stdin_payload);
    clear_progress(stderr, err_style, interactive);

    match exec_result {
        Ok(output) => {
            render_output(stdout, out_style, cmd, &output, interactive)?;
            Ok(output.success)
        }
        Err(err) => {
            writeln!(stderr, "{}", err_style.err(&err.message()))?;
            stderr.flush()?;
            Ok(false)
        }
    }
}

fn main() -> ExitCode {
    let mode = match parse_cli_args(env::args().skip(1)) {
        CliAction::Run(mode) => mode,
        CliAction::Help => {
            println!("{}", usage_text());
            return ExitCode::SUCCESS;
        }
        CliAction::UsageError => {
            eprintln!("{}", usage_text());
            return ExitCode::from(2);
        }
    };

    let interactive = io::stdin().is_terminal();
    let out_style = Style::stdout();
    let err_style = Style::stderr();
    let stdin = io::stdin();
    let stdout = io::stdout();
    let stderr = io::stderr();
    let mut reader = stdin.lock();
    let mut out_lock = stdout.lock();
    let mut err_lock = stderr.lock();
    let mut executor = ProcessExecutor;

    match run_session(
        mode,
        interactive,
        out_style,
        err_style,
        &mut reader,
        &mut out_lock,
        &mut err_lock,
        &mut executor,
    ) {
        Ok(code) => code,
        Err(err) => {
            eprintln!("Console stopped due to an input or output error. {err}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use display::{guard_display_text, sanitize_terminal_text};
    use protocol::{
        MAX_HISTORY_ENTRY_BYTES, MAX_HISTORY_TURNS, MAX_REQUEST_JSON_BYTES, MODEL_BIN,
        NAUTICAL_BIN, Message, RequestError, Role, encode_ask_request_with_limit,
    };
    use runner::RunError;
    use std::ffi::OsStr;
    use std::io::Cursor;
    use std::time::Duration;

    struct MockCall {
        cmd: AllowedCommand,
        stdin: Option<String>,
    }

    struct MockExecutor {
        calls: Vec<MockCall>,
        responses: Vec<Result<RunOutput, RunError>>,
    }

    impl MockExecutor {
        fn new(responses: Vec<Result<RunOutput, RunError>>) -> Self {
            Self {
                calls: Vec::new(),
                responses,
            }
        }
    }

    impl Executor for MockExecutor {
        fn execute(
            &mut self,
            cmd: AllowedCommand,
            stdin_payload: Option<&[u8]>,
        ) -> Result<RunOutput, RunError> {
            self.calls.push(MockCall {
                cmd,
                stdin: stdin_payload.map(|b| String::from_utf8_lossy(b).into_owned()),
            });
            if self.responses.is_empty() {
                Ok(ok_output("ok"))
            } else {
                self.responses.remove(0)
            }
        }
    }

    fn ok_output(stdout: &str) -> RunOutput {
        RunOutput {
            stdout: stdout.to_owned(),
            stderr: String::new(),
            truncated: false,
            exit_code: Some(0),
            success: true,
            elapsed: Duration::from_millis(120),
        }
    }

    #[test]
    fn cli_mode_parsing_accepts_only_light_full_and_help() {
        assert_eq!(parse_cli_args(["light"]), CliAction::Run(Mode::Light));
        assert_eq!(parse_cli_args(["full"]), CliAction::Run(Mode::Full));
        assert_eq!(parse_cli_args(["--help"]), CliAction::Help);
        assert_eq!(parse_cli_args(["-h"]), CliAction::Help);
        assert_eq!(parse_cli_args::<[&str; 0], _>([]), CliAction::UsageError);
        assert_eq!(parse_cli_args(["custom"]), CliAction::UsageError);
        assert_eq!(parse_cli_args(["light", "extra"]), CliAction::UsageError);
        assert_eq!(parse_cli_args(["LIGHT"]), CliAction::UsageError);
    }

    #[test]
    fn command_whitelist_allows_only_two_fixed_binaries_and_read_only_subcommands() {
        for cmd in AllowedCommand::ALL {
            let (bin, args) = cmd.spec();
            assert!(
                bin == NAUTICAL_BIN || bin == MODEL_BIN,
                "unexpected binary {bin}"
            );
            assert!(bin.starts_with('/'));
            assert!(!args.is_empty());
            for forbidden in [
                "plan", "approve", "cancel", "start", "stop", "import", "forget", "config",
                "memory", "--save", "sh", "bash",
            ] {
                assert!(!args.contains(&forbidden), "forbidden arg {forbidden}");
            }
        }
        assert_eq!(
            AllowedCommand::Ask.spec(),
            ("/lab/nautical", &["ask", "--request-stdin"][..])
        );
        assert_eq!(
            AllowedCommand::QuickDiagnose.spec(),
            ("/lab/nautical", &["diagnose", "--quick"][..])
        );
        assert_eq!(
            AllowedCommand::ModelCheck.spec(),
            ("/lab/nautical-model", &["check"][..])
        );
        assert_eq!(
            AllowedCommand::ModelStatus.spec(),
            ("/lab/nautical-model", &["status"][..])
        );
    }

    #[test]
    fn json_encoder_escapes_special_characters_and_matches_schema() {
        let history = vec![
            Message {
                role: Role::User,
                content: "Line 1\n\"quoted\" \\ path".to_owned(),
            },
            Message {
                role: Role::Assistant,
                content: "Tab\tand\x07bell".to_owned(),
            },
        ];
        let encoded = encode_ask_request("What is \"pacman\"?", &history).unwrap();
        assert_eq!(
            encoded,
            "{\"query\":\"What is \\\"pacman\\\"?\",\"history\":[{\"role\":\"user\",\"content\":\"Line 1\\n\\\"quoted\\\" \\\\ path\"},{\"role\":\"assistant\",\"content\":\"Tab\\tand\\u0007bell\"}]}"
        );
        assert!(encoded.len() <= MAX_REQUEST_JSON_BYTES);
    }

    #[test]
    fn request_bounds_reject_empty_or_oversized_and_trim_history_to_fit() {
        assert_eq!(
            encode_ask_request("   \n\t ", &[]),
            Err(RequestError::EmptyQuery)
        );
        let too_big = "a".repeat(MAX_QUERY_BYTES + 1);
        assert_eq!(
            encode_ask_request(&too_big, &[]),
            Err(RequestError::QueryTooLarge {
                actual: MAX_QUERY_BYTES + 1,
                max: MAX_QUERY_BYTES,
            })
        );

        let history = vec![
            Message {
                role: Role::User,
                content: "first user turn with extra padding".to_owned(),
            },
            Message {
                role: Role::Assistant,
                content: "first assistant turn with extra padding".to_owned(),
            },
            Message {
                role: Role::User,
                content: "second".to_owned(),
            },
            Message {
                role: Role::Assistant,
                content: "reply".to_owned(),
            },
        ];
        let tight = encode_ask_request_with_limit("hi", &history, 130).unwrap();
        assert!(!tight.contains("first user turn"));
        assert!(tight.contains("second"));
        assert!(tight.len() <= 130);

        assert_eq!(
            encode_ask_request_with_limit("hello world", &[], 10),
            Err(RequestError::PayloadTooLarge { max: 10 })
        );
    }

    #[test]
    fn history_trims_oldest_turns_and_bounds_entry_size() {
        let mut history = SessionHistory::new();
        let long_q = "q".repeat(MAX_HISTORY_ENTRY_BYTES + 200);
        let long_a = format!("\x1b[31m{}\x1b[0m", "a".repeat(MAX_HISTORY_ENTRY_BYTES + 200));
        history.push_turn(&long_q, &long_a);
        assert_eq!(history.turns(), 1);
        assert!(history.as_slice()[0].content.len() <= MAX_HISTORY_ENTRY_BYTES);
        assert!(history.as_slice()[1].content.len() <= MAX_HISTORY_ENTRY_BYTES);
        assert!(!history.as_slice()[1].content.contains('\x1b'));

        for i in 1..=(MAX_HISTORY_TURNS + 2) {
            history.push_turn(&format!("q{i}"), &format!("a{i}"));
        }
        assert_eq!(history.turns(), MAX_HISTORY_TURNS);
        assert_eq!(history.as_slice()[0].content, "q3");
        assert_eq!(history.as_slice()[1].content, "a3");

        history.clear();
        assert_eq!(history.turns(), 0);
        assert!(history.as_slice().is_empty());
    }

    #[test]
    fn display_sanitizer_drops_ansi_osc_bidi_and_guards_length() {
        let dirty = "\x1b[31mred\x1b[0m \x1b]0;evil title\x07ok\u{202E}spoof\r\nnext\x00line\tkeep\r";
        let clean = sanitize_terminal_text(dirty);
        assert_eq!(clean, "red okspoof\nnextline\tkeep");

        let (clipped, truncated) = guard_display_text("hello world", 5);
        assert_eq!(clipped, "hello");
        assert!(truncated);

        // Multi-byte UTF-8 boundary safety
        let (utf8_clipped, utf8_trunc) = guard_display_text("ééé", 3);
        assert_eq!(utf8_clipped, "é");
        assert!(utf8_trunc);
    }

    #[test]
    fn style_respects_no_color_pipes_and_dumb_term() {
        assert!(Style::detect(true, None, Some(OsStr::new("xterm-256color"))).enabled);
        assert!(!Style::detect(false, None, Some(OsStr::new("xterm-256color"))).enabled);
        assert!(!Style::detect(true, Some(OsStr::new("1")), Some(OsStr::new("xterm"))).enabled);
        assert!(Style::detect(true, Some(OsStr::new("")), Some(OsStr::new("xterm"))).enabled);
        assert!(!Style::detect(true, None, Some(OsStr::new("dumb"))).enabled);

        let plain = Style { enabled: false };
        assert_eq!(plain.accent("hi"), "hi");
        assert!(!plain.err("oops").contains('\x1b'));
    }

    #[test]
    fn slash_command_router_blocks_unsupported_and_extra_args() {
        assert_eq!(parse_input("/help"), InputAction::Slash(SlashCommand::Help));
        assert_eq!(parse_input("/quit"), InputAction::Slash(SlashCommand::Quit));
        assert_eq!(parse_input("/exit"), InputAction::Slash(SlashCommand::Quit));
        assert_eq!(
            parse_input("/quick --save"),
            InputAction::SlashArgsRejected {
                command: "/quick".to_owned()
            }
        );
        assert_eq!(
            parse_input("/approve abc123"),
            InputAction::UnsupportedSlash {
                command: "/approve".to_owned()
            }
        );
        assert_eq!(
            parse_input("/shell ls"),
            InputAction::UnsupportedSlash {
                command: "/shell".to_owned()
            }
        );
        assert_eq!(
            parse_input("What is pacman?"),
            InputAction::Question("What is pacman?".to_owned())
        );
    }

    #[test]
    fn session_handles_commands_history_and_clean_exit_without_binaries() {
        let input = "/help\n/examples\n/status\n/check\n/quick\nWhat is a pipe?\n/clear\n/quit\nShould not run\n";
        let mut reader = Cursor::new(input.as_bytes());
        let mut stdout = Vec::new();
        let mut stderr = Vec::new();
        let mut mock = MockExecutor::new(vec![
            Ok(ok_output("state ready")),
            Ok(ok_output("candidate")),
            Ok(ok_output("memory ok")),
            Ok(ok_output("A pipe connects stdout to stdin.")),
        ]);

        let code = run_session(
            Mode::Light,
            false,
            Style { enabled: false },
            Style { enabled: false },
            &mut reader,
            &mut stdout,
            &mut stderr,
            &mut mock,
        )
        .unwrap();

        assert_eq!(code, ExitCode::SUCCESS);
        assert!(stderr.is_empty());
        assert_eq!(mock.calls.len(), 4);
        assert_eq!(mock.calls[0].cmd, AllowedCommand::ModelStatus);
        assert_eq!(mock.calls[1].cmd, AllowedCommand::ModelCheck);
        assert_eq!(mock.calls[2].cmd, AllowedCommand::QuickDiagnose);
        assert_eq!(mock.calls[3].cmd, AllowedCommand::Ask);
        assert_eq!(
            mock.calls[3].stdin.as_deref(),
            Some("{\"query\":\"What is a pipe?\",\"history\":[]}")
        );

        let out_text = String::from_utf8(stdout).unwrap();
        assert!(out_text.contains("Available commands"));
        assert!(out_text.contains("Suggested questions"));
        assert!(out_text.contains("A pipe connects stdout to stdin."));
        assert!(out_text.contains("Cleared 1 turn(s)"));
        assert!(!out_text.contains("Should not run"));
    }

    #[test]
    fn unsupported_slash_is_not_forwarded_and_reports_feedback() {
        let input = "/plan install git\n/quick --save\n/quit\n";
        let mut reader = Cursor::new(input.as_bytes());
        let mut stdout = Vec::new();
        let mut stderr = Vec::new();
        let mut mock = MockExecutor::new(vec![]);

        let code = run_session(
            Mode::Full,
            false,
            Style { enabled: false },
            Style { enabled: false },
            &mut reader,
            &mut stdout,
            &mut stderr,
            &mut mock,
        )
        .unwrap();

        assert_eq!(code, ExitCode::FAILURE);
        assert!(mock.calls.is_empty());
        let err_text = String::from_utf8(stderr).unwrap();
        assert!(err_text.contains("/plan is not supported"));
        assert!(err_text.contains("/quick does not accept arguments"));
    }

    #[test]
    fn user_facing_prose_avoids_semicolons_and_explanatory_colons() {
        let plain = Style { enabled: false };
        let texts = [
            usage_text().to_owned(),
            welcome_lines(Mode::Light, plain),
            welcome_lines(Mode::Full, plain),
            help_text(plain),
            examples_text(plain),
        ];
        for text in texts {
            assert!(!text.contains(';'), "semicolon found in prose: {text}");
            assert!(!text.contains(':'), "colon found in prose: {text}");
        }
    }
}
