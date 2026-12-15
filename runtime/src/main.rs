use std::env;
use std::io;
use std::process::ExitCode;

use nautical_model::cli::parse_args;
use nautical_model::commands::dispatch;
use nautical_model::paths::RuntimePaths;

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let paths = RuntimePaths::resolve();
    let mut stdout = io::stdout();

    match parse_args(args).and_then(|cmd| dispatch(cmd, &paths, &mut stdout)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("error: {err}");
            ExitCode::from(err.exit_code() as u8)
        }
    }
}
