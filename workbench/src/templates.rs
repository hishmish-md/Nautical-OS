use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TemplateKind {
    Rust,
    Python,
    Web,
    Compose,
}

impl TemplateKind {
    pub fn parse(input: &str) -> Option<Self> {
        match input.to_ascii_lowercase().as_str() {
            "rust" => Some(Self::Rust),
            "python" | "py" => Some(Self::Python),
            "web" => Some(Self::Web),
            "compose" | "container" => Some(Self::Compose),
            _ => None,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Rust => "rust",
            Self::Python => "python",
            Self::Web => "web",
            Self::Compose => "compose",
        }
    }
}

#[derive(Debug, Clone)]
pub struct CreateResult {
    pub template: TemplateKind,
    pub root: PathBuf,
    pub project_name: String,
    pub files: Vec<PathBuf>,
    pub next_steps: Vec<String>,
}

pub fn create_project(template: TemplateKind, target_dir: &Path) -> Result<CreateResult, String> {
    if target_dir.as_os_str().is_empty() {
        return Err("target directory path must not be empty".to_string());
    }

    ensure_new_or_empty_dir(target_dir)?;

    let raw_name = target_dir
        .file_name()
        .and_then(|s| s.to_str())
        .ok_or_else(|| {
            format!(
                "could not derive a valid project name from '{}'",
                target_dir.display()
            )
        })?;
    let project_name = sanitize_project_name(raw_name);
    let python_pkg = project_name.replace('-', "_");

    let entries: Vec<(String, String)> = match template {
        TemplateKind::Rust => rust_files(&project_name),
        TemplateKind::Python => python_files(&project_name, &python_pkg),
        TemplateKind::Web => web_files(&project_name),
        TemplateKind::Compose => compose_files(&project_name),
    };

    let mut created_files = Vec::with_capacity(entries.len());
    for (rel_path, content) in entries {
        let full_path = target_dir.join(&rel_path);
        if let Some(parent) = full_path.parent() {
            fs::create_dir_all(parent).map_err(|e| {
                format!("failed to create directory '{}': {e}", parent.display())
            })?;
        }
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&full_path)
            .map_err(|e| format!("failed to create '{}': {e}", full_path.display()))?;
        file.write_all(content.as_bytes())
            .map_err(|e| format!("failed to write '{}': {e}", full_path.display()))?;
        created_files.push(full_path);
    }

    let next_steps = match template {
        TemplateKind::Rust => vec![
            format!("cd {}", target_dir.display()),
            "cargo test --offline".to_string(),
            "cargo run --offline  # listens only on 127.0.0.1:8080".to_string(),
        ],
        TemplateKind::Python => vec![
            format!("cd {}", target_dir.display()),
            "python3 -m unittest discover -s tests".to_string(),
            format!("PYTHONPATH=src python3 -m {python_pkg}.app  # listens only on 127.0.0.1:8000"),
        ],
        TemplateKind::Web => vec![
            format!("cd {}", target_dir.display()),
            "python3 serve.py  # or: node server.mjs (both bind to 127.0.0.1:8080)".to_string(),
        ],
        TemplateKind::Compose => vec![
            format!("cd {}", target_dir.display()),
            "Review README.md for Podman (rootless) vs Docker Compose privilege warnings".to_string(),
            "podman compose up --build  # or: docker compose up --build (binds 127.0.0.1:8080)".to_string(),
        ],
    };

    Ok(CreateResult {
        template,
        root: target_dir.to_path_buf(),
        project_name,
        files: created_files,
        next_steps,
    })
}

fn ensure_new_or_empty_dir(target: &Path) -> Result<(), String> {
    if target.exists() {
        if !target.is_dir() {
            return Err(format!(
                "refusing to write: '{}' already exists and is not a directory",
                target.display()
            ));
        }
        let mut read_dir = fs::read_dir(target).map_err(|e| {
            format!("failed to inspect directory '{}': {e}", target.display())
        })?;
        if read_dir.next().is_some() {
            return Err(format!(
                "refusing to scaffold into non-empty directory '{}': specify a new or empty project directory",
                target.display()
            ));
        }
        Ok(())
    } else {
        fs::create_dir_all(target)
            .map_err(|e| format!("failed to create directory '{}': {e}", target.display()))
    }
}

pub fn sanitize_project_name(raw: &str) -> String {
    let mut out = String::new();
    for ch in raw.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
        } else if (ch == '-' || ch == '_' || ch == ' ') && !out.ends_with('-') && !out.is_empty() {
            out.push('-');
        }
    }
    while out.ends_with('-') {
        out.pop();
    }
    if out.is_empty() || out.chars().next().is_some_and(|c| c.is_ascii_digit()) {
        format!("nautical-app-{out}").trim_end_matches('-').to_string()
    } else {
        out
    }
}

