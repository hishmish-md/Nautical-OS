use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

use crate::paths::LOOPBACK_HOST;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HealthStatus {
    Ready,
    Unreachable,
    Unhealthy(u16),
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ActivityMetrics {
    pub active_requests: u64,
    pub total_requests_or_tokens: u64,
    pub recognized_metrics: usize,
}

pub fn check_port_open(port: u16) -> bool {
    let addr: SocketAddr = format!("{LOOPBACK_HOST}:{port}")
        .parse()
        .expect("valid loopback addr");
    TcpStream::connect_timeout(&addr, Duration::from_millis(350)).is_ok()
}

pub fn check_health(port: u16) -> HealthStatus {
    match http_get_loopback_timeout(port, "/health", Duration::from_millis(1200)) {
        Some((status, _)) if (200..300).contains(&status) => HealthStatus::Ready,
        Some((status, _)) => HealthStatus::Unhealthy(status),
        None => HealthStatus::Unreachable,
    }
}

pub fn fetch_metrics(port: u16) -> Option<String> {
    let (status, body) = http_get_loopback_timeout(port, "/metrics", Duration::from_millis(2500))?;
    if (200..300).contains(&status) {
        Some(body)
    } else {
        None
    }
}

/// Minimal loopback-only HTTP/1.1 GET helper (no external HTTP client crate needed).
/// Supports standard and `Transfer-Encoding: chunked` responses.
pub fn http_get_loopback(port: u16, path: &str) -> Option<(u16, String)> {
    http_get_loopback_timeout(port, path, Duration::from_millis(1500))
}

fn http_get_loopback_timeout(
    port: u16,
    path: &str,
    read_timeout: Duration,
) -> Option<(u16, String)> {
    let addr: SocketAddr = format!("{LOOPBACK_HOST}:{port}").parse().ok()?;
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(750)).ok()?;
    let _ = stream.set_read_timeout(Some(read_timeout));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(750)));

    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: {LOOPBACK_HOST}:{port}\r\nConnection: close\r\nUser-Agent: nautical-model\r\n\r\n"
    );
    stream.write_all(req.as_bytes()).ok()?;

    let mut raw = Vec::new();
    let mut buf = [0u8; 4096];
    let max_bytes: usize = 1024 * 1024;
    loop {
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                let take = n.min(max_bytes.saturating_sub(raw.len()));
                raw.extend_from_slice(&buf[..take]);
                if raw.len() >= max_bytes {
                    break;
                }
            }
            Err(_) => break,
        }
    }

    let text = String::from_utf8_lossy(&raw);
    let (headers, raw_body) = text.split_once("\r\n\r\n")?;
    let status_line = headers.lines().next()?;
    let status_code = status_line.split_whitespace().nth(1)?.parse::<u16>().ok()?;

    let is_chunked = headers.lines().any(|line| {
        let lower = line.to_ascii_lowercase();
        lower.starts_with("transfer-encoding:") && lower.contains("chunked")
    });

    let body = if is_chunked {
        decode_chunked_body(raw_body)?
    } else {
        raw_body.to_string()
    };

    Some((status_code, body))
}

pub fn decode_chunked_body(raw: &str) -> Option<String> {
    let mut out = String::new();
    let mut rest = raw;
    loop {
        let (size_line, after_size) = rest.split_once("\r\n")?;
        let size_hex = size_line.split(';').next()?.trim();
        let size = usize::from_str_radix(size_hex, 16).ok()?;
        if size == 0 {
            break;
        }
        if after_size.len() < size {
            return None;
        }
        out.push_str(&after_size[..size]);
        rest = &after_size[size..];
        rest = rest.strip_prefix("\r\n")?;
    }
    Some(out)
}

/// Parses Prometheus exposition text from vLLM (including vLLM 0.35.x) or llama-server
/// to determine active in-flight requests and cumulative request/token activity for idle unloading.
pub fn parse_activity_metrics(body: &str) -> ActivityMetrics {
    let mut metrics = ActivityMetrics::default();

    for line in body.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let Some((metric_and_labels, value_str)) = split_metric_line(trimmed) else {
            continue;
        };
        let metric_name = metric_and_labels
            .split('{')
            .next()
            .unwrap_or(metric_and_labels);
        let Ok(val_f) = value_str.parse::<f64>() else {
            continue;
        };
        if !val_f.is_finite() || val_f < 0.0 {
            continue;
        }
        let val = val_f.round() as u64;

        match metric_name {
            // vLLM active / in-flight gauges (running, waiting, or swapped/preempted)
            "vllm:num_requests_running"
            | "vllm:num_requests_waiting"
            | "vllm:num_requests_swapped"
            // llama-server active gauges
            | "llamacpp:requests_processing"
            | "llamacpp:requests_deferred" => {
                metrics.recognized_metrics += 1;
                metrics.active_requests = metrics.active_requests.saturating_add(val);
            }
            // vLLM cumulative counters
            "vllm:request_success_total"
            | "vllm:generation_tokens_total"
            | "vllm:prompt_tokens_total"
            | "vllm:e2e_request_latency_seconds_count"
            | "vllm:iteration_tokens_total_count"
            // llama-server cumulative counters
            | "llamacpp:tokens_predicted_total"
            | "llamacpp:prompt_tokens_total" => {
                metrics.recognized_metrics += 1;
                metrics.total_requests_or_tokens =
                    metrics.total_requests_or_tokens.saturating_add(val);
            }
            _ => {}
        }
    }

    metrics
}

fn split_metric_line(line: &str) -> Option<(&str, &str)> {
    // Handle optional labels containing spaces inside quotes by splitting on last whitespace
    // (or second-to-last if an optional timestamp is appended).
    let mut parts = line.split_whitespace().rev();
    let last = parts.next()?;
    let prev = parts.next()?;
    if prev.parse::<f64>().is_ok() {
        // Optional timestamp was present: `<metric> <value> <timestamp>`
        let prefix = line.rsplit_once(prev)?.0.trim_end();
        Some((prefix, prev))
    } else {
        let prefix = line.rsplit_once(last)?.0.trim_end();
        Some((prefix, last))
    }
}
