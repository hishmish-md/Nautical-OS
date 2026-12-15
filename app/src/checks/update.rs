//! Read-only signed-release reports from the installed updater. It owns
//! discovery, mount checks and signature verification. No shell is involved.
use super::{Issue, process::capture};
use crate::bridge::Stop;
use serde::Deserialize;
use std::{collections::BTreeMap, process::Command, time::Duration};

pub const PROGRAM: &str = "/usr/bin/nautical-update";
pub const UNAVAILABLE: &str =
    "Offline updates need nautical-update on an installed system and a regular user session.";
const SCHEMA: &str = "nautical-update-v1";
const INVALID: &str = "Unrecognized update report. Check that nautical-update matches this app.";
pub type Packages = BTreeMap<String, String>;

pub enum Request {
    Status,
    Preview(String),
}

#[derive(Deserialize, Debug)]
#[serde(tag = "action", rename_all = "snake_case", deny_unknown_fields)]
pub enum Report {
    Status {
        schema: String,
        installed: Packages,
        mounts: Vec<String>,
    },
    Preview {
        schema: String,
        installed: Packages,
        signer: String,
        updates: Packages,
        refresh: bool,
        stage_bytes: u64,
        plan: String,
    },
}

fn displayable_mount(path: &str) -> bool {
    path.len() <= 1024
        && path.starts_with('/')
        && !matches!(path.split('/').nth(1), Some("proc" | "sys" | "dev"))
        && path[1..].split('/').all(|p| !matches!(p, "" | "." | ".."))
        && !path.chars().any(|c| {
            c.is_control()
                || matches!(c, '\u{061c}' | '\u{200b}'..='\u{200f}' |
                '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}')
        })
}

// The updater accepts a dotted numeric version followed by a package release.
fn version(text: &str) -> Option<(Vec<u64>, u32)> {
    let (series, release) = text.split_once('-')?;
    if text.len() > 64
        || release.len() > 7
        || release.starts_with('0')
        || !text
            .bytes()
            .all(|b| b.is_ascii_digit() || matches!(b, b'.' | b'-'))
    {
        return None;
    }
    let parts = series
        .split('.')
        .map(str::parse)
        .collect::<Result<Vec<u64>, _>>()
        .ok()?;
    (2..=4)
        .contains(&parts.len())
        .then_some((parts, release.parse().ok()?))
}

fn valid_packages(packages: &Packages) -> bool {
    packages.len() <= 32
        && packages.contains_key("nautical-identity")
        && packages.contains_key("nautical-keyring")
        && packages.iter().all(|(name, current)| {
            name.len() <= 64
                && name.starts_with("nautical-")
                && name.len() > 9
                && name
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
                && version(current).is_some()
        })
}

