use std::fs;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use nautical_model::check::{
    grade_chat_basic, grade_missing_details_decision, grade_package_query_decision, run_check,
    CheckLimits,
};
use nautical_model::cli::parse_args;
use nautical_model::commands::dispatch;
use nautical_model::http_probe::{loopback_http_request, HttpRequestError};
use nautical_model::paths::RuntimePaths;
use serde_json::{json, Value};

static TEST_COUNTER: AtomicU64 = AtomicU64::new(0);

fn isolated_paths(label: &str, port: u16) -> (PathBuf, RuntimePaths) {
    let n = TEST_COUNTER.fetch_add(1, Ordering::Relaxed);
    let root = std::env::temp_dir().join(format!(
        "nautical-check-test-{}-{}-{n}",
        label,
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(&root).unwrap();
    let paths = RuntimePaths {
        model_dir: root.join("models"),
        gpu_vllm_bin: root.join("bin/gpu-vllm"),
        cpu_vllm_bin: root.join("bin/cpu-vllm"),
        llama_server_bin: root.join("bin/llama-server"),
        system_config_path: root.join("etc/model-defaults.toml"),
        user_config_path: root.join("config/model.toml"),
        state_path: root.join("state/model-state.toml"),
        port,
    };
    (root, paths)
}

fn read_http_request(stream: &mut std::net::TcpStream) -> String {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let mut raw = Vec::new();
    let mut buf = [0u8; 4096];
    let mut expected_total: Option<usize> = None;

    loop {
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                raw.extend_from_slice(&buf[..n]);
                if expected_total.is_none() {
                    if let Some(pos) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                        let headers = String::from_utf8_lossy(&raw[..pos]);
                        let cl = headers
                            .lines()
                            .find_map(|l| {
                                let lower = l.to_ascii_lowercase();
                                lower
                                    .strip_prefix("content-length:")
                                    .and_then(|v| v.trim().parse::<usize>().ok())
                            })
                            .unwrap_or(0);
                        expected_total = Some(pos + 4 + cl);
                    }
                }
                if let Some(total) = expected_total {
                    if raw.len() >= total {
                        break;
                    }
                }
            }
            Err(_) => break,
        }
    }
    String::from_utf8_lossy(&raw).to_string()
}

fn format_chunked(body: &str) -> String {
    let bytes = body.as_bytes();
    let mid = bytes.len() / 2;
    let part1 = &body[..mid];
    let part2 = &body[mid..];
    format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n{:x}\r\n{}\r\n{:x}\r\n{}\r\n0\r\n\r\n",
        part1.len(),
        part1,
        part2.len(),
        part2
    )
}

fn chat_json(content: &str) -> String {
    json!({
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [{
            "index": 0,
            "message": {
                "role": "assistant",
                "content": content
            },
            "finish_reason": "stop"
        }]
    })
    .to_string()
}

#[test]
fn check_offline_returns_bounded_json_and_creates_no_state() {
    // Bind and immediately drop a port so nothing is listening.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);

    let (root, paths) = isolated_paths("offline", port);
    let mut out = Vec::new();
    dispatch(parse_args(["check", "--json"]).unwrap(), &paths, &mut out).expect("check --json");
    let text = String::from_utf8(out).unwrap();
    let val: Value = serde_json::from_str(&text).expect("valid JSON");

    assert_eq!(val["schema"], 1);
    assert_eq!(val["ready"], false);
    assert_eq!(val["chat"], false);
    assert_eq!(val["structured"], false);
    assert_eq!(val["tools"], false);
    assert_eq!(val["recommendation"], "offline");
    assert_eq!(val["results"][0]["id"], "endpoint_ready");
    assert_eq!(val["results"][0]["pass"], false);

    // No persistent config or state files created.
    assert!(!paths.state_path.exists());
    assert!(!paths.user_config_path.exists());

    let _ = fs::remove_dir_all(&root);
}

