//! The only model transport is an unproxied HTTP client on a numeric loopback
//! address. No retries against a cloud endpoint and no HTTP redirect handling.
use crate::config::Prefs;
use crate::window::Window;
use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value, json};
use std::{env, fs, io::Read, path::PathBuf, time::Duration};
const MAX_RESPONSE: u64 = 256 * 1024;

/// Reads the optional per-user local inference bearer token (BUG-11).
fn local_api_key() -> Option<String> {
    let path = env::var_os("NAUTICAL_API_KEY_PATH")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .or_else(|| {
            env::var_os("XDG_STATE_HOME")
                .filter(|s| !s.is_empty())
                .map(|d| PathBuf::from(d).join("nautical/model-api-key"))
        })
        .or_else(|| {
            env::var_os("HOME")
                .map(|h| PathBuf::from(h).join(".local/state/nautical/model-api-key"))
        })?;
    let meta = fs::symlink_metadata(&path).ok()?;
    if !meta.is_file() || meta.len() == 0 || meta.len() > 256 {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.mode() & 0o077 != 0 || meta.nlink() != 1 {
            return None;
        }
    }
    let key = fs::read_to_string(&path).ok()?;
    let trimmed = key.trim();
    if trimmed.len() >= 32 && trimmed.len() <= 128 && trimmed.bytes().all(|b| b.is_ascii_hexdigit())
    {
        Some(trimmed.to_owned())
    } else {
        None
    }
}

pub trait Model {
    fn generate(&self, messages: &[Value]) -> Result<String>;
    fn window(&self) -> Window {
        Window(4096)
    }
}
pub struct LocalModel<'a> {
    prefs: &'a Prefs,
    agent: ureq::Agent,
}
impl<'a> LocalModel<'a> {
    pub fn new(prefs: &'a Prefs) -> Result<Self> {
        prefs.local_url("chat/completions")?;
        let agent = ureq::AgentBuilder::new()
            .redirects(0)
            .timeout_connect(Duration::from_secs(2))
            .timeout(Duration::from_secs(prefs.timeout_seconds))
            .build();
        Ok(Self { prefs, agent })
    }
    fn is_managed_endpoint(&self) -> bool {
        let managed_port = env::var("NAUTICAL_PORT")
            .ok()
            .and_then(|v| v.parse::<u16>().ok())
            .filter(|p| *p > 0)
            .unwrap_or(8787);
        url::Url::parse(&self.prefs.endpoint).is_ok_and(|url| {
            matches!(url.host_str(), Some("127.0.0.1" | "localhost"))
                && url.port() == Some(managed_port)
                && url.path().trim_end_matches('/') == "/v1"
        })
    }
    fn auth(&self, req: ureq::Request) -> ureq::Request {
        if self.is_managed_endpoint()
            && let Some(key) = local_api_key()
        {
            req.set("Authorization", &format!("Bearer {key}"))
        } else {
            req
        }
    }
    pub fn ready(&self) -> Result<bool> {
        let url = self.prefs.local_url("models")?;
        let req = self.auth(self.agent.get(&url).timeout(Duration::from_secs(3)));
        let response = read(req.call())?;
        let available = response["data"].as_array().context("Missing model list")?;
        Ok(available.iter().any(|m| m["id"] == self.prefs.model))
    }
}
fn read(result: std::result::Result<ureq::Response, ureq::Error>) -> Result<Value> {
    let response = match result {
        Ok(r) => r,
        Err(ureq::Error::Status(code, _)) => bail!("The local model endpoint returned HTTP {code}"),
        Err(ureq::Error::Transport(_)) => bail!("Cannot reach the local model or it timed out"),
    };
    ensure!(
        response.status() == 200,
        "The local model endpoint returned HTTP {}",
        response.status()
    );
    let mut body = Vec::new();
    response
        .into_reader()
        .take(MAX_RESPONSE + 1)
        .read_to_end(&mut body)?;
    ensure!(
        body.len() <= MAX_RESPONSE as usize,
        "Oversized local response"
    );
    serde_json::from_slice(&body).context("Unexpected response from the local endpoint")
}
impl Model for LocalModel<'_> {
    fn window(&self) -> Window {
        Window(self.prefs.context_length)
    }
    fn generate(&self, messages: &[Value]) -> Result<String> {
        self.window().check(messages)?;
        let url = self.prefs.local_url("chat/completions")?;
        let data = json!({"model":self.prefs.model,"messages":messages,"stream":false,
            "temperature":0.0,"max_tokens":self.window().output()});
        let response = read(self.auth(self.agent.post(&url)).send_json(data))?;
        let choice = &response["choices"][0];
        ensure!(
            choice["finish_reason"] != "length",
            "Model output reached the response limit"
        );
        let message = &choice["message"];
        ensure!(
            message
                .get("tool_calls")
                .is_none_or(|v| v.is_null() || v.as_array().is_some_and(Vec::is_empty)),
            "Native tool calls are unsupported. The model must use the Nautical decision format"
        );
        let output = message["content"]
            .as_str()
            .context("No model content returned")?;
        ensure!(
            !output.trim().is_empty() && output.len() <= 16 * 1024,
            "Invalid model response size"
        );
        Ok(output.trim().to_owned())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn managed_endpoint_scopes_api_key_to_nautical_port() {
        let mut prefs = Prefs::default();
        prefs.endpoint = "http://127.0.0.1:8787/v1".into();
        let managed = LocalModel::new(&prefs).expect("managed endpoint");
        assert!(managed.is_managed_endpoint());

        prefs.endpoint = "http://127.0.0.1:11434/v1".into();
        let byoe = LocalModel::new(&prefs).expect("byoe endpoint");
        assert!(!byoe.is_managed_endpoint());
        for endpoint in ["http://[::1]:8787/v1", "http://127.0.0.1:8787/other"] {
            prefs.endpoint = endpoint.into();
            assert!(!LocalModel::new(&prefs).unwrap().is_managed_endpoint());
        }
    }
}