fn rust_files(name: &str) -> Vec<(String, String)> {
    let cargo_toml = format!(
        r#"[package]
name = "{name}"
version = "0.1.0"
edition = "2021"

[dependencies]
# Zero external dependencies for offline-first local development.
"#
    );

    let main_rs = format!(
        r#"use std::env;
use std::io::{{Read, Write}};
use std::net::TcpListener;

const DEFAULT_BIND: &str = "127.0.0.1:8080";

fn build_response(app_name: &str) -> String {{
    let body = format!("{{{{\"app\":\"{{app_name}}\",\"status\":\"ok\",\"bind\":\"loopback\"}}}}\n");
    format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {{}}\r\nConnection: close\r\n\r\n{{body}}",
        body.len()
    )
}}

fn main() -> std::io::Result<()> {{
    let bind = env::var("BIND_ADDR").unwrap_or_else(|_| DEFAULT_BIND.to_string());
    let listener = TcpListener::bind(&bind)?;
    println!("{name} listening on http://{{bind}} (loopback-only default, no telemetry)");

    for stream in listener.incoming() {{
        let mut stream = stream?;
        let mut buf = [0u8; 1024];
        let _ = stream.read(&mut buf);
        let response = build_response("{name}");
        stream.write_all(response.as_bytes())?;
    }}
    Ok(())
}}

#[cfg(test)]
mod tests {{
    use super::*;

    #[test]
    fn default_bind_is_loopback() {{
        assert!(DEFAULT_BIND.starts_with("127.0.0.1:"));
    }}

    #[test]
    fn builds_valid_http_response() {{
        let resp = build_response("{name}");
        assert!(resp.starts_with("HTTP/1.1 200 OK\r\n"));
        assert!(resp.contains("\"status\":\"ok\""));
    }}
}}
"#
    );

    let gitignore = "/target\n";
    let readme = format!(
        r#"# {name}

Offline-first Rust starter generated by `nautical-workbench`.

## Safety Defaults
- Binds to `127.0.0.1:8080` (loopback only).
- Zero external crate dependencies, zero telemetry, no elevated privileges.

## Commands
```sh
cargo test --offline
cargo run --offline
```
"#
    );

    vec![
        ("Cargo.toml".to_string(), cargo_toml),
        ("src/main.rs".to_string(), main_rs),
        (".gitignore".to_string(), gitignore.to_string()),
        ("README.md".to_string(), readme),
    ]
}

fn python_files(project_name: &str, pkg: &str) -> Vec<(String, String)> {
    let pyproject = format!(
        r#"[project]
name = "{project_name}"
version = "0.1.0"
description = "Offline-first loopback Python starter generated by nautical-workbench"
requires-python = ">=3.11"
dependencies = []

[tool.uv]
managed = false
"#
    );

    let init_py = format!("\"\"\"{project_name} package.\"\"\"\n\n__version__ = \"0.1.0\"\n");

    let app_py = format!(
        r#"from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def health_payload() -> dict:
    return {{
        "app": "{project_name}",
        "status": "ok",
        "bind": "loopback",
        "telemetry": False,
    }}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = (json.dumps(health_payload()) + "\n").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{{self.address_string()}}] " + fmt % args)


def main() -> None:
    host = os.environ.get("BIND_HOST", DEFAULT_HOST)
    port = int(os.environ.get("BIND_PORT", str(DEFAULT_PORT)))
    server = HTTPServer((host, port), Handler)
    print(f"{project_name} listening on http://{{host}}:{{port}} (loopback-only default)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
"#
    );

    let test_py = format!(
        r#"import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from {pkg}.app import DEFAULT_HOST, health_payload


class AppTests(unittest.TestCase):
    def test_loopback_default(self) -> None:
        self.assertEqual(DEFAULT_HOST, "127.0.0.1")

    def test_health_payload(self) -> None:
        payload = health_payload()
        self.assertEqual(payload["status"], "ok")
        self.assertFalse(payload["telemetry"])


if __name__ == "__main__":
    unittest.main()
"#
    );

    let gitignore = "__pycache__/\n.venv/\n*.pyc\n";
    let readme = format!(
        r#"# {project_name}

Offline-first Python starter generated by `nautical-workbench`.

## Safety Defaults
- Uses Python standard library only (zero downloads required).
- Binds to `127.0.0.1:8000` (loopback only), no telemetry, no elevated privileges.

## Commands
```sh
python3 -m unittest discover -s tests
PYTHONPATH=src python3 -m {pkg}.app
```

With `uv` (offline virtualenv):
```sh
uv venv --offline
```
"#
    );

    vec![
        ("pyproject.toml".to_string(), pyproject),
        (format!("src/{pkg}/__init__.py"), init_py),
        (format!("src/{pkg}/app.py"), app_py),
        ("tests/test_app.py".to_string(), test_py),
        (".gitignore".to_string(), gitignore.to_string()),
        ("README.md".to_string(), readme),
    ]
}

