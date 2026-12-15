//! The only model transport is an unproxied HTTP client on a numeric loopback
//! address. No retries against a cloud endpoint and no HTTP redirect handling.
use crate::config::Prefs;
use crate::window::Window;
use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value, json};
use std::{io::Read, time::Duration};
const MAX_RESPONSE: u64 = 256 * 1024;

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
    pub fn ready(&self) -> Result<bool> {
        let url = self.prefs.local_url("models")?;
        let response = read(self.agent.get(&url).timeout(Duration::from_secs(3)).call())?;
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
        let response = read(self.agent.post(&url).send_json(data))?;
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