impl Request {
    fn command(&self) -> Result<Command, &'static str> {
        let mut cmd = Command::new(PROGRAM);
        cmd.current_dir("/")
            .env_clear()
            .env("PATH", "/usr/bin")
            .env("LC_ALL", "C.UTF-8");
        match self {
            Self::Status => cmd.arg("status"),
            Self::Preview(root) if displayable_mount(root) => {
                cmd.args(["preview", "--media", root])
            }
            Self::Preview(_) => return Err(INVALID),
        };
        cmd.arg("--json");
        Ok(cmd)
    }

    pub fn run(&self, stop: &Stop) -> Result<Report, &'static str> {
        let seconds = if matches!(self, Self::Status) {
            30
        } else {
            180
        };
        let (exit, data) =
            capture(self.command()?, stop, Duration::from_secs(seconds)).map_err(|issue| {
                match issue {
                    Issue::Unavailable => UNAVAILABLE,
                    Issue::Cancelled => "Update check cancelled.",
                    Issue::Timeout => "Update check timed out. Check the drive and try again.",
                    Issue::Invalid => INVALID,
                    Issue::Failed => "The updater stopped before completing the check.",
                }
            })?;
        self.decode(exit, &data)
    }

    fn decode(&self, exit: i32, data: &[u8]) -> Result<Report, &'static str> {
        if exit != 0 {
            return Err(self.failure(data));
        }
        let mut report: Report = serde_json::from_slice(data).map_err(|_| INVALID)?;
        match (self, &mut report) {
            (
                Self::Status,
                Report::Status {
                    schema,
                    installed,
                    mounts,
                },
            ) if schema == SCHEMA && valid_packages(installed) && mounts.len() <= 64 => {
                mounts.retain(|root| displayable_mount(root));
                mounts.sort();
                mounts.dedup();
            }
            (
                Self::Preview(_),
                Report::Preview {
                    schema,
                    installed,
                    signer,
                    updates,
                    refresh,
                    stage_bytes,
                    plan,
                },
            ) if schema == SCHEMA
                && valid_packages(installed)
                && signer.len() == 40
                && signer
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_lowercase())
                && plan.len() == 12
                && plan
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
                && (*stage_bytes > 0) == (*refresh || !updates.is_empty())
                && updates.iter().all(|(name, target)| {
                    installed
                        .get(name)
                        .is_some_and(|current| version(target) > version(current))
                }) => {}
            _ => return Err(INVALID),
        }
        Ok(report)
    }

    fn failure(&self, data: &[u8]) -> &'static str {
        if matches!(self, Self::Status) {
            return "Check from the installed desktop with other package managers closed. Run nautical-update status in a terminal for details.";
        }
        let error = serde_json::from_slice::<serde_json::Value>(data).unwrap_or_default();
        match error["error"].as_str() {
            Some(
                "Incomplete installed-only indexes. Use a newer matching Desktop or Complete ISO.",
            ) => "This ISO lacks required signed indexes. Choose a newer release for this profile.",
            Some("The mounted profile must match all installed Nautical components exactly.") => {
                "The ISO must match this installation’s Desktop or Complete package selection."
            }
            Some("Refusing an older release or a package downgrade.") => {
                "The ISO would downgrade a package. Choose a newer release."
            }
            Some(
                "Signature verification failed. Use media signed by the installed Nautical key.",
            ) => "Signature check failed. Use a release signed by the installed Nautical key.",
            _ => {
                "Check the ISO, installation profile and local package database. Run the terminal preview for details."
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn preview() -> Value {
        json!({
            "schema": SCHEMA, "action": "preview",
            "installed": {"nautical-identity":"0.1.0-9", "nautical-keyring":"0.1.0-9"},
            "signer": "0123456789ABCDEF0123456789ABCDEF01234567",
            "updates": {"nautical-identity":"0.1.0-10"},
            "refresh": true, "stage_bytes": 1048576, "plan": "0123456789ab"
        })
    }

    #[test]
    fn only_status_and_preview_are_executable() {
        let status = Request::Status.command().unwrap();
        assert_eq!(status.get_program(), "/usr/bin/nautical-update");
        assert_eq!(status.get_args().collect::<Vec<_>>(), ["status", "--json"]);
        let root = "/mnt/release folder ' $(ignore) --apply";
        let cmd = Request::Preview(root.into()).command().unwrap();
        assert_eq!(
            cmd.get_args().collect::<Vec<_>>(),
            ["preview", "--media", root, "--json"]
        );
        for path in [
            "/",
            "./media",
            "/mnt/../etc",
            "/dev/disk",
            "/mnt/\n",
            "/mnt/\u{202e}",
        ] {
            assert!(Request::Preview(path.into()).command().is_err());
        }
    }

    #[test]
    fn status_discovers_only_displayable_candidates() {
        let value = json!({
            "schema": SCHEMA, "action": "status", "installed": preview()["installed"],
            "mounts": ["/mnt/Complete ISO", "/mnt/Complete ISO", "/mnt/bad\ntext", "/proc/self"]
        });
        let bytes = value.to_string();
        let Report::Status { mounts, .. } = Request::Status.decode(0, bytes.as_bytes()).unwrap()
        else {
            panic!()
        };
        assert_eq!(mounts, ["/mnt/Complete ISO"]);
        assert!(
            Request::Preview(mounts[0].clone())
                .decode(0, bytes.as_bytes())
                .is_err()
        );
    }

    #[test]
    fn preview_supports_updates_cache_only_and_current() {
        let request = Request::Preview("/mnt/release".into());
        let mut sample = preview();
        assert!(request.decode(0, sample.to_string().as_bytes()).is_ok());
        sample["updates"] = json!({});
        assert!(request.decode(0, sample.to_string().as_bytes()).is_ok());
        sample["refresh"] = json!(false);
        assert!(request.decode(0, sample.to_string().as_bytes()).is_err());
        sample["stage_bytes"] = json!(0);
        assert!(request.decode(0, sample.to_string().as_bytes()).is_ok());
    }

    #[test]
    fn preview_requires_complete_verified_output_from_a_successful_process() {
        let request = Request::Preview("/mnt/release".into());
        assert!(request.decode(1, preview().to_string().as_bytes()).is_err());
        assert!(request.decode(0, b"truncated").is_err());
        for (key, value) in [
            ("schema", json!("nautical-update-v2")),
            ("action", json!("apply")),
            ("signer", json!("unknown")),
            ("plan", json!("0123456789AB")),
            ("stage_bytes", json!(0)),
            ("updates", json!({"nautical-identity":"0.1.0-8"})),
            ("updates", json!({"nautical-identity":"0.1.0-9"})),
            ("updates", json!({"nautical-new":"1.2-1"})),
            ("installed", json!({})),
            ("error", json!("bad release")),
        ] {
            let mut sample = preview();
            sample[key] = value;
            assert!(
                request.decode(0, sample.to_string().as_bytes()).is_err(),
                "{key}"
            );
        }
        let reason = request
            .decode(1, br#"{"error":"untrusted text"}"#)
            .unwrap_err();
        assert!(!reason.contains("untrusted"));
    }
}