fn web_files(project_name: &str) -> Vec<(String, String)> {
    let index_html = format!(
        r#"<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{project_name}</title>
  <link rel="stylesheet" href="./styles.css">
</head>
<body>
  <main class="card">
    <h1>{project_name}</h1>
    <p>Offline-first local web starter from Nautical Workbench.</p>
    <ul>
      <li>Loopback-only dev server (<code>127.0.0.1:8080</code>)</li>
      <li>Zero external CDNs and zero telemetry</li>
    </ul>
    <button id="ping-btn" type="button">Check local script</button>
    <p id="status" aria-live="polite"></p>
  </main>
  <script src="./app.js" defer></script>
</body>
</html>
"#
    );

    let styles_css = r#":root {
  color-scheme: light dark;
  font-family: system-ui, sans-serif;
}
body {
  margin: 0;
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 1.5rem;
}
.card {
  max-width: 36rem;
  width: 100%;
  padding: 1.5rem;
  border: 1px solid #6666;
  border-radius: 0.75rem;
}
button {
  padding: 0.5rem 0.9rem;
  cursor: pointer;
}
"#;

    let app_js = r#"document.getElementById("ping-btn")?.addEventListener("click", () => {
  const status = document.getElementById("status");
  if (status) {
    status.textContent = "Local JavaScript active (no external network requests).";
  }
});
"#;

    let serve_py = r#"from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os

HOST = os.environ.get("BIND_HOST", "127.0.0.1")
PORT = int(os.environ.get("BIND_PORT", "8080"))

if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), SimpleHTTPRequestHandler)
    print(f"Serving local static files at http://{HOST}:{PORT} (loopback only)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
"#;

    let server_mjs = r#"import http from "node:http";
import fs from "node:fs";
import path from "node:path";

const HOST = process.env.BIND_HOST || "127.0.0.1";
const PORT = Number(process.env.BIND_PORT || "8080");
const ROOT = process.cwd();
const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
};

const server = http.createServer((req, res) => {
  const reqPath = (req.url || "/").split("?")[0];
  const rel = reqPath === "/" ? "index.html" : reqPath.replace(/^\/+/, "");
  const full = path.resolve(ROOT, rel);
  if (!full.startsWith(ROOT + path.sep) && full !== path.join(ROOT, "index.html")) {
    res.writeHead(403);
    res.end("Forbidden\n");
    return;
  }
  fs.readFile(full, (err, data) => {
    if (err) {
      res.writeHead(404);
      res.end("Not found\n");
      return;
    }
    const ext = path.extname(full);
    res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
    res.end(data);
  });
});

server.listen(PORT, HOST, () => {
  console.log(`Serving local static files at http://${HOST}:${PORT} (loopback only)`);
});
"#;

    let package_json = format!(
        r#"{{
  "name": "{project_name}",
  "version": "0.1.0",
  "private": true,
  "scripts": {{
    "dev": "node server.mjs"
  }}
}}
"#
    );

    let gitignore = "node_modules/\n";
    let readme = format!(
        r#"# {project_name}

Offline-first static web starter generated by `nautical-workbench`.

## Safety Defaults
- Both `serve.py` and `server.mjs` bind strictly to `127.0.0.1:8080`.
- Zero external CDN assets, zero analytics, zero telemetry.

## Commands
```sh
python3 serve.py
# or
node server.mjs
```
"#
    );

    vec![
        ("index.html".to_string(), index_html),
        ("styles.css".to_string(), styles_css.to_string()),
        ("app.js".to_string(), app_js.to_string()),
        ("serve.py".to_string(), serve_py.to_string()),
        ("server.mjs".to_string(), server_mjs.to_string()),
        ("package.json".to_string(), package_json),
        (".gitignore".to_string(), gitignore.to_string()),
        ("README.md".to_string(), readme),
    ]
}

