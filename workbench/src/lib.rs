pub mod aur;
pub mod catalog;
pub mod cli;
pub mod docker;
pub mod json;
pub mod status;
pub mod templates;

use std::path::Path;

use crate::aur::AurContext;
use crate::cli::Command;
use crate::docker::RealDockerEnv;

pub const VERSION: &str = env!("CARGO_PKG_VERSION");

pub fn run<I, S>(args: I) -> Result<String, String>
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    let cmd = cli::parse_args(args)?;
    execute(cmd)
}

pub fn execute(cmd: Command) -> Result<String, String> {
    match cmd {
        Command::Help(topic) => Ok(cli::render_help(topic.as_deref())),
        Command::Version => Ok(format!("nautical-workbench {VERSION}\n")),
        Command::Status { json } => {
            let report = status::collect_status();
            if json {
                Ok(status::render_json(&report))
            } else {
                Ok(status::render_text(&report))
            }
        }
        Command::Catalog { profile, json } => {
            let selected = catalog::select_profiles(profile);
            if json {
                Ok(catalog::render_json(&selected))
            } else {
                Ok(catalog::render_text(&selected))
            }
        }
        Command::Create {
            template,
            directory,
        } => {
            let res = templates::create_project(template, Path::new(&directory))?;
            Ok(templates::render_create_result(&res))
        }
        Command::AurStatus { json } => {
            let ctx = AurContext::detect();
            Ok(aur::render_aur_status(&ctx, json))
        }
        Command::AurOptIn => {
            let ctx = AurContext::detect();
            aur::opt_in(&ctx)
        }
        Command::AurOptOut => {
            let ctx = AurContext::detect();
            aur::opt_out(&ctx)
        }
        Command::AurReview {
            package,
            opt_in_flag,
        } => {
            let ctx = AurContext::detect();
            aur::review_pkg(&ctx, &package, opt_in_flag)
        }
        Command::AurSave {
            package,
            opt_in_flag,
        } => aur::save_review(&AurContext::detect(), &package, opt_in_flag),
        Command::AurDiff {
            package,
            opt_in_flag,
        } => aur::diff_pkg(&AurContext::detect(), &package, opt_in_flag),
        Command::DockerStatus { json } => {
            let env = RealDockerEnv::new();
            let report = docker::collect_status(&env);
            if json {
                Ok(docker::render_status_json(&report))
            } else {
                Ok(docker::render_status_text(&report))
            }
        }
        Command::DockerPreflight { json } => {
            let env = RealDockerEnv::new();
            let report = docker::collect_preflight(&env);
            if json {
                Ok(docker::render_preflight_json(&report))
            } else {
                Ok(docker::render_preflight_text(&report))
            }
        }
        Command::DockerStart { json } => {
            let env = RealDockerEnv::new();
            let res = docker::start_session(&env)?;
            if json {
                Ok(docker::render_lifecycle_json(&res))
            } else {
                Ok(docker::render_lifecycle_text(&res))
            }
        }
        Command::DockerStop { json } => {
            let env = RealDockerEnv::new();
            let res = docker::stop_session(&env)?;
            if json {
                Ok(docker::render_lifecycle_json(&res))
            } else {
                Ok(docker::render_lifecycle_text(&res))
            }
        }
        Command::DockerVerify { json } => {
            let env = RealDockerEnv::new();
            let report = docker::verify_session(&env);
            if json {
                Ok(docker::render_verify_json(&report))
            } else if report.verified {
                Ok(docker::render_verify_text(&report))
            } else {
                Err(format!(
                    "rootless Docker verification failed: {}\n\n{}",
                    report.detail,
                    docker::render_verify_text(&report)
                ))
            }
        }
    }
}