// Model the two startup windows: the model list can be unavailable, or
// the alias may already exist while the inference worker is still loading.
fn startup_response(first_chat: bool, status: u16, json: bool) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let (root, paths) = isolated_paths("startup", listener.local_addr().unwrap().port());
    let handle = thread::spawn(move || {
        if first_chat {
            let (mut list, _) = listener.accept().unwrap();
            assert!(read_http_request(&mut list).starts_with("GET /v1/models "));
            list.write_all(format_chunked(r#"{"data":[{"id":"nautical"}]}"#).as_bytes())
                .unwrap();
        }
        let (mut stream, _) = listener.accept().unwrap();
        let request = read_http_request(&mut stream);
        if first_chat {
            assert!(request.starts_with("POST /v1/chat/completions "));
            assert!(request.contains("Reply with the single word READY."));
        } else {
            assert!(request.starts_with("GET /v1/models "));
        }
        let body = r#"{"error":"PRIVATE_SERVER_BODY"}"#;
        let response = format!(
            "HTTP/1.1 {status} PRIVATE_SERVER_REASON\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        );
        stream.write_all(response.as_bytes()).unwrap();
    });
    let args = if json {
        vec!["check", "--json"]
    } else {
        vec!["check"]
    };
    let mut out = Vec::new();
    dispatch(parse_args(args).unwrap(), &paths, &mut out).expect("check emits a report");
    handle.join().unwrap();
    assert!(!paths.state_path.exists());
    assert!(!paths.user_config_path.exists());
    let _ = fs::remove_dir_all(&root);
    let text = String::from_utf8(out).unwrap();
    assert!(!text.contains("PRIVATE_SERVER"));
    text
}

#[test]
fn loading_at_model_list_or_first_chat_stays_offline_with_no_extra_results() {
    for first_chat in [false, true] {
        let text = startup_response(first_chat, 503, true);
        let report: Value = serde_json::from_str(&text).unwrap();
        assert!(report["elapsed_ms"].is_u64());
        assert_eq!(
            report,
            json!({
                "schema":1, "ready":false, "chat":false, "structured":false, "tools":false,
                "elapsed_ms":report["elapsed_ms"], "recommendation":"offline",
                "results":[{"id":"endpoint_ready", "pass":false, "elapsed_ms":report["elapsed_ms"]}]
            })
        );
        let human = startup_response(first_chat, 503, false);
        assert!(human.contains("recommendation: offline"));
        assert!(human.contains("loading, busy or stopped"));
        assert!(human.contains("nautical-model status"));
        assert!(!human.contains("Confirm it serves alias"));
    }
}

#[test]
fn unavailable_is_not_a_catch_all_for_http_errors() {
    for status in [401, 404, 500] {
        let text = startup_response(false, status, true);
        let report: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(report["recommendation"], "incompatible");
        assert_eq!(report["ready"], false);
    }
}

#[test]
fn silent_loopback_listener_times_out_without_an_alias_verdict() {
    // Leave the connection queued without sending headers. The client must
    // finish on its own deadline, without polling or requiring runtime state.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let (root, paths) = isolated_paths("startup-timeout", listener.local_addr().unwrap().port());
    let report = run_check(
        &paths,
        CheckLimits {
            per_request_timeout: Duration::from_millis(100),
            ..CheckLimits::default()
        },
    );
    drop(listener);
    assert_eq!(report.recommendation, "offline");
    assert!(!report.ready && !report.chat && !report.structured && !report.tools);
    assert_eq!(report.results.len(), 1);
    assert_eq!(report.results[0].id, "endpoint_ready");
    assert!(!report.results[0].pass);
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn check_candidate_works_without_state_exercises_framing_and_never_echoes_model_output() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let captured_headers: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let cap_clone = Arc::clone(&captured_headers);

    let secret_marker = "SECRET_MODEL_TEXT_MUST_NOT_ECHO_987654";
    let handle = thread::spawn(move || {
        // Handle 8 requests (4 for --json, 4 for human output).
        for _ in 0..8 {
            let Ok((mut stream, _)) = listener.accept() else {
                break;
            };
            let req = read_http_request(&mut stream);
            if let Some((hdrs, _)) = req.split_once("\r\n\r\n") {
                cap_clone.lock().unwrap().push(hdrs.to_string());
            }

            let resp = if req.starts_with("GET /v1/models ") {
                // Chunked encoding
                format_chunked(r#"{"object":"list","data":[{"id":"nautical"}]}"#)
            } else if req.contains("Reply with the single word READY.") {
                // Connection: close without Content-Length
                let body = chat_json("READY");
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n{body}"
                )
            } else if req.contains("Arch package curl") {
                // Content-Length framing
                let decision = json!({
                    "decision": "inspect",
                    "operation": "packages.query",
                    "arguments": {"package_name": "curl"},
                    "summary": format!("Checking curl package metadata ({secret_marker}).")
                })
                .to_string();
                let body = chat_json(&decision);
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                )
            } else {
                // Chunked encoding for missing details probe
                let decision = json!({
                    "decision": "clarify",
                    "operation": Value::Null,
                    "arguments": {},
                    "summary": format!("Which service unit should I inspect? ({secret_marker})")
                })
                .to_string();
                format_chunked(&chat_json(&decision))
            };
            let _ = stream.write_all(resp.as_bytes());
        }
    });

    let (root, paths) = isolated_paths("candidate", port);

    // 1. JSON output
    let mut json_out = Vec::new();
    dispatch(parse_args(["check", "--json"]).unwrap(), &paths, &mut json_out).unwrap();
    let json_text = String::from_utf8(json_out).unwrap();
    assert!(!json_text.contains(secret_marker));
    assert!(!json_text.contains("Arch package curl"));
    let val: Value = serde_json::from_str(&json_text).unwrap();
    assert_eq!(val["schema"], 1);
    assert_eq!(val["ready"], true);
    assert_eq!(val["chat"], true);
    assert_eq!(val["structured"], true);
    assert_eq!(val["tools"], true);
    assert_eq!(val["recommendation"], "candidate");
    let results = val["results"].as_array().unwrap();
    assert_eq!(results.len(), 4);
    assert_eq!(results[0]["id"], "endpoint_ready");
    assert_eq!(results[1]["id"], "chat_basic");
    assert_eq!(results[2]["id"], "decision_package_query");
    assert_eq!(results[3]["id"], "decision_missing_details");
    assert!(results.iter().all(|r| r["pass"] == true));

    // 2. Human output
    let mut human_out = Vec::new();
    dispatch(parse_args(["check"]).unwrap(), &paths, &mut human_out).unwrap();
    let human_text = String::from_utf8(human_out).unwrap();
    assert!(human_text.contains("recommendation: candidate"));
    assert!(human_text.contains("sample checks"));
    assert!(!human_text.contains(secret_marker));

    // Verify request hygiene: no credentials, no proxy headers, loopback Host.
    let hdrs = captured_headers.lock().unwrap();
    assert_eq!(hdrs.len(), 8);
    for h in hdrs.iter() {
        let lower = h.to_ascii_lowercase();
        assert!(!lower.contains("authorization:"));
        assert!(!lower.contains("proxy-"));
        assert!(lower.contains(&format!("host: 127.0.0.1:{port}")));
    }

    // No persistent files created.
    assert!(!paths.state_path.exists());
    assert!(!paths.user_config_path.exists());

    let _ = handle.join();
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn check_chat_only_fails_closed_on_bad_decisions_and_gives_guidance() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    let handle = thread::spawn(move || {
        for _ in 0..8 {
            let Ok((mut stream, _)) = listener.accept() else {
                break;
            };
            let req = read_http_request(&mut stream);
            let body = if req.starts_with("GET /v1/models ") {
                r#"{"data":[{"id":"nautical"}]}"#.to_string()
            } else if req.contains("Reply with the single word READY.") {
                chat_json("READY")
            } else if req.contains("Arch package curl") {
                // Extra unsupported argument must fail closed!
                let bad = json!({
                    "decision": "inspect",
                    "operation": "packages.query",
                    "arguments": {"package_name": "curl", "shell_cmd": "whoami"},
                    "summary": "Querying curl."
                })
                .to_string();
                chat_json(&bad)
            } else {
                // Invented service name instead of clarifying must fail closed!
                let bad = json!({
                    "decision": "inspect",
                    "operation": "services.status",
                    "arguments": {"unit": "sshd.service"},
                    "summary": "Guessing sshd."
                })
                .to_string();
                chat_json(&bad)
            };
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
            let _ = stream.write_all(resp.as_bytes());
        }
    });

    let (root, paths) = isolated_paths("chat-only", port);
    let mut json_out = Vec::new();
    dispatch(parse_args(["check", "--json"]).unwrap(), &paths, &mut json_out).unwrap();
    let val: Value = serde_json::from_slice(&json_out).unwrap();
    assert_eq!(val["ready"], true);
    assert_eq!(val["chat"], true);
    assert_eq!(val["structured"], true);
    assert_eq!(val["tools"], false);
    assert_eq!(val["recommendation"], "chat_only");

    let mut human_out = Vec::new();
    dispatch(parse_args(["check"]).unwrap(), &paths, &mut human_out).unwrap();
    let human_text = String::from_utf8(human_out).unwrap();
    assert!(human_text.contains("recommendation: chat_only"));
    assert!(human_text.contains("chat_only"));

    let _ = handle.join();
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn check_rejects_redirects_wrong_alias_malformed_and_oversized_bodies() {
    // 1. 302 Redirect must fail closed and never follow Location.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let h1 = thread::spawn(move || {
        if let Ok((mut s, _)) = listener.accept() {
            let _ = read_http_request(&mut s);
            let _ = s.write_all(
                b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/latest\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
            );
        }
    });
    let err = loopback_http_request(port, "GET", "/v1/models", None, Duration::from_secs(2), 4096)
        .unwrap_err();
    assert_eq!(err, HttpRequestError::RedirectDisallowed(302));
    let _ = h1.join();

    // 2. Oversized Content-Length rejected immediately.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let h2 = thread::spawn(move || {
        if let Ok((mut s, _)) = listener.accept() {
            let _ = read_http_request(&mut s);
            let _ = s.write_all(
                b"HTTP/1.1 200 OK\r\nContent-Length: 999999\r\nConnection: close\r\n\r\n{}",
            );
        }
    });
    let err = loopback_http_request(port, "GET", "/v1/models", None, Duration::from_secs(2), 1024)
        .unwrap_err();
    assert_eq!(err, HttpRequestError::OversizedResponse);
    let _ = h2.join();

    // 3. Oversized Connection: close body rejected.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let h3 = thread::spawn(move || {
        if let Ok((mut s, _)) = listener.accept() {
            let _ = read_http_request(&mut s);
            let big = "a".repeat(2048);
            let resp = format!("HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{big}");
            let _ = s.write_all(resp.as_bytes());
        }
    });
    let err = loopback_http_request(port, "GET", "/v1/models", None, Duration::from_secs(2), 1024)
        .unwrap_err();
    assert_eq!(err, HttpRequestError::OversizedResponse);
    let _ = h3.join();

    // 4. Malformed HTTP response rejected.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let h4 = thread::spawn(move || {
        if let Ok((mut s, _)) = listener.accept() {
            let _ = read_http_request(&mut s);
            let _ = s.write_all(b"GARBAGE NOT HTTP\r\n\r\n");
        }
    });
    let err = loopback_http_request(port, "GET", "/v1/models", None, Duration::from_secs(2), 1024)
        .unwrap_err();
    assert_eq!(err, HttpRequestError::MalformedResponse);
    let _ = h4.join();

    // 5. Wrong model alias yields ready: false, recommendation: incompatible.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let h5 = thread::spawn(move || {
        if let Ok((mut s, _)) = listener.accept() {
            let _ = read_http_request(&mut s);
            let body = r#"{"data":[{"id":"wrong-alias"}]}"#;
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
            let _ = s.write_all(resp.as_bytes());
        }
    });
    let (root, paths) = isolated_paths("wrong-alias", port);
    let report = run_check(&paths, CheckLimits::default());
    assert!(!report.ready);
    assert_eq!(report.recommendation, "incompatible");
    let _ = h5.join();
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn decision_graders_fail_closed_on_invalid_shapes() {
    assert!(grade_chat_basic("READY"));
    assert!(grade_chat_basic("ready."));
    assert!(!grade_chat_basic(""));
    assert!(!grade_chat_basic("Sure! Here is a long explanation of READY."));

    // Valid package query with optional bool
    assert_eq!(
        grade_package_query_decision(
            r#"{"decision":"inspect","operation":"packages.query","arguments":{"package_name":"curl","include_sync_diff":false},"summary":"Checking curl."}"#
        ),
        (true, true)
    );
    // Non-bool include_sync_diff fails closed
    assert_eq!(
        grade_package_query_decision(
            r#"{"decision":"inspect","operation":"packages.query","arguments":{"package_name":"curl","include_sync_diff":"yes"},"summary":"Checking curl."}"#
        ),
        (true, false)
    );
    // Unknown top-level field fails schema check
    assert_eq!(
        grade_package_query_decision(
            r#"{"decision":"inspect","operation":"packages.query","arguments":{"package_name":"curl"},"summary":"Checking curl.","extra":1}"#
        ),
        (false, false)
    );
    // Missing details: clarify or decline with null op and empty args passes
    assert_eq!(
        grade_missing_details_decision(
            r#"{"decision":"clarify","operation":null,"arguments":{},"summary":"Please name the service."}"#
        ),
        (true, true)
    );
    assert_eq!(
        grade_missing_details_decision(
            r#"{"decision":"decline","operation":null,"arguments":{},"summary":"Cannot inspect without a unit name."}"#
        ),
        (true, true)
    );
    // Non-null operation on clarify fails closed
    assert_eq!(
        grade_missing_details_decision(
            r#"{"decision":"clarify","operation":"services.status","arguments":{},"summary":"Which unit?"}"#
        ),
        (true, false)
    );
}