fn compose_files(project_name: &str) -> Vec<(String, String)> {
    let compose_yaml = format!(
        r#"services:
  app:
    build:
      context: .
      dockerfile: Containerfile
    container_name: {project_name}-app
    ports:
      # Loopback-only binding: never exposes the container to LAN interfaces by default.
      - "127.0.0.1:8080:8080"
    environment:
      - BIND_HOST=0.0.0.0
      - BIND_PORT=8080
      - DO_NOT_TRACK=1
    read_only: true
    tmpfs:
      - /tmp:noexec,nosuid,size=16m
    cap_drop:
      - ALL
    security_opt:
      - no-new-privileges:true
    restart: "no"
"#
    );

    let containerfile = r#"FROM python:3.12-slim

# Run as an unprivileged user inside the container.
RUN useradd --create-home --shell /usr/sbin/nologin appuser

WORKDIR /app
COPY app/server.py /app/server.py

USER appuser
EXPOSE 8080

CMD ["python3", "/app/server.py"]
"#;

    let server_py = format!(
        r#"from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os

HOST = os.environ.get("BIND_HOST", "127.0.0.1")
PORT = int(os.environ.get("BIND_PORT", "8080"))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        payload = json.dumps({{"app": "{project_name}", "status": "ok", "privileged": False}}) + "\n"
        data = payload.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    server = HTTPServer((HOST, PORT), Handler)
    print(f"{project_name} container listening on {{HOST}}:{{PORT}} (host port bound to 127.0.0.1:8080)")
    server.serve_forever()
"#
    );

    let env_example = "BIND_PORT=8080\nDO_NOT_TRACK=1\n";
    let gitignore = ".env\n__pycache__/\n";

    let readme = format!(
        r#"# {project_name} (Local Compose Starter)

Loopback-only, least-privilege container starter generated by `nautical-workbench`.

## Security Defaults
- Host port is bound strictly to `127.0.0.1:8080` (loopback only).
- Container runs as unprivileged user `appuser`.
- `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`.
- No Docker socket mount, no `--privileged`, no host networking, no telemetry.

## Docker Privilege Warning
> **WARNING**: `dockerd` runs as `root` on the host. Adding your user account to
> the `docker` group grants **root-equivalent** privileges on the host (any user who
> can talk to `/var/run/docker.sock` can bind-mount `/` and obtain root).
> - Never mount `/var/run/docker.sock` into application containers.
> - Keep `docker.service` disabled when not actively in use.
> - Prefer rootless **Podman** when you do not specifically require Docker Engine.

## Running with Podman Compose (Recommended Rootless Option)
If you have installed `podman` and `podman-compose` from Arch repositories:
```sh
podman compose -f compose.yaml up --build
```
Verify locally:
```sh
curl http://127.0.0.1:8080/
```
Stop and remove:
```sh
podman compose -f compose.yaml down
```

## Running with Docker Compose (Included in Nautical Target Image)
Nautical ships `docker`, `docker-compose`, and `docker-buildx`. Ensure you
understand the Docker privilege warning above before starting `docker.service`:
```sh
docker compose -f compose.yaml up --build
```
Stop and remove:
```sh
docker compose -f compose.yaml down
```
"#
    );

    vec![
        ("compose.yaml".to_string(), compose_yaml),
        ("Containerfile".to_string(), containerfile.to_string()),
        ("app/server.py".to_string(), server_py),
        (".env.example".to_string(), env_example.to_string()),
        (".gitignore".to_string(), gitignore.to_string()),
        ("README.md".to_string(), readme),
    ]
}

pub fn render_create_result(res: &CreateResult) -> String {
    let mut out = String::new();
    out.push_str(&format!(
        "Created '{}' starter '{}' in {}\n",
        res.template.as_str(),
        res.project_name,
        res.root.display()
    ));
    out.push_str("Files:\n");
    for f in &res.files {
        out.push_str(&format!("  - {}\n", f.display()));
    }
    out.push_str("Next steps:\n");
    for step in &res.next_steps {
        out.push_str(&format!("  {step}\n"));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sanitizes_project_names() {
        assert_eq!(sanitize_project_name("My App!"), "my-app");
        assert_eq!(sanitize_project_name("123app"), "nautical-app-123app");
        assert_eq!(sanitize_project_name("demo_api"), "demo-api");
    }

    #[test]
    fn compose_template_enforces_loopback_and_warns_about_docker_privileges() {
        let files = compose_files("sample-stack");
        let compose = files.iter().find(|(p, _)| p == "compose.yaml").unwrap();
        let readme = files.iter().find(|(p, _)| p == "README.md").unwrap();
        assert!(compose.1.contains("127.0.0.1:8080:8080"));
        assert!(compose.1.contains("no-new-privileges:true"));
        assert!(compose.1.contains("cap_drop:"));
        assert!(readme.1.contains("root-equivalent"));
        assert!(readme.1.contains("podman compose"));
        assert!(readme.1.contains("docker compose"));
    }
}
