use std::io::{ErrorKind, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::{Duration, Instant};

use crate::paths::{read_local_api_key, RuntimePaths, LOOPBACK_HOST};

fn auth_header_line() -> String {
    let paths = RuntimePaths::resolve();
    match read_local_api_key(&paths.api_key_path()) {
        Some(key) => format!("Authorization: Bearer {key}\r\n"),
        None => String::new(),
    }
}

const MAX_HEADER_BYTES: usize = 16 * 1024;
pub const MAX_CHECK_BODY_BYTES: usize = 256 * 1024;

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

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HttpRequestError {
    ConnectFailed,
    Timeout,
    Io,
    MalformedResponse,
    OversizedResponse,
    RedirectDisallowed(u16),
    HttpStatus(u16),
}

fn loopback_addr(port: u16) -> SocketAddr {
    SocketAddr::from((Ipv4Addr::LOCALHOST, port))
}

pub fn check_port_open(port: u16) -> bool {
    TcpStream::connect_timeout(&loopback_addr(port), Duration::from_millis(350)).is_ok()
}

pub fn check_health(port: u16) -> HealthStatus {
    match http_get_loopback_timeout(port, "/health", Duration::from_millis(1200)) {
        Some((status, _)) if (200..300).contains(&status) => HealthStatus::Ready,
        Some((status, _)) => HealthStatus::Unhealthy(status),
        None => HealthStatus::Unreachable,
    }
}

pub fn fetch_metrics(port: u16) -> Option<String> {
    // A partial response may omit the in-flight gauges. Require complete
    // framing and a single deadline before considering idle eviction.
    let body = loopback_http_request(
        port,
        "GET",
        "/metrics",
        None,
        Duration::from_millis(2500),
        1024 * 1024,
    )
    .ok()?;
    String::from_utf8(body).ok()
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
    let mut stream =
        TcpStream::connect_timeout(&loopback_addr(port), Duration::from_millis(750)).ok()?;
    let _ = stream.set_read_timeout(Some(read_timeout));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(750)));

    let auth = auth_header_line();
    let req = format!(
        "GET {path} HTTP/1.1\r\nHost: {LOOPBACK_HOST}:{port}\r\n{auth}Connection: close\r\nUser-Agent: nautical-model\r\n\r\n"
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

/// Strictly bounded loopback-only HTTP/1.1 GET or POST.
/// - Connects ONLY to numeric `127.0.0.1:<port>` (ignores all proxy env vars).
/// - Uses the local model API key when present and never follows redirects.
/// - Enforces wall-clock timeout and strict header/body byte caps.
pub fn loopback_http_request(
    port: u16,
    method: &str,
    path: &str,
    json_body: Option<&[u8]>,
    timeout: Duration,
    max_body_bytes: usize,
) -> Result<Vec<u8>, HttpRequestError> {
    if timeout.is_zero() {
        return Err(HttpRequestError::Timeout);
    }
    let deadline = Instant::now() + timeout;
    let connect_timeout = timeout.min(Duration::from_secs(2));
    let mut stream = TcpStream::connect_timeout(&loopback_addr(port), connect_timeout)
        .map_err(|_| HttpRequestError::ConnectFailed)?;

    let write_rem = deadline.saturating_duration_since(Instant::now());
    if write_rem.is_zero() {
        return Err(HttpRequestError::Timeout);
    }
    let _ = stream.set_write_timeout(Some(write_rem.min(Duration::from_secs(5))));

    let auth = auth_header_line();
    let accept = if path == "/metrics" {
        "text/plain"
    } else {
        "application/json"
    };
    let header_block = match json_body {
        Some(body) => format!(
            "{method} {path} HTTP/1.1\r\n\
             Host: {LOOPBACK_HOST}:{port}\r\n\
             {auth}\
             Content-Type: application/json\r\n\
             Content-Length: {}\r\n\
             Accept: application/json\r\n\
             Connection: close\r\n\
             User-Agent: nautical-model\r\n\r\n",
            body.len()
        ),
        None => format!(
            "{method} {path} HTTP/1.1\r\n\
             Host: {LOOPBACK_HOST}:{port}\r\n\
             {auth}\
             Accept: {accept}\r\n\
             Connection: close\r\n\
             User-Agent: nautical-model\r\n\r\n"
        ),
    };

    stream
        .write_all(header_block.as_bytes())
        .map_err(map_io_err)?;
    if let Some(body) = json_body {
        stream.write_all(body).map_err(map_io_err)?;
    }
    let _ = stream.flush();

    read_bounded_http_response(&mut stream, deadline, max_body_bytes)
}

fn map_io_err(e: std::io::Error) -> HttpRequestError {
    match e.kind() {
        ErrorKind::TimedOut | ErrorKind::WouldBlock => HttpRequestError::Timeout,
        _ => HttpRequestError::Io,
    }
}

fn read_chunk_with_deadline(
    stream: &mut TcpStream,
    deadline: Instant,
    buf: &mut [u8],
) -> Result<usize, HttpRequestError> {
    let remaining = deadline.saturating_duration_since(Instant::now());
    if remaining.is_zero() {
        return Err(HttpRequestError::Timeout);
    }
    let _ = stream.set_read_timeout(Some(remaining));
    stream.read(buf).map_err(map_io_err)
}

fn read_bounded_http_response(
    stream: &mut TcpStream,
    deadline: Instant,
    max_body_bytes: usize,
) -> Result<Vec<u8>, HttpRequestError> {
    let mut raw = Vec::new();
    let mut tmp = [0u8; 4096];

    // 1. Read until end of HTTP headers (\r\n\r\n), bounded by MAX_HEADER_BYTES.
    let header_end = loop {
        if let Some(pos) = find_crlf_crlf(&raw) {
            break pos;
        }
        if raw.len() > MAX_HEADER_BYTES {
            return Err(HttpRequestError::OversizedResponse);
        }
        let n = read_chunk_with_deadline(stream, deadline, &mut tmp)?;
        if n == 0 {
            return Err(HttpRequestError::MalformedResponse);
        }
        raw.extend_from_slice(&tmp[..n]);
    };

    if header_end > MAX_HEADER_BYTES {
        return Err(HttpRequestError::OversizedResponse);
    }

    let header_bytes = &raw[..header_end];
    let header_str =
        std::str::from_utf8(header_bytes).map_err(|_| HttpRequestError::MalformedResponse)?;
    let mut lines = header_str.split("\r\n");
    let status_line = lines.next().ok_or(HttpRequestError::MalformedResponse)?;
    let mut status_parts = status_line.split_whitespace();
    let http_ver = status_parts
        .next()
        .ok_or(HttpRequestError::MalformedResponse)?;
    if !http_ver.starts_with("HTTP/1.") {
        return Err(HttpRequestError::MalformedResponse);
    }
    let status_code = status_parts
        .next()
        .and_then(|s| s.parse::<u16>().ok())
        .ok_or(HttpRequestError::MalformedResponse)?;

    if (300..400).contains(&status_code) {
        return Err(HttpRequestError::RedirectDisallowed(status_code));
    }
    if status_code != 200 {
        return Err(HttpRequestError::HttpStatus(status_code));
    }

    let mut is_chunked = false;
    let mut content_length: Option<usize> = None;
    for line in lines {
        if line.is_empty() {
            continue;
        }
        let Some((name, val)) = line.split_once(':') else {
            return Err(HttpRequestError::MalformedResponse);
        };
        let lower_name = name.trim().to_ascii_lowercase();
        let trimmed_val = val.trim();
        if lower_name == "transfer-encoding" {
            if trimmed_val.to_ascii_lowercase().contains("chunked") {
                is_chunked = true;
            }
        } else if lower_name == "content-length" {
            let parsed = trimmed_val
                .parse::<usize>()
                .map_err(|_| HttpRequestError::MalformedResponse)?;
            if let Some(prev) = content_length {
                if prev != parsed {
                    return Err(HttpRequestError::MalformedResponse);
                }
            }
            content_length = Some(parsed);
        }
    }

    let mut body_buf = raw[header_end + 4..].to_vec();

    // 2. Read body according to framing mode (chunked > content-length > connection close).
    if is_chunked {
        let max_raw_chunked = max_body_bytes.saturating_add(64 * 1024);
        loop {
            match decode_chunked_bytes_incremental(&body_buf, max_body_bytes) {
                ChunkParseState::Complete(decoded) => return Ok(decoded),
                ChunkParseState::Oversized => return Err(HttpRequestError::OversizedResponse),
                ChunkParseState::Malformed => return Err(HttpRequestError::MalformedResponse),
                ChunkParseState::NeedMore => {
                    if body_buf.len() > max_raw_chunked {
                        return Err(HttpRequestError::OversizedResponse);
                    }
                    let n = read_chunk_with_deadline(stream, deadline, &mut tmp)?;
                    if n == 0 {
                        return Err(HttpRequestError::MalformedResponse);
                    }
                    body_buf.extend_from_slice(&tmp[..n]);
                }
            }
        }
    }

    if let Some(expected_len) = content_length {
        if expected_len > max_body_bytes {
            return Err(HttpRequestError::OversizedResponse);
        }
        while body_buf.len() < expected_len {
            let n = read_chunk_with_deadline(stream, deadline, &mut tmp)?;
            if n == 0 {
                return Err(HttpRequestError::MalformedResponse);
            }
            body_buf.extend_from_slice(&tmp[..n]);
            if body_buf.len() > max_body_bytes {
                return Err(HttpRequestError::OversizedResponse);
            }
        }
        body_buf.truncate(expected_len);
        return Ok(body_buf);
    }

    // Connection: close without Content-Length
    if body_buf.len() > max_body_bytes {
        return Err(HttpRequestError::OversizedResponse);
    }
    loop {
        let n = read_chunk_with_deadline(stream, deadline, &mut tmp)?;
        if n == 0 {
            break;
        }
        body_buf.extend_from_slice(&tmp[..n]);
        if body_buf.len() > max_body_bytes {
            return Err(HttpRequestError::OversizedResponse);
        }
    }
    Ok(body_buf)
}

fn find_crlf_crlf(data: &[u8]) -> Option<usize> {
    data.windows(4).position(|w| w == b"\r\n\r\n")
}

enum ChunkParseState {
    Complete(Vec<u8>),
    NeedMore,
    Oversized,
    Malformed,
}

fn decode_chunked_bytes_incremental(raw: &[u8], max_body_bytes: usize) -> ChunkParseState {
    let mut out = Vec::new();
    let mut pos = 0usize;

    loop {
        let Some(rel_crlf) = raw[pos..].windows(2).position(|w| w == b"\r\n") else {
            if raw.len().saturating_sub(pos) > 128 {
                return ChunkParseState::Malformed;
            }
            return ChunkParseState::NeedMore;
        };
        let size_line = &raw[pos..pos + rel_crlf];
        let Ok(size_str) = std::str::from_utf8(size_line) else {
            return ChunkParseState::Malformed;
        };
        let size_hex = size_str.split(';').next().unwrap_or("").trim();
        if size_hex.is_empty() {
            return ChunkParseState::Malformed;
        }
        let Ok(chunk_len) = usize::from_str_radix(size_hex, 16) else {
            return ChunkParseState::Malformed;
        };
        pos += rel_crlf + 2;

        if chunk_len == 0 {
            // Expect final CRLF (or trailer headers ending with CRLF CRLF).
            if raw[pos..].starts_with(b"\r\n") {
                return ChunkParseState::Complete(out);
            }
            if find_crlf_crlf(&raw[pos..]).is_some() {
                return ChunkParseState::Complete(out);
            }
            return ChunkParseState::NeedMore;
        }

        if out.len().saturating_add(chunk_len) > max_body_bytes {
            return ChunkParseState::Oversized;
        }
        if raw.len() < pos.saturating_add(chunk_len).saturating_add(2) {
            return ChunkParseState::NeedMore;
        }
        out.extend_from_slice(&raw[pos..pos + chunk_len]);
        pos += chunk_len;
        if &raw[pos..pos + 2] != b"\r\n" {
            return ChunkParseState::Malformed;
        }
        pos += 2;
    }
}

pub fn decode_chunked_body(raw: &str) -> Option<String> {
    match decode_chunked_bytes_incremental(raw.as_bytes(), 1024 * 1024) {
        ChunkParseState::Complete(bytes) => String::from_utf8(bytes).ok(),
        _ => None,
    }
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
