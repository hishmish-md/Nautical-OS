#!/usr/bin/env python3
"""Render a standalone offline HTML prompt and personality workbench for Nautical.

Reads the real shipped defaults and limits from the assistant sources and
writes a single self-contained HTML file with inline CSS, SVG, and JS.
No external resources, network calls, storage, downloads, or clipboard access.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import stat
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
ASSISTANT_DIR = REPO_ROOT / "assistant"

MAX_SOURCE_BYTES = 512 * 1024

EXPECTED_ENDPOINT = "http://127.0.0.1:8787/v1"
EXPECTED_MODEL = "nautical"

PERSONALITY_ORDER = (
    "professional",
    "concise",
    "conversational",
    "educational",
    "custom",
)

PERSONALITY_DESCRIPTIONS = {
    "professional": "Balanced, direct English for everyday system checks and clear reporting.",
    "concise": "Short technical phrasing suited to quick status and triage checks.",
    "conversational": "Warm, approachable wording while keeping observed facts clear.",
    "educational": "Step-by-step explanation of concepts, manuals, and observed evidence.",
    "custom": "Dedicated user file for a tailored voice without editing packaged presets.",
}

SCOPE_LABELS = {
    "read:system": "System",
    "read:packages": "Packages",
    "read:services": "Services",
    "read:logs": "Logs",
    "read:storage": "Storage",
    "read:hardware": "Hardware",
    "read:desktop": "Desktop",
    "read:containers": "Containers",
    "read:docs": "Documentation",
    "read:memory": "Memory",
    "propose:maintenance": "Maintenance Preview",
    "verify:maintenance": "Maintenance Verify",
}


def _is_plain_entry(meta: os.stat_result) -> bool:
    return not bool(getattr(meta, "st_file_attributes", 0) & 0x400)


def _validate_local_path(path: Path) -> None:
    raw = str(path)
    if not raw or raw.startswith(("\\\\", "//")):
        raise ValueError(f"Path must be a local filesystem path ({path.name})")
    if os.name == "nt":
        if path.drive.startswith("\\\\"):
            raise ValueError("UNC paths are not allowed")
        rest = raw[len(path.drive) :]
        if ":" in rest:
            raise ValueError("Alternate data streams are not allowed")


def _validate_local_directory(path: Path) -> None:
    _validate_local_path(path)
    resolved_chain = path if path.is_absolute() else (Path.cwd() / path)
    for parent in reversed((resolved_chain, *resolved_chain.parents)):
        meta = parent.lstat()
        if not _is_plain_entry(meta) or not stat.S_ISDIR(meta.st_mode):
            raise ValueError(f"Expected a plain local directory ({parent.name})")


def _read_regular_text(path: Path, max_bytes: int = MAX_SOURCE_BYTES) -> str:
    _validate_local_path(path)
    _validate_local_directory(path.parent)
    meta = path.lstat()
    if not _is_plain_entry(meta) or not stat.S_ISREG(meta.st_mode):
        raise ValueError(f"Expected a regular local file ({path.name})")
    if meta.st_size <= 0 or meta.st_size > max_bytes:
        raise ValueError(f"File size out of range for {path.name} ({meta.st_size} bytes)")
    with path.open("rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) != meta.st_size:
        raise ValueError(f"File changed while reading ({path.name})")
    return raw.decode("utf-8")


def _extract_int(text: str, pattern: str, label: str) -> int:
    match = re.search(pattern, text, re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError(f"Could not confirm {label} in assistant sources")
    return int(match.group(1))


def _extract_range(text: str, pattern: str, label: str) -> tuple[int, int]:
    match = re.search(pattern, text, re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError(f"Could not confirm {label} in assistant sources")
    return int(match.group(1)), int(match.group(2))


def _extract_string(text: str, pattern: str, label: str) -> str:
    match = re.search(pattern, text, re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError(f"Could not confirm {label} in assistant sources")
    return match.group(1)


def _extract_personalities(actions_src: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for name in PERSONALITY_ORDER:
        pattern = rf'"personalities/{re.escape(name)}\.md",\s*\n?\s*"([^"]+)"'
        match = re.search(pattern, actions_src, re.MULTILINE)
        if not match:
            raise ValueError(f"Missing packaged personality '{name}' in actions.rs")
        raw_text = match.group(1).replace("\\n", "\n").strip()
        found[name] = raw_text
    return found


def _extract_registry(protocol_src: str) -> list[dict[str, Any]]:
    spec_re = re.compile(
        r'spec!\(\s*(\w+),\s*"([^"]+)",\s*"([^"]+)",\s*"([^"]+)",\s*(.*?)\s*\)',
        re.DOTALL,
    )
    operations: list[dict[str, Any]] = []
    for match in spec_re.finditer(protocol_src):
        decisions = re.findall(r'"([^"]+)"', match.group(5))
        operations.append(
            {
                "name": match.group(2),
                "args": match.group(3),
                "scope": match.group(4),
                "scope_label": SCOPE_LABELS.get(match.group(4), match.group(4)),
                "decisions": decisions,
            }
        )
    if len(operations) != 19:
        raise ValueError(f"Expected 19 operations in protocol.rs, found {len(operations)}")
    return operations


def load_assistant_model(assistant_dir: Path = ASSISTANT_DIR) -> dict[str, Any]:
    """Read and cross-check all shipped defaults, limits, and contracts."""
    master_text = _read_regular_text(assistant_dir / "packaging" / "master.md").strip()
    prefs_toml_raw = _read_regular_text(assistant_dir / "packaging" / "preferences.toml")
    policy_toml_raw = _read_regular_text(assistant_dir / "packaging" / "assistant-policy.toml")
    live_policy_raw = _read_regular_text(assistant_dir / "packaging" / "live-policy.toml")

    config_src = _read_regular_text(assistant_dir / "src" / "config.rs")
    actions_src = _read_regular_text(assistant_dir / "src" / "actions.rs")
    engine_src = _read_regular_text(assistant_dir / "src" / "engine.rs")
    window_src = _read_regular_text(assistant_dir / "src" / "window.rs")
    protocol_src = _read_regular_text(assistant_dir / "src" / "protocol.rs")

    prefs_parsed = tomllib.loads(prefs_toml_raw)
    policy_parsed = tomllib.loads(policy_toml_raw)
    live_policy_parsed = tomllib.loads(live_policy_raw)

    endpoint = str(prefs_parsed["endpoint"])
    model_alias = str(prefs_parsed["model"])
    if endpoint != EXPECTED_ENDPOINT or model_alias != EXPECTED_MODEL:
        raise ValueError("Packaged endpoint or model alias does not match built-in defaults")

    master_char_limit = _extract_int(
        config_src, r"limit\(&model_safe\(&master\),\s*(\d+)\)", "master char limit"
    )
    personality_char_limit = _extract_int(
        config_src, r"limit\(&model_safe\(&personality\),\s*(\d+)\)", "personality char limit"
    )
    master_max_bytes = _extract_int(
        config_src, r'read_optional\(&self\.config\.join\("master\.md"\),\s*(\d+)\)', "master file limit"
    )
    personality_max_bytes = _extract_int(
        config_src,
        r'join\(format!\("\{\}\.md",\s*prefs\.personality\)\),\s*(\d+)',
        "personality file limit",
    )
    prefs_max_bytes = _extract_int(
        config_src, r"read_optional\(&file,\s*(\d+)\)", "preferences file limit"
    )
    display_name_max_chars = _extract_int(
        config_src, r"name\.chars\(\)\.count\(\)\s*<=\s*(\d+)", "desktop display name limit"
    )

    timeout_min, timeout_max = _extract_range(
        config_src, r"\((\d+)\.\.=(\d+)\)\.contains\(&pref\.timeout_seconds\)", "timeout_seconds range"
    )
    tools_min, tools_max = _extract_range(
        config_src, r"\((\d+)\.\.=(\d+)\)\.contains\(&pref\.max_tools\)", "max_tools range"
    )
    ctx_min, ctx_max = _extract_range(
        config_src, r"\((\d+)\.\.=(\d+)\)\.contains\(&pref\.context_length\)", "context_length range"
    )
    default_ctx = _extract_int(
        config_src, r"context_length:\s*(\d+),", "default context_length"
    )

    template_overhead = _extract_int(window_src, r"const TEMPLATE:\s*usize\s*=\s*(\d+);", "window TEMPLATE")
    role_overhead = _extract_int(window_src, r"const ROLE:\s*usize\s*=\s*(\d+);", "window ROLE")
    out_min, out_max = _extract_range(window_src, r"\.clamp\((\d+),\s*(\d+)\)", "window output clamp")
    tool_reserve = _extract_int(
        engine_src, r"let reserve = if specs\.is_empty\(\) \{ 0 \} else \{ (\d+) \};", "tool reserve"
    )

    chat_only_contract = _extract_string(
        engine_src,
        r'\("(You have no tools\.[^"]+)"\.to_owned\(\),\s*0\)',
        "chat_only contract",
    )
    assistant_contract_template = _extract_string(
        engine_src,
        r'"(Return JSON with decision, operation, arguments, summary\.[^"]+)"',
        "assistant contract template",
    )
    manual_rule = _extract_string(
        engine_src,
        r'"( Omit installed_version unless observed\.[^"]+)"',
        "manual rule suffix",
    )

    personalities = _extract_personalities(actions_src)
    operations = _extract_registry(protocol_src)

    return {
        "defaults": {
            "endpoint": endpoint,
            "model": model_alias,
            "personality": str(prefs_parsed["personality"]),
            "memory": bool(prefs_parsed["memory"]),
            "retrieval": bool(prefs_parsed["retrieval"]),
            "timeout_seconds": int(prefs_parsed["timeout_seconds"]),
            "max_tools": int(prefs_parsed["max_tools"]),
            "chat_only": bool(prefs_parsed["chat_only"]),
            "context_length_default": default_ctx,
            "display_name_default": "Nautical",
        },
        "limits": {
            "master_chars": master_char_limit,
            "personality_chars": personality_char_limit,
            "master_bytes": master_max_bytes,
            "personality_bytes": personality_max_bytes,
            "prefs_bytes": prefs_max_bytes,
            "display_name_chars": display_name_max_chars,
            "timeout_min": timeout_min,
            "timeout_max": timeout_max,
            "max_tools_min": tools_min,
            "max_tools_max": tools_max,
            "context_min": ctx_min,
            "context_max": ctx_max,
            "template_overhead": template_overhead,
            "role_overhead": role_overhead,
            "output_min": out_min,
            "output_max": out_max,
            "tool_reserve": tool_reserve,
        },
        "master_default": master_text,
        "personalities": [
            {
                "id": pid,
                "file": f"personalities/{pid}.md",
                "text": personalities[pid],
                "description": PERSONALITY_DESCRIPTIONS[pid],
            }
            for pid in PERSONALITY_ORDER
        ],
        "contracts": {
            "chat_only": chat_only_contract,
            "assistant_template": assistant_contract_template,
            "manual_rule": manual_rule,
        },
        "policy": {
            "path": "/etc/nautical/assistant-policy.toml",
            "installed_restart_services": list(policy_parsed.get("restart_services", [])),
            "installed_package_actions": bool(policy_parsed.get("package_actions", False)),
            "installed_online_manuals": bool(policy_parsed.get("allow_online_manuals", False)),
            "live_restart_services": list(live_policy_parsed.get("restart_services", [])),
            "live_package_actions": bool(live_policy_parsed.get("package_actions", False)),
        },
        "operations": operations,
    }


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def safe_json_for_script(payload: Any) -> str:
    """Serialize JSON safely for embedding inside a <script> element."""
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _icon(name: str, size: int = 18) -> str:
    paths = {
        "compass": (
            '<circle cx="12" cy="12" r="9"/>'
            '<polygon points="12,5.5 13.8,10.2 18.5,12 13.8,13.8 12,18.5 10.2,13.8 5.5,12 10.2,10.2"/>'
        ),
        "sun": (
            '<circle cx="12" cy="12" r="4"/>'
            '<path d="M12 2.5v2.2M12 19.3v2.2M4.7 4.7l1.6 1.6M17.7 17.7l1.6 1.6'
            'M2.5 12h2.2M19.3 12h2.2M4.7 19.3l1.6-1.6M17.7 6.3l1.6-1.6"/>'
        ),
        "moon": '<path d="M19.5 14.2A7.8 7.8 0 0 1 9.8 4.5a7.8 7.8 0 1 0 9.7 9.7z"/>',
        "shield": (
            '<path d="M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3z"/>'
            '<path d="M9.2 12.2l1.9 1.9 3.8-4.1"/>'
        ),
        "sliders": (
            '<path d="M4 6h16M4 12h16M4 18h16"/>'
            '<circle cx="9" cy="6" r="2" fill="currentColor"/>'
            '<circle cx="15" cy="12" r="2" fill="currentColor"/>'
            '<circle cx="10" cy="18" r="2" fill="currentColor"/>'
        ),
        "terminal": (
            '<rect x="3" y="4.5" width="18" height="15" rx="2"/>'
            '<path d="M7 10l3 2.5L7 15M12.5 15H17"/>'
        ),
        "doc": (
            '<path d="M6 3.5h8l4 4v13H6z"/>'
            '<path d="M14 3.5v4h4M9 11.5h6M9 15h6"/>'
        ),
        "lock": (
            '<rect x="5" y="10.5" width="14" height="10" rx="2"/>'
            '<path d="M8.5 10.5V7.8a3.5 3.5 0 0 1 7 0v2.7"/>'
        ),
    }
    inner = paths[name]
    return (
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" '
        'fill="none" stroke="currentColor" stroke-width="1.7" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{inner}</svg>"
    )


def _brand_mark() -> str:
    return (
        '<svg class="brand-mark" width="38" height="38" viewBox="0 0 40 40" '
        'fill="none" aria-hidden="true">'
        '<rect x="2" y="2" width="36" height="36" rx="9" stroke="currentColor" '
        'stroke-opacity="0.28" stroke-width="1.4"/>'
        '<circle cx="20" cy="20" r="12" stroke="currentColor" stroke-width="1.5"/>'
        '<path d="M20 6v4M20 30v4M6 20h4M30 20h4" stroke="currentColor" '
        'stroke-width="1.4" stroke-linecap="round"/>'
        '<polygon points="20,10.5 22.8,17.2 29.5,20 22.8,22.8 20,29.5 17.2,22.8 10.5,20 17.2,17.2" '
        'fill="currentColor" fill-opacity="0.16" stroke="currentColor" stroke-width="1.3" '
        'stroke-linejoin="round"/>'
        '<circle cx="20" cy="20" r="2.1" fill="currentColor"/>'
        "</svg>"
    )


def _hero_chart_ornament() -> str:
    return (
        '<svg class="hero-ornament" viewBox="0 0 360 120" fill="none" aria-hidden="true">'
        '<path d="M12 96 Q90 78 180 86 T348 74" stroke="currentColor" stroke-opacity="0.22" '
        'stroke-width="1.2"/>'
        '<path d="M12 108 Q100 94 190 100 T348 90" stroke="currentColor" stroke-opacity="0.14" '
        'stroke-width="1.1"/>'
        '<circle cx="288" cy="48" r="34" stroke="currentColor" stroke-opacity="0.18" '
        'stroke-width="1.2" stroke-dasharray="3 4"/>'
        '<circle cx="288" cy="48" r="20" stroke="currentColor" stroke-opacity="0.24" '
        'stroke-width="1.2"/>'
        '<path d="M288 18v8M288 70v8M258 48h8M310 48h8" stroke="currentColor" '
        'stroke-opacity="0.28" stroke-width="1.2" stroke-linecap="round"/>'
        '<polygon points="288,32 292,44 304,48 292,52 288,64 284,52 272,48 284,44" '
        'stroke="currentColor" stroke-opacity="0.34" stroke-width="1.2" fill="none"/>'
        "</svg>"
    )


def _render_operations_groups(operations: list[dict[str, Any]]) -> str:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for op in operations:
        grouped.setdefault(op["scope"], []).append(op)

    blocks: list[str] = []
    for scope, ops in grouped.items():
        label = SCOPE_LABELS.get(scope, scope)
        items = "".join(
            f'<li><code>{esc(op["name"])}</code> '
            f'<span class="op-dec">{esc(", ".join(op["decisions"]))}</span></li>'
            for op in ops
        )
        blocks.append(
            '<div class="scope-group">'
            f'<div class="scope-head"><span class="scope-title">{esc(label)}</span>'
            f'<code class="scope-code">{esc(scope)}</code></div>'
            f'<ul class="op-list">{items}</ul>'
            "</div>"
        )
    return "".join(blocks)


def render_html(model: dict[str, Any]) -> str:
    """Render the complete self-contained HTML workbench."""
    defaults = model["defaults"]
    limits = model["limits"]
    policy = model["policy"]
    operations = model["operations"]
    personalities = model["personalities"]

    csp = (
        "default-src 'none'; "
        "style-src 'unsafe-inline'; "
        "script-src 'unsafe-inline'; "
        "base-uri 'none'; "
        "form-action 'none'"
    )

    personality_options = "".join(
        f'<option value="{esc(p["id"])}"{" selected" if p["id"] == defaults["personality"] else ""}>'
        f'{esc(p["id"])} ({esc(p["file"])})</option>'
        for p in personalities
    )

    default_personality_text = next(
        p["text"] for p in personalities if p["id"] == defaults["personality"]
    )
    default_personality_desc = next(
        p["description"] for p in personalities if p["id"] == defaults["personality"]
    )

    restart_list = (
        ", ".join(policy["installed_restart_services"])
        if policy["installed_restart_services"]
        else "none"
    )

    initial_prefs_toml = "\n".join(
        [
            "# User preferences at ~/.config/nautical/assistant/preferences.toml",
            "# Merge these lines into any existing file so other local settings remain intact.",
            f'endpoint = "{defaults["endpoint"]}"',
            f'model = "{defaults["model"]}"',
            f'personality = "{defaults["personality"]}"',
            f'memory = {"true" if defaults["memory"] else "false"}',
            f'retrieval = {"true" if defaults["retrieval"] else "false"}',
            f'timeout_seconds = {defaults["timeout_seconds"]}',
            f'max_tools = {defaults["max_tools"]}',
            "# context_length is omitted so runtime settings apply, falling back to 4096.",
            f'chat_only = {"true" if defaults["chat_only"] else "false"}',
        ]
    )

    initial_prompt_show = (
        f'Assistant display name: "{defaults["display_name_default"]}".\n'
        f'{model["master_default"]}\n'
        f"{default_personality_text}"
    )

    initial_contract = (
        model["contracts"]["assistant_template"]
        .replace("{signatures}", "[per-question subset of enabled operations, up to 12]")
        .replace("{scopes}", "[matching permission scopes]")
        .replace("{style}", defaults["personality"])
        .replace("{manual_rule}", model["contracts"]["manual_rule"])
    )

    data_json = safe_json_for_script(model)
    ops_grid_html = _render_operations_groups(operations)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="color-scheme" content="light dark">
<title>Nautical Assistant Preferences Workbench</title>
<style>
:root {{
  color-scheme: light;
  --paper: #f7faff;
  --surface: #ffffff;
  --surface-tint: #edf4fc;
  --ink: #0f233d;
  --muted: #46607c;
  --faint: #5c748f;
  --accent: #1854a8;
  --accent-soft: #e4effc;
  --border: #d3e1ef;
  --border-strong: #a9c0d8;
  --warn-bg: #fdf7eb;
  --warn-border: #dfc28a;
  --warn-ink: #6a4208;
  --warn-bar: #c47d1a;
  --danger-bg: #fdf1f3;
  --danger-border: #e5b7bf;
  --danger-ink: #841e2e;
  --danger-bar: #b63649;
  --ok-bg: #ebf7f1;
  --ok-border: #a8d8c1;
  --ok-ink: #14583c;
  --horizon-top: #0b1e39;
  --horizon-mid: #143662;
  --horizon-bot: #1e4d82;
  --focus: #1d5fc4;
  --radius: 11px;
  --radius-sm: 7px;
  --font-sans: "Segoe UI Variable", "Segoe UI", -apple-system, BlinkMacSystemFont, "Inter", Roboto, Arial, sans-serif;
  --font-mono: "Cascadia Mono", "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
}}

:root[data-theme="twilight"] {{
  color-scheme: dark;
  --paper: #07111f;
  --surface: #0d1c31;
  --surface-tint: #132844;
  --ink: #edf4fc;
  --muted: #a6bdd7;
  --faint: #849eb9;
  --accent: #7ec0ff;
  --accent-soft: #153154;
  --border: #1e3757;
  --border-strong: #355882;
  --warn-bg: #22190c;
  --warn-border: #6c4f1d;
  --warn-ink: #f4d08c;
  --warn-bar: #e3a748;
  --danger-bg: #271319;
  --danger-border: #723240;
  --danger-ink: #f8b3be;
  --danger-bar: #e56b7c;
  --ok-bg: #0e261d;
  --ok-border: #256048;
  --ok-ink: #9be2c1;
  --horizon-top: #050c17;
  --horizon-mid: #0b1b33;
  --horizon-bot: #132f55;
  --focus: #ffce87;
}}

*, *::before, *::after {{ box-sizing: border-box; }}

html {{
  background: var(--paper);
  color: var(--ink);
  font-family: var(--font-sans);
  font-size: 16px;
  line-height: 1.56;
  scroll-behavior: smooth;
  -webkit-text-size-adjust: 100%;
  text-size-adjust: 100%;
}}

body {{
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  min-width: 0;
}}

.skip-link {{
  position: absolute;
  left: -9999px;
  top: 0;
  background: var(--accent);
  color: #ffffff;
  padding: 0.6rem 1rem;
  font-weight: 600;
  text-decoration: none;
  z-index: 100;
}}
.skip-link:focus {{
  left: 1rem;
  top: 0.75rem;
  max-width: calc(100vw - 2rem);
  border-radius: var(--radius-sm);
}}

:focus-visible {{
  outline: 2.5px solid var(--focus);
  outline-offset: 2.5px;
}}

.icon {{ flex-shrink: 0; vertical-align: -0.16em; }}
.icon-sun {{ display: none; }}
:root[data-theme="twilight"] .icon-sun {{ display: inline-flex; }}
:root[data-theme="twilight"] .icon-moon {{ display: none; }}

.mast {{
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
}}

.mast-inner {{
  max-width: 1180px;
  margin: 0 auto;
  padding: 0.65rem 1.25rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}}

.mast-brand {{
  display: flex;
  align-items: center;
  gap: 0.65rem;
  color: var(--ink);
  font-weight: 650;
  font-size: 0.96rem;
  letter-spacing: -0.01em;
  min-width: 0;
}}

.brand-mark {{ color: var(--accent); flex-shrink: 0; }}

.nav-links {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.3rem;
  min-width: 0;
  max-width: 100%;
}}

.nav-links a {{
  color: var(--muted);
  text-decoration: none;
  font-size: 0.87rem;
  font-weight: 500;
  padding: 0.36rem 0.65rem;
  border-radius: var(--radius-sm);
}}
.nav-links a:hover {{
  background: var(--surface-tint);
  color: var(--ink);
}}
.nav-links a[aria-current="location"] {{
  background: var(--accent-soft);
  color: var(--accent);
}}

.theme-btn {{
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  border: 1px solid var(--border-strong);
  background: var(--surface-tint);
  color: var(--ink);
  font: inherit;
  font-size: 0.84rem;
  font-weight: 550;
  padding: 0.38rem 0.72rem;
  border-radius: var(--radius-sm);
  cursor: pointer;
}}
.theme-btn:hover {{ border-color: var(--accent); }}

.hero {{
  background: linear-gradient(150deg, var(--horizon-top) 0%, var(--horizon-mid) 56%, var(--horizon-bot) 100%);
  color: #f0f6fd;
  border-bottom: 1px solid var(--border);
}}

.hero-inner {{
  max-width: 1180px;
  margin: 0 auto;
  padding: 2rem 1.25rem 1.85rem;
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 1.25rem;
  align-items: center;
}}

.hero-inner > * {{
  min-width: 0;
}}

.hero-eyebrow {{
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 0.8rem;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: #b7d6f7;
  margin-bottom: 0.45rem;
}}

.hero h1 {{
  margin: 0 0 0.55rem;
  font-size: clamp(1.5rem, 2.7vw, 2.05rem);
  line-height: 1.2;
  letter-spacing: -0.02em;
  overflow-wrap: break-word;
}}

.hero p {{
  margin: 0;
  max-width: 68ch;
  color: #d6e6f7;
  font-size: 0.96rem;
  overflow-wrap: break-word;
}}

.hero-ornament {{
  width: 280px;
  height: auto;
  color: #b7d6f7;
}}

.shell {{
  max-width: 1180px;
  margin: 0 auto;
  padding: 1.5rem 1.25rem 3.5rem;
  display: flex;
  flex-direction: column;
  gap: 1.65rem;
}}

.notice {{
  display: flex;
  gap: 0.75rem;
  align-items: flex-start;
  padding: 0.85rem 1rem;
  border-radius: var(--radius);
  border: 1px solid var(--border);
  background: var(--surface);
  font-size: 0.92rem;
  min-width: 0;
}}
.notice > div {{
  min-width: 0;
  overflow-wrap: break-word;
}}
.notice-warn {{
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}}
.notice-danger {{
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-ink);
}}
.notice-ok {{
  background: var(--ok-bg);
  border-color: var(--ok-border);
  color: var(--ok-ink);
}}
.notice-info {{
  background: var(--surface-tint);
  border-color: var(--border-strong);
  color: var(--ink);
}}

.section {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.25rem;
  min-width: 0;
}}

.section-head {{
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem 1rem;
  margin-bottom: 1rem;
  padding-bottom: 0.7rem;
  border-bottom: 1px solid var(--border);
  min-width: 0;
}}

.section-head h2 {{
  margin: 0;
  font-size: 1.18rem;
  line-height: 1.3;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
  min-width: 0;
  max-width: 100%;
  overflow-wrap: break-word;
}}

.section-sub {{
  margin: 0;
  color: var(--muted);
  font-size: 0.89rem;
  min-width: 0;
  overflow-wrap: break-word;
}}

.starter-bar {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}}

.pill-btn {{
  border: 1px solid var(--border-strong);
  background: var(--surface-tint);
  color: var(--ink);
  font: inherit;
  font-size: 0.86rem;
  font-weight: 550;
  padding: 0.42rem 0.78rem;
  border-radius: var(--radius-sm);
  cursor: pointer;
}}
.pill-btn:hover {{ border-color: var(--accent); }}
.pill-btn[aria-pressed="true"] {{
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
}}

.grid-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1.15rem;
  min-width: 0;
}}

.grid-4 {{
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.9rem;
  min-width: 0;
}}

.grid-2 > *,
.grid-4 > *,
.fixed-pair > *,
.toggle-list > *,
.num-grid > *,
.stat-strip > *,
.ops-grid > * {{
  min-width: 0;
}}

.field {{
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  min-width: 0;
}}

.field-row {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
  min-width: 0;
}}

label, .field-label {{
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--ink);
  min-width: 0;
  overflow-wrap: break-word;
}}

.hint {{
  margin: 0;
  font-size: 0.84rem;
  color: var(--muted);
  min-width: 0;
  overflow-wrap: break-word;
}}

textarea, select, input[type="number"] {{
  width: 100%;
  max-width: 100%;
  min-width: 0;
  font-family: var(--font-mono);
  font-size: 0.86rem;
  line-height: 1.5;
  color: var(--ink);
  background: var(--paper);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm);
  padding: 0.65rem 0.75rem;
}}

textarea {{
  resize: vertical;
  min-height: 11rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}}

textarea.compact {{
  min-height: 6.5rem;
}}

textarea.readonly-box {{
  background: var(--surface-tint);
  min-height: 9.5rem;
  white-space: pre-wrap;
}}

select, input[type="number"] {{
  font-family: var(--font-sans);
  min-height: 2.35rem;
}}

.meter-row {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.45rem;
  font-size: 0.82rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  min-width: 0;
  overflow-wrap: break-word;
}}

.meter-track {{
  width: 100%;
  height: 7px;
  background: var(--surface-tint);
  border-radius: 999px;
  overflow: hidden;
  border: 1px solid var(--border);
}}

.meter-fill {{
  height: 100%;
  width: 0%;
  background: var(--accent);
  transition: width 120ms ease;
}}
.meter-fill.warn {{ background: var(--warn-bar); }}
.meter-fill.danger {{ background: var(--danger-bar); }}

.badge {{
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.78rem;
  font-weight: 600;
  padding: 0.18rem 0.52rem;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--surface-tint);
  color: var(--ink);
  max-width: 100%;
}}
.badge-ok {{
  background: var(--ok-bg);
  border-color: var(--ok-border);
  color: var(--ok-ink);
}}
.badge-warn {{
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}}
.badge-danger {{
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-ink);
}}

.fixed-pair {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
  margin-bottom: 1rem;
}}

.fixed-box {{
  background: var(--surface-tint);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.65rem 0.8rem;
}}

.fixed-box code {{
  display: block;
  margin-top: 0.25rem;
  font-family: var(--font-mono);
  font-size: 0.86rem;
  color: var(--ink);
  word-break: break-all;
}}

.toggle-list {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.75rem;
  margin-bottom: 1rem;
}}

.toggle-card {{
  display: flex;
  align-items: flex-start;
  gap: 0.6rem;
  padding: 0.72rem 0.8rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--paper);
  cursor: pointer;
  min-width: 0;
}}

.toggle-card > div {{
  min-width: 0;
  overflow-wrap: break-word;
}}

.toggle-card input[type="checkbox"] {{
  width: 1.05rem;
  height: 1.05rem;
  margin-top: 0.2rem;
  accent-color: var(--accent);
  flex-shrink: 0;
}}

.toggle-card strong {{
  display: block;
  font-size: 0.89rem;
}}

.toggle-card span {{
  display: block;
  font-size: 0.81rem;
  color: var(--muted);
  margin-top: 0.15rem;
}}

.num-grid {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.85rem;
}}

.inline-check {{
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 0.84rem;
  font-weight: 500;
  color: var(--muted);
  cursor: pointer;
}}

.inline-check input {{
  accent-color: var(--accent);
}}

.preview-card {{
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--paper);
  padding: 0.9rem;
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  min-width: 0;
  overflow-wrap: break-word;
}}

.preview-meta {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  align-items: center;
}}

.stat-strip {{
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.7rem;
  margin-bottom: 0.9rem;
}}

.stat-tile {{
  background: var(--surface-tint);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.65rem 0.75rem;
}}

.stat-tile .k {{
  font-size: 0.77rem;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}}

.stat-tile .v {{
  font-size: 1.02rem;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  margin-top: 0.12rem;
}}

.layer-card {{
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--paper);
  padding: 0.9rem;
  min-width: 0;
  overflow-wrap: break-word;
}}

.layer-card h3 {{
  margin: 0 0 0.4rem;
  font-size: 0.96rem;
  color: var(--ink);
}}

.layer-card p {{
  margin: 0;
  font-size: 0.86rem;
  color: var(--muted);
}}

.ops-grid {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.7rem;
  margin-top: 0.85rem;
}}

.scope-group {{
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--paper);
  padding: 0.65rem 0.75rem;
  min-width: 0;
  overflow-wrap: break-word;
}}

.scope-head {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
  margin-bottom: 0.4rem;
  min-width: 0;
}}

.scope-title {{
  font-size: 0.84rem;
  font-weight: 650;
}}

.scope-code {{
  font-family: var(--font-mono);
  font-size: 0.74rem;
  color: var(--muted);
}}

.op-list {{
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  font-size: 0.8rem;
}}

.op-list code {{
  font-family: var(--font-mono);
  font-size: 0.78rem;
}}

.op-dec {{
  color: var(--faint);
  font-size: 0.75rem;
}}

.step-list {{
  margin: 0;
  padding-left: 1.2rem;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  font-size: 0.91rem;
  min-width: 0;
}}

.step-list li {{
  min-width: 0;
  overflow-wrap: break-word;
}}

.cmd-block {{
  margin: 0.45rem 0 0;
  padding: 0.68rem 0.8rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-tint);
  font-family: var(--font-mono);
  font-size: 0.83rem;
  line-height: 1.5;
  max-width: 100%;
  overflow-x: auto;
  white-space: pre;
}}

.workflow-box {{
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--paper);
  padding: 0.95rem 1rem;
  min-width: 0;
  overflow-wrap: break-word;
}}

.workflow-box h3 {{
  margin: 0 0 0.45rem;
  font-size: 0.98rem;
}}

.workflow-box p {{
  margin: 0 0 0.55rem;
  font-size: 0.89rem;
  color: var(--muted);
}}

.warn-stack {{
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  margin-top: 0.65rem;
  min-width: 0;
}}

.hidden {{ display: none !important; }}

code {{
  font-family: var(--font-mono);
  font-size: 0.88em;
  overflow-wrap: anywhere;
  word-break: break-word;
}}

details summary {{
  cursor: pointer;
  font-weight: 600;
  font-size: 0.9rem;
  color: var(--accent);
}}

footer {{
  max-width: 1180px;
  margin: 0 auto;
  padding: 0 1.25rem 2.2rem;
  color: var(--faint);
  font-size: 0.82rem;
  overflow-wrap: break-word;
}}

@media (max-width: 960px) {{
  .grid-2, .grid-4, .toggle-list, .num-grid, .stat-strip, .ops-grid, .fixed-pair {{
    grid-template-columns: minmax(0, 1fr);
  }}
  .hero-inner {{
    grid-template-columns: minmax(0, 1fr);
  }}
  .hero-ornament {{ display: none; }}
}}

@media (max-width: 640px) {{
  .cmd-block {{
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    word-break: break-word;
  }}
}}

@media (max-width: 480px) {{
  .mast-inner, .hero-inner, .shell, footer {{
    padding-left: 0.85rem;
    padding-right: 0.85rem;
  }}
  .section {{
    padding: 0.95rem;
  }}
}}
</style>
</head>
<body>
<a class="skip-link" href="#main">Skip to workbench</a>

<header class="mast">
  <div class="mast-inner">
    <div class="mast-brand">
      {_brand_mark()}
      <span>Nautical Assistant Preferences</span>
    </div>
    <nav class="nav-links" aria-label="Workbench sections">
      <a href="#prompts">Prompts</a>
      <a href="#preferences">Preferences</a>
      <a href="#preview">Composed View</a>
      <a href="#boundaries">Boundaries</a>
      <a href="#install">Guest Setup</a>
    </nav>
    <button id="theme-toggle" class="theme-btn" type="button" aria-pressed="false">
      <span class="icon-moon">{_icon("moon", 16)}</span>
      <span class="icon-sun">{_icon("sun", 16)}</span>
      <span id="theme-label">Twilight</span>
    </button>
  </div>
</header>

<section class="hero">
  <div class="hero-inner">
    <div>
      <div class="hero-eyebrow">{_icon("compass", 15)} Offline Local Workbench</div>
      <h1>Master prompt and personality workbench</h1>
      <p>Draft your own Nautical master prompt, personality file, and user preferences offline with live Unicode character counts, real backend truncation limits, and an accurate partial view of how the harness consumes them.</p>
    </div>
    {_hero_chart_ornament()}
  </div>
</section>

<main id="main" class="shell">
  <div class="notice notice-info" role="note">
    {_icon("lock", 18)}
    <div>
      <strong>Private and offline by design.</strong> This page runs no network requests, reads no local files, writes no configuration, and touches no browser storage or clipboard. Select text manually inside any output field when you are ready to place it into your configuration files.
    </div>
  </div>

  <section class="section" aria-labelledby="starters-heading">
    <div class="section-head">
      <h2 id="starters-heading">{_icon("compass", 18)} Purpose Starters</h2>
      <p class="section-sub">Load a safe read-only starting point or return to the shipped defaults at any time.</p>
    </div>
    <div class="starter-bar" role="group" aria-label="Purpose starters">
      <button type="button" class="pill-btn" data-starter="shipped" aria-pressed="true">Shipped defaults</button>
      <button type="button" class="pill-btn" data-starter="triage" aria-pressed="false">Concise triage</button>
      <button type="button" class="pill-btn" data-starter="study" aria-pressed="false">Manuals and study</button>
      <button type="button" class="pill-btn" data-starter="chat" aria-pressed="false">Plain chat only</button>
    </div>
  </section>

  <section id="prompts" class="section" aria-labelledby="prompts-heading">
    <div class="section-head">
      <h2 id="prompts-heading">{_icon("doc", 18)} Master Prompt and Personality</h2>
      <p class="section-sub">Place the most important guidance near the beginning so truncation never cuts it off.</p>
    </div>

    <div class="grid-2">
      <div class="field">
        <div class="field-row">
          <label for="master-input">Master prompt (<code>master.md</code>)</label>
          <span id="master-badge" class="badge badge-ok">Within limit</span>
        </div>
        <textarea id="master-input" spellcheck="true" aria-describedby="master-meter master-hint">{esc(model["master_default"])}</textarea>
        <div class="meter-track" aria-hidden="true"><div id="master-bar" class="meter-fill"></div></div>
        <div id="master-meter" class="meter-row" aria-live="polite">
          <span>0 / {limits["master_chars"]} Unicode chars</span>
          <span>0 / {limits["master_bytes"]} UTF-8 bytes on disk</span>
        </div>
        <p id="master-hint" class="hint">Target file <code>~/.config/nautical/assistant/master.md</code>. Nautical sanitizes the file, then keeps up to {limits["master_chars"]} Unicode characters.</p>
      </div>

      <div class="field">
        <div class="field-row">
          <label for="personality-select">Active personality preset</label>
          <span id="personality-badge" class="badge badge-ok">Within limit</span>
        </div>
        <select id="personality-select" aria-describedby="personality-desc">
          {personality_options}
        </select>
        <p id="personality-desc" class="hint">{esc(default_personality_desc)}</p>

        <div class="field-row">
          <label for="personality-input">Personality text (<code id="personality-file-label">personalities/{esc(defaults["personality"])}.md</code>)</label>
          <button type="button" id="reset-personality-btn" class="pill-btn">Restore preset text</button>
        </div>
        <textarea id="personality-input" class="compact" spellcheck="true" aria-describedby="personality-meter personality-hint">{esc(default_personality_text)}</textarea>
        <div class="meter-track" aria-hidden="true"><div id="personality-bar" class="meter-fill"></div></div>
        <div id="personality-meter" class="meter-row" aria-live="polite">
          <span>0 / {limits["personality_chars"]} Unicode chars</span>
          <span>0 / {limits["personality_bytes"]} UTF-8 bytes on disk</span>
        </div>
        <p id="personality-hint" class="hint">Target file <code id="personality-path-hint">~/.config/nautical/assistant/personalities/{esc(defaults["personality"])}.md</code>. Nautical keeps up to {limits["personality_chars"]} Unicode characters.</p>
      </div>
    </div>

    <div id="prompt-warnings" class="warn-stack" aria-live="polite"></div>
  </section>

  <section id="preferences" class="section" aria-labelledby="prefs-heading">
    <div class="section-head">
      <h2 id="prefs-heading">{_icon("sliders", 18)} User Preferences (<code>preferences.toml</code>)</h2>
      <p class="section-sub">Constrained to the exact options and numeric bounds enforced by <code>assistant/src/config.rs</code>.</p>
    </div>

    <div class="fixed-pair">
      <div class="fixed-box">
        <span class="field-label">Built-in loopback endpoint (fixed)</span>
        <code>{esc(defaults["endpoint"])}</code>
        <p class="hint">Loopback HTTP only. Override per shell with <code>NAUTICAL_ENDPOINT</code> or <code>NAUTICAL_PORT</code>.</p>
      </div>
      <div class="fixed-box">
        <span class="field-label">Built-in model alias (fixed)</span>
        <code>{esc(defaults["model"])}</code>
        <p class="hint">Independent of model size. Override per shell with <code>NAUTICAL_MODEL</code>.</p>
      </div>
    </div>

    <div class="toggle-list">
      <label class="toggle-card" for="pref-chat-only">
        <input id="pref-chat-only" type="checkbox">
        <div>
          <strong>Chat-only mode (<code>chat_only</code>)</strong>
          <span>Plain text replies without model-selected operations. Optional context still follows memory and retrieval settings.</span>
        </div>
      </label>

      <label class="toggle-card" for="pref-memory">
        <input id="pref-memory" type="checkbox" checked>
        <div>
          <strong>Include memory (<code>memory</code>)</strong>
          <span>Allow project, global, and machine notes in context and enable <code>memory.lookup</code> when permitted.</span>
        </div>
      </label>

      <label class="toggle-card" for="pref-retrieval">
        <input id="pref-retrieval" type="checkbox" checked>
        <div>
          <strong>Local manual retrieval (<code>retrieval</code>)</strong>
          <span>Allow local man-page and documentation search plus <code>documentation.search</code> and <code>documentation.read</code>.</span>
        </div>
      </label>
    </div>

    <div class="num-grid">
      <div class="field">
        <label for="pref-max-tools">Per-turn tool budget (<code>max_tools</code>)</label>
        <input id="pref-max-tools" type="number" min="{limits["max_tools_min"]}" max="{limits["max_tools_max"]}" step="1" value="{defaults["max_tools"]}">
        <p id="max-tools-hint" class="hint">Allowed range {limits["max_tools_min"]} to {limits["max_tools_max"]} tool calls per turn in assistant mode.</p>
      </div>

      <div class="field">
        <label for="pref-timeout">Inference timeout in seconds (<code>timeout_seconds</code>)</label>
        <input id="pref-timeout" type="number" min="{limits["timeout_min"]}" max="{limits["timeout_max"]}" step="1" value="{defaults["timeout_seconds"]}">
        <p class="hint">Allowed range {limits["timeout_min"]} to {limits["timeout_max"]} seconds for one inference call.</p>
      </div>

      <div class="field">
        <div class="field-row">
          <label for="pref-context">Context cap (<code>context_length</code>)</label>
          <label class="inline-check" for="pref-context-enabled">
            <input id="pref-context-enabled" type="checkbox">
            Set explicit cap
          </label>
        </div>
        <input id="pref-context" type="number" min="{limits["context_min"]}" max="{limits["context_max"]}" step="256" value="{defaults["context_length_default"]}" disabled>
        <p id="context-hint" class="hint">Unset by default so runtime settings apply, falling back to {defaults["context_length_default"]} tokens. Setting a value caps the runtime budget ({limits["context_min"]} to {limits["context_max"]}).</p>
      </div>
    </div>

    <div class="warn-stack">
      <div class="notice notice-warn" role="note">
        {_icon("shield", 18)}
        <div>
          <strong>Merge with existing preferences.</strong> If <code>~/.config/nautical/assistant/preferences.toml</code> already contains local settings on your machine, preserve them by merging changed keys instead of replacing the file blindly.
        </div>
      </div>
    </div>
  </section>

  <section id="preview" class="section" aria-labelledby="preview-heading">
    <div class="section-head">
      <h2 id="preview-heading">{_icon("terminal", 18)} Output Files and Composed System View</h2>
      <p class="section-sub">Click inside any output box and press Ctrl+A to select text manually.</p>
    </div>

    <div class="stat-strip" aria-live="polite">
      <div class="stat-tile">
        <div class="k">Simulated context</div>
        <div id="stat-ctx" class="v">{defaults["context_length_default"]} tokens</div>
      </div>
      <div class="stat-tile">
        <div class="k">Reserved output</div>
        <div id="stat-out" class="v">640 tokens</div>
      </div>
      <div class="stat-tile">
        <div class="k">Two-role input budget</div>
        <div id="stat-input" class="v">3,264 bytes</div>
      </div>
      <div class="stat-tile">
        <div class="k">Style block size</div>
        <div id="stat-style" class="v">0 UTF-8 bytes</div>
      </div>
    </div>

    <div id="budget-warnings" class="warn-stack" aria-live="polite"></div>

    <div class="grid-2" style="margin-top: 1rem;">
      <div class="preview-card">
        <div class="field-row">
          <label for="out-master">Ready for <code>master.md</code></label>
          <span class="badge">Manual select</span>
        </div>
        <textarea id="out-master" class="readonly-box compact" readonly>{esc(model["master_default"])}</textarea>
      </div>

      <div class="preview-card">
        <div class="field-row">
          <label for="out-personality">Ready for <code id="out-personality-label">personalities/{esc(defaults["personality"])}.md</code></label>
          <span class="badge">Manual select</span>
        </div>
        <textarea id="out-personality" class="readonly-box compact" readonly>{esc(default_personality_text)}</textarea>
      </div>
    </div>

    <div class="grid-2" style="margin-top: 1rem;">
      <div class="preview-card">
        <div class="field-row">
          <label for="out-toml">Ready for <code>preferences.toml</code></label>
          <span class="badge">Manual select</span>
        </div>
        <textarea id="out-toml" class="readonly-box" readonly>{esc(initial_prefs_toml)}</textarea>
      </div>

      <div class="preview-card">
        <div class="field-row">
          <label for="out-prompt-show">Effective <code>nautical prompt show</code> block</label>
          <span class="badge">Sanitized and clipped</span>
        </div>
        <textarea id="out-prompt-show" class="readonly-box" readonly>{esc(initial_prompt_show)}</textarea>
        <p class="hint">Assumes default desktop display name <code>"Nautical"</code> because <code>~/.config/nautical/ui.json</code> is not read by this offline page.</p>
      </div>
    </div>

    <div class="preview-card" style="margin-top: 1rem;">
      <div class="field-row">
        <label for="out-system">Illustrative partial view of the harness system message</label>
        <span id="system-mode-badge" class="badge">Assistant mode</span>
      </div>
      <textarea id="out-system" class="readonly-box" readonly>{esc(initial_contract)}
{esc(initial_prompt_show)}</textarea>
      <p class="hint">Bracketed slots mark runtime-only values that depend on each question, the root-owned policy file, and the active model server. Separate user-message context such as history, notes, and manual excerpts is omitted here because it is only known at run time.</p>
    </div>
  </section>

  <section id="boundaries" class="section" aria-labelledby="boundaries-heading">
    <div class="section-head">
      <h2 id="boundaries-heading">{_icon("shield", 18)} What Prompts Can and Cannot Change</h2>
      <p class="section-sub">Prompts shape tone, clarity, and workflow advice. Security enforcement stays outside user prompt files.</p>
    </div>

    <div class="grid-4">
      <article class="layer-card">
        <h3>Immutable permissions</h3>
        <p>Root-owned <code>{esc(policy["path"])}</code> governs disabled operations, package transactions, online manual fetches, and the restart allowlist (installed default <code>{esc(restart_list)}</code>, live session empty). User prompts and <code>preferences.toml</code> never weaken or bypass it.</p>
      </article>
      <article class="layer-card">
        <h3>Operation registry</h3>
        <p>Exactly {len(operations)} typed operations are compiled into <code>nautical</code>. Arbitrary shell commands, file deletion, configuration writes, and direct system edits do not exist in the registry.</p>
      </article>
      <article class="layer-card">
        <h3>Raw model</h3>
        <p>Local weights served at <code>{esc(defaults["endpoint"])}</code> under alias <code>{esc(defaults["model"])}</code> only propose plain text or a JSON decision. The model cannot run commands, redeem confirmation codes, or verify its own claims.</p>
      </article>
      <article class="layer-card">
        <h3>Actual harness</h3>
        <p>The <code>nautical</code> CLI validates JSON decisions, enforces allowed arguments and tool budgets, bounds context with byte-fallback math, redacts secrets, withholds unsupported action claims, and requires separate human approval for changes.</p>
      </article>
    </div>

    <details style="margin-top: 1rem;">
      <summary>Inspect all {len(operations)} registered operations and scopes</summary>
      <div class="ops-grid">
        {ops_grid_html}
      </div>
    </details>
  </section>

  <section id="install" class="section" aria-labelledby="install-heading">
    <div class="section-head">
      <h2 id="install-heading">{_icon("terminal", 18)} Prepared Guest Setup and Safe Example</h2>
      <p class="section-sub">Review every command before typing or running it in your terminal. Nothing on this page executes commands.</p>
    </div>

    <div class="notice notice-warn" role="note" style="margin-bottom: 1rem;">
      {_icon("lock", 18)}
      <div>
        <strong>Guest clipboard boundary.</strong> The prepared Nautical guest cannot share the host clipboard. Open this HTML file directly on the machine where you are editing files, or keep it open alongside the guest as a reference guide while editing.
      </div>
    </div>

    <div class="grid-2">
      <div>
        <ol class="step-list">
          <li>
            Create only the missing starter files under <code>~/.config/nautical/assistant/</code> without overwriting existing ones.
            <pre class="cmd-block" tabindex="0">nautical prompt init
nautical prompt path</pre>
          </li>
          <li>
            Edit only <code>~/.config/nautical/assistant/master.md</code> and the selected personality file under <code>~/.config/nautical/assistant/personalities/</code>.
            <pre class="cmd-block" tabindex="0">$EDITOR ~/.config/nautical/assistant/master.md
$EDITOR ~/.config/nautical/assistant/<span id="install-personality-file">personalities/{esc(defaults["personality"])}.md</span></pre>
          </li>
          <li>
            Merge any changed keys into <code>~/.config/nautical/assistant/preferences.toml</code> while keeping your other existing settings intact.
            <pre class="cmd-block" tabindex="0">$EDITOR ~/.config/nautical/assistant/preferences.toml</pre>
          </li>
          <li>
            Confirm the effective sanitized instructions, context window, and enabled operations before asking a question.
            <pre class="cmd-block" tabindex="0">nautical prompt show
nautical status
nautical operations</pre>
          </li>
        </ol>
      </div>

      <div class="workflow-box">
        <h3>Safe read-only workflow example</h3>
        <p>Suppose you want shorter answers during routine package and service checks without changing system policy. Choose the <strong>Concise triage</strong> starter above, review the generated text for <code>master.md</code> and <code>personalities/concise.md</code>, and confirm that <code>chat_only</code> remains <code>false</code> with <code>retrieval = true</code>.</p>
        <p>After running <code>nautical prompt init</code> and updating those files on the editing machine, verify the effective prompt and run a deterministic read-only check first.</p>
        <pre class="cmd-block" tabindex="0">nautical prompt show
nautical diagnose --quick
nautical ask -- "Which package owns /usr/bin/pacman?"</pre>
        <p style="margin-top: 0.65rem; margin-bottom: 0;">The quick diagnostic runs offline with no model. The package question queries pacman metadata locally, keeps your concise style within the 1,100 and 320 character budgets, and leaves all permissions and system files untouched.</p>
      </div>
    </div>
  </section>
</main>

<footer>
  Generated offline from Nautical assistant sources. No telemetry, no network access, no browser storage, no clipboard access, and no automatic configuration writes.
</footer>

<script id="workbench-data" type="application/json">{data_json}</script>
<script>
{WORKBENCH_JS}
</script>
</body>
</html>
"""


WORKBENCH_JS = r"""(function () {
  "use strict";

  var dataEl = document.getElementById("workbench-data");
  if (!dataEl) return;
  var DATA = JSON.parse(dataEl.textContent);
  var LIMITS = DATA.limits;
  var DEFAULTS = DATA.defaults;
  var CONTRACTS = DATA.contracts;

  var personalityMap = Object.create(null);
  DATA.personalities.forEach(function (item) {
    personalityMap[item.id] = item;
  });

  var STARTERS = {
    shipped: {
      master: DATA.master_default,
      personality: DEFAULTS.personality,
      personalityText: personalityMap[DEFAULTS.personality].text,
      chatOnly: DEFAULTS.chat_only,
      memory: DEFAULTS.memory,
      retrieval: DEFAULTS.retrieval,
      maxTools: DEFAULTS.max_tools,
      timeoutSeconds: DEFAULTS.timeout_seconds,
      contextEnabled: false,
      contextLength: DEFAULTS.context_length_default
    },
    triage: {
      master: "You are a local Linux administrator. Put observed facts first in short bullet lines. Separate verified readings from hypotheses. Ask for missing unit or package names. Never claim a change was applied because only the separate confirmation flow can run permitted actions.",
      personality: "concise",
      personalityText: personalityMap.concise.text,
      chatOnly: false,
      memory: true,
      retrieval: true,
      maxTools: 4,
      timeoutSeconds: 45,
      contextEnabled: false,
      contextLength: DEFAULTS.context_length_default
    },
    study: {
      master: "You are a patient Arch Linux technical tutor. Explain concepts clearly using local manuals when available. Cite exact manual sections and distinguish general guidance from verified local readings. Ask clarifying questions before assuming a package version or flag.",
      personality: "educational",
      personalityText: personalityMap.educational.text,
      chatOnly: false,
      memory: false,
      retrieval: true,
      maxTools: 3,
      timeoutSeconds: 60,
      contextEnabled: false,
      contextLength: DEFAULTS.context_length_default
    },
    chat: {
      master: "You are a calm offline writing and technical discussion assistant. Answer in clear plain English without claiming live system access. State uncertainty plainly and ask for excerpts when specific files or manuals matter.",
      personality: "conversational",
      personalityText: personalityMap.conversational.text,
      chatOnly: true,
      memory: false,
      retrieval: true,
      maxTools: DEFAULTS.max_tools,
      timeoutSeconds: 60,
      contextEnabled: false,
      contextLength: DEFAULTS.context_length_default
    }
  };

  var encoder = new TextEncoder();
  var SECRET_RE = /(?:password|passwd|secret|api[_-]?key|access[_-]?token|private[_-]?key|token|authorization|cookie|credentials)\s*["']?\s*[:=]\s*\S+|\bbearer\s+\S+|(?:https?|postgres(?:ql)?|mysql|redis):\/\/[^\s\/]+@|\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|-----\s*(?:BEGIN|END)\s+[A-Z0-9 ]*PRIVATE\s+KEY|\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b/i;
  var PERSONAL_RE = /\/(?:home|run\/user)\/[^\/\s]+/g;

  var root = document.documentElement;
  var themeBtn = document.getElementById("theme-toggle");
  var themeLabel = document.getElementById("theme-label");

  themeBtn.addEventListener("click", function () {
    var dark = root.getAttribute("data-theme") === "twilight";
    if (dark) {
      root.removeAttribute("data-theme");
      themeBtn.setAttribute("aria-pressed", "false");
      themeLabel.textContent = "Twilight";
    } else {
      root.setAttribute("data-theme", "twilight");
      themeBtn.setAttribute("aria-pressed", "true");
      themeLabel.textContent = "Daylight";
    }
  });

  var masterInput = document.getElementById("master-input");
  var personalitySelect = document.getElementById("personality-select");
  var personalityInput = document.getElementById("personality-input");
  var personalityDesc = document.getElementById("personality-desc");
  var personalityFileLabel = document.getElementById("personality-file-label");
  var personalityPathHint = document.getElementById("personality-path-hint");
  var resetPersonalityBtn = document.getElementById("reset-personality-btn");

  var masterBadge = document.getElementById("master-badge");
  var masterBar = document.getElementById("master-bar");
  var masterMeter = document.getElementById("master-meter");
  var personalityBadge = document.getElementById("personality-badge");
  var personalityBar = document.getElementById("personality-bar");
  var personalityMeter = document.getElementById("personality-meter");
  var promptWarnings = document.getElementById("prompt-warnings");
  var budgetWarnings = document.getElementById("budget-warnings");

  var prefChatOnly = document.getElementById("pref-chat-only");
  var prefMemory = document.getElementById("pref-memory");
  var prefRetrieval = document.getElementById("pref-retrieval");
  var prefMaxTools = document.getElementById("pref-max-tools");
  var maxToolsHint = document.getElementById("max-tools-hint");
  var prefTimeout = document.getElementById("pref-timeout");
  var prefContextEnabled = document.getElementById("pref-context-enabled");
  var prefContext = document.getElementById("pref-context");

  var outMaster = document.getElementById("out-master");
  var outPersonality = document.getElementById("out-personality");
  var outPersonalityLabel = document.getElementById("out-personality-label");
  var outToml = document.getElementById("out-toml");
  var outPromptShow = document.getElementById("out-prompt-show");
  var outSystem = document.getElementById("out-system");
  var systemModeBadge = document.getElementById("system-mode-badge");
  var installPersonalityFile = document.getElementById("install-personality-file");

  var statCtx = document.getElementById("stat-ctx");
  var statOut = document.getElementById("stat-out");
  var statInput = document.getElementById("stat-input");
  var statStyle = document.getElementById("stat-style");

  var starterBtns = Array.prototype.slice.call(document.querySelectorAll("[data-starter]"));

  function utf8Bytes(text) {
    return encoder.encode(text).length;
  }

  function unicodeChars(text) {
    return Array.from(text).length;
  }

  function stripControlAndBidi(text) {
    var out = [];
    var chars = Array.from(text);
    for (var i = 0; i < chars.length; i += 1) {
      var ch = chars[i];
      var code = ch.codePointAt(0);
      var isCtrl = (code <= 0x1f || (code >= 0x7f && code <= 0x9f));
      var isBidi = (code >= 0x202a && code <= 0x202e) || (code >= 0x2066 && code <= 0x2069);
      if ((!isCtrl || ch === "\n" || ch === "\t") && !isBidi) {
        out.push(ch);
      }
    }
    return out.join("");
  }

  function hasSecret(line) {
    return SECRET_RE.test(line) || (line.indexOf("-----BEGIN") !== -1 && line.indexOf("PRIVATE KEY") !== -1);
  }

  function sanitizeText(text) {
    var lines = text.split(/\r?\n/);
    var protectedBlock = false;
    var safe = [];
    var stats = { redactedLines: 0, personalPaths: 0, delimiters: 0 };

    for (var i = 0; i < lines.length; i += 1) {
      var line = stripControlAndBidi(lines[i]);
      if (line.indexOf("-----BEGIN") !== -1 && line.indexOf("PRIVATE KEY") !== -1) {
        protectedBlock = true;
        stats.redactedLines += 1;
      }
      if (protectedBlock) {
        if (line.indexOf("-----END") !== -1) {
          protectedBlock = false;
        }
        continue;
      }
      if (hasSecret(line)) {
        safe.push("[sensitive line removed]");
        stats.redactedLines += 1;
      } else {
        var replaced = line.replace(PERSONAL_RE, function () {
          stats.personalPaths += 1;
          return "/private";
        });
        safe.push(replaced);
      }
    }

    var joined = safe.join("\n");
    if (joined.indexOf("<|") !== -1 || joined.indexOf("|>") !== -1) {
      stats.delimiters = 1;
    }
    var modelSafe = joined.split("<|").join("< |").split("|>").join("| >");
    return { text: modelSafe, stats: stats };
  }

  function limitChars(text, maxChars) {
    var chars = Array.from(text);
    if (chars.length <= maxChars) {
      return { text: text, truncated: false, count: chars.length };
    }
    return {
      text: chars.slice(0, maxChars).join("") + " \u2026 [truncated]",
      truncated: true,
      count: chars.length
    };
  }

  function clampInt(el, minVal, maxVal, fallbackVal) {
    var parsed = parseInt(el.value, 10);
    if (isNaN(parsed)) return fallbackVal;
    if (parsed < minVal) return minVal;
    if (parsed > maxVal) return maxVal;
    return parsed;
  }

  function makeNotice(kind, title, body) {
    var box = document.createElement("div");
    box.className = "notice notice-" + kind;
    box.setAttribute("role", "status");
    var inner = document.createElement("div");
    var strong = document.createElement("strong");
    strong.textContent = title + " ";
    inner.appendChild(strong);
    inner.appendChild(document.createTextNode(body));
    box.appendChild(inner);
    return box;
  }

  function updateMeter(meterEl, barEl, badgeEl, chars, maxChars, bytes, maxBytes) {
    var spans = meterEl.querySelectorAll("span");
    spans[0].textContent = chars.toLocaleString() + " / " + maxChars.toLocaleString() + " Unicode chars";
    spans[1].textContent = bytes.toLocaleString() + " / " + maxBytes.toLocaleString() + " UTF-8 bytes on disk";

    var pct = Math.min(100, Math.round((chars / maxChars) * 100));
    barEl.style.width = pct + "%";
    barEl.className = "meter-fill";
    badgeEl.className = "badge";

    if (bytes > maxBytes) {
      barEl.classList.add("danger");
      badgeEl.classList.add("badge-danger");
      badgeEl.textContent = "Exceeds file limit";
    } else if (chars > maxChars) {
      barEl.classList.add("warn");
      badgeEl.classList.add("badge-warn");
      badgeEl.textContent = "Truncated in prompt";
    } else if (chars >= Math.round(maxChars * 0.85)) {
      barEl.classList.add("warn");
      badgeEl.classList.add("badge-warn");
      badgeEl.textContent = "Near char limit";
    } else {
      badgeEl.classList.add("badge-ok");
      badgeEl.textContent = "Within limit";
    }
  }

  function clearStarterSelection() {
    starterBtns.forEach(function (btn) {
      btn.setAttribute("aria-pressed", "false");
    });
  }

  function renderAll() {
    var masterRaw = masterInput.value;
    var persId = personalitySelect.value;
    var persInfo = personalityMap[persId] || personalityMap[DEFAULTS.personality];
    var persRaw = personalityInput.value;

    personalityDesc.textContent = persInfo.description;
    personalityFileLabel.textContent = persInfo.file;
    personalityPathHint.textContent = "~/.config/nautical/assistant/" + persInfo.file;
    outPersonalityLabel.textContent = persInfo.file;
    installPersonalityFile.textContent = persInfo.file;

    var masterSafe = sanitizeText(masterRaw);
    var persSafe = sanitizeText(persRaw);

    var masterLim = limitChars(masterSafe.text, LIMITS.master_chars);
    var persLim = limitChars(persSafe.text, LIMITS.personality_chars);

    var masterRawChars = unicodeChars(masterRaw);
    var masterRawBytes = utf8Bytes(masterRaw);
    var persRawChars = unicodeChars(persRaw);
    var persRawBytes = utf8Bytes(persRaw);

    updateMeter(
      masterMeter, masterBar, masterBadge,
      masterRawChars, LIMITS.master_chars,
      masterRawBytes, LIMITS.master_bytes
    );
    updateMeter(
      personalityMeter, personalityBar, personalityBadge,
      persRawChars, LIMITS.personality_chars,
      persRawBytes, LIMITS.personality_bytes
    );

    var pWarns = [];
    if (masterRawBytes > LIMITS.master_bytes) {
      pWarns.push(makeNotice(
        "danger",
        "Master prompt exceeds disk limit.",
        "Nautical refuses to read master.md above " + LIMITS.master_bytes.toLocaleString() + " UTF-8 bytes."
      ));
    } else if (masterLim.truncated) {
      pWarns.push(makeNotice(
        "warn",
        "Master prompt will be truncated.",
        "Only the first " + LIMITS.master_chars.toLocaleString() + " Unicode characters after sanitization reach the model."
      ));
    }
    if (persRawBytes > LIMITS.personality_bytes) {
      pWarns.push(makeNotice(
        "danger",
        "Personality file exceeds disk limit.",
        "Nautical refuses to read a personality file above " + LIMITS.personality_bytes.toLocaleString() + " UTF-8 bytes."
      ));
    } else if (persLim.truncated) {
      pWarns.push(makeNotice(
        "warn",
        "Personality text will be truncated.",
        "Only the first " + LIMITS.personality_chars.toLocaleString() + " Unicode characters after sanitization reach the model."
      ));
    }
    if (masterSafe.stats.redactedLines > 0 || persSafe.stats.redactedLines > 0) {
      pWarns.push(makeNotice(
        "warn",
        "Secret or email pattern detected.",
        "Nautical replaces lines matching credential, key, or email patterns with [sensitive line removed]. Keep personal data out of prompt files."
      ));
    }
    if (masterSafe.stats.personalPaths > 0 || persSafe.stats.personalPaths > 0) {
      pWarns.push(makeNotice(
        "info",
        "Home directory path will be anonymized.",
        "Paths under /home or /run/user are rewritten to /private before reaching the model."
      ));
    }
    if (masterSafe.stats.delimiters > 0 || persSafe.stats.delimiters > 0) {
      pWarns.push(makeNotice(
        "info",
        "Special token delimiters neutralized.",
        "Nautical spaces out <| and |> markers so prompt text cannot mimic chat template tokens."
      ));
    }
    promptWarnings.replaceChildren.apply(promptWarnings, pWarns);

    var chatOnly = prefChatOnly.checked;
    var memory = prefMemory.checked;
    var retrieval = prefRetrieval.checked;
    var maxTools = clampInt(prefMaxTools, LIMITS.max_tools_min, LIMITS.max_tools_max, DEFAULTS.max_tools);
    var timeoutSeconds = clampInt(prefTimeout, LIMITS.timeout_min, LIMITS.timeout_max, DEFAULTS.timeout_seconds);
    var contextEnabled = prefContextEnabled.checked;
    prefContext.disabled = !contextEnabled;
    var contextCap = clampInt(prefContext, LIMITS.context_min, LIMITS.context_max, DEFAULTS.context_length_default);

    prefMaxTools.disabled = chatOnly;
    maxToolsHint.textContent = chatOnly
      ? "Inactive while chat_only is true because no model-selected operations run."
      : "Allowed range " + LIMITS.max_tools_min + " to " + LIMITS.max_tools_max + " tool calls per turn in assistant mode.";

    var tomlLines = [
      "# User preferences at ~/.config/nautical/assistant/preferences.toml",
      "# Merge these lines into any existing file so other local settings remain intact.",
      'endpoint = "' + DEFAULTS.endpoint + '"',
      'model = "' + DEFAULTS.model + '"',
      'personality = "' + persId + '"',
      "memory = " + (memory ? "true" : "false"),
      "retrieval = " + (retrieval ? "true" : "false"),
      "timeout_seconds = " + timeoutSeconds,
      "max_tools = " + maxTools
    ];
    if (contextEnabled) {
      tomlLines.push("context_length = " + contextCap);
    } else {
      tomlLines.push("# context_length is omitted so runtime settings apply, falling back to " + DEFAULTS.context_length_default + ".");
    }
    tomlLines.push("chat_only = " + (chatOnly ? "true" : "false"));

    var promptShowText =
      'Assistant display name: "' + DEFAULTS.display_name_default + '".\n' +
      masterLim.text + "\n" +
      persLim.text;

    var contractText;
    if (chatOnly) {
      contractText = CONTRACTS.chat_only;
      systemModeBadge.textContent = "Chat-only mode";
    } else {
      var manualRule = retrieval ? CONTRACTS.manual_rule : "";
      contractText = CONTRACTS.assistant_template
        .replace("{signatures}", "[per-question subset of enabled operations, up to 12]")
        .replace("{scopes}", "[matching permission scopes]")
        .replace("{style}", persId)
        .replace("{manual_rule}", manualRule);
      systemModeBadge.textContent = "Assistant mode";
    }

    outMaster.value = masterRaw;
    outPersonality.value = persRaw;
    outToml.value = tomlLines.join("\n");
    outPromptShow.value = promptShowText;
    outSystem.value = contractText + "\n" + promptShowText;

    var ctx = contextEnabled ? contextCap : DEFAULTS.context_length_default;
    var outReserve = Math.min(LIMITS.output_max, Math.max(LIMITS.output_min, Math.floor(ctx / 5)));
    var inputBudget = Math.max(0, ctx - (outReserve + LIMITS.template_overhead + LIMITS.role_overhead * 2));
    var styleBytes = utf8Bytes(promptShowText);
    var contractBytes = utf8Bytes(contractText);
    var toolReserve = chatOnly ? 0 : LIMITS.tool_reserve;
    var remainingForQuestion = inputBudget - contractBytes - toolReserve - styleBytes - 1;

    statCtx.textContent = ctx.toLocaleString() + (contextEnabled ? " tokens (cap)" : " tokens (fallback)");
    statOut.textContent = outReserve.toLocaleString() + " tokens";
    statInput.textContent = inputBudget.toLocaleString() + " bytes";
    statStyle.textContent = styleBytes.toLocaleString() + " UTF-8 bytes";

    var bWarns = [];
    if (remainingForQuestion < 256) {
      bWarns.push(makeNotice(
        "danger",
        "Tight context budget.",
        "At " + ctx.toLocaleString() + " tokens, the harness may clip your style block or drop lower-priority operation schemas to keep a user question intact."
      ));
    } else if (styleBytes > 1200) {
      bWarns.push(makeNotice(
        "warn",
        "Large style block.",
        "Under smaller context windows, the harness trims style text before shortening the user question. Keeping key rules early protects them."
      ));
    }
    if (prefMaxTools.value !== String(maxTools) || prefTimeout.value !== String(timeoutSeconds) || (contextEnabled && prefContext.value !== String(contextCap))) {
      bWarns.push(makeNotice(
        "warn",
        "Numeric setting clamped in preview.",
        "Out-of-range numbers are clamped to the exact bounds accepted by assistant/src/config.rs."
      ));
    }
    budgetWarnings.replaceChildren.apply(budgetWarnings, bWarns);
  }

  starterBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var key = btn.getAttribute("data-starter");
      var s = STARTERS[key];
      if (!s) return;
      masterInput.value = s.master;
      personalitySelect.value = s.personality;
      personalityInput.value = s.personalityText;
      prefChatOnly.checked = s.chatOnly;
      prefMemory.checked = s.memory;
      prefRetrieval.checked = s.retrieval;
      prefMaxTools.value = String(s.maxTools);
      prefTimeout.value = String(s.timeoutSeconds);
      prefContextEnabled.checked = s.contextEnabled;
      prefContext.value = String(s.contextLength);
      starterBtns.forEach(function (item) {
        item.setAttribute("aria-pressed", item === btn ? "true" : "false");
      });
      renderAll();
    });
  });

  personalitySelect.addEventListener("change", function () {
    var info = personalityMap[personalitySelect.value];
    if (info) {
      personalityInput.value = info.text;
    }
    clearStarterSelection();
    renderAll();
  });

  resetPersonalityBtn.addEventListener("click", function () {
    var info = personalityMap[personalitySelect.value];
    if (info) {
      personalityInput.value = info.text;
    }
    renderAll();
  });

  [masterInput, personalityInput, prefChatOnly, prefMemory, prefRetrieval, prefMaxTools, prefTimeout, prefContextEnabled, prefContext].forEach(function (el) {
    el.addEventListener("input", function () {
      clearStarterSelection();
      renderAll();
    });
    el.addEventListener("change", function () {
      clearStarterSelection();
      renderAll();
    });
  });

  var navLinks = document.querySelectorAll(".nav-links a[href^='#']");
  function updateCurrentNav(hashId) {
    Array.prototype.forEach.call(navLinks, function (link) {
      if (link.getAttribute("href") === "#" + hashId) {
        link.setAttribute("aria-current", "location");
      } else {
        link.removeAttribute("aria-current");
      }
    });
  }
  if (window.location.hash) {
    updateCurrentNav(window.location.hash.slice(1));
  }
  window.addEventListener("hashchange", function () {
    if (window.location.hash) {
      updateCurrentNav(window.location.hash.slice(1));
    }
  });

  renderAll();
})();"""


def _write_html_safely(output_path: Path, content: str) -> None:
    _validate_local_path(output_path)
    parent = output_path.parent if str(output_path.parent) else Path(".")
    if not parent.exists():
        ancestor = parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        _validate_local_directory(ancestor)
        parent.mkdir(parents=True, exist_ok=True)
    _validate_local_directory(parent)

    if output_path.exists() or output_path.is_symlink():
        meta = output_path.lstat()
        if not _is_plain_entry(meta) or not stat.S_ISREG(meta.st_mode):
            raise ValueError(f"Output path must be a regular local file ({output_path.name})")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=parent,
            prefix=".nautical-prompt-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, output_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render.py",
        description="Render the standalone offline Nautical Assistant Preferences HTML workbench.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Destination HTML path such as 'Assistant Preferences.html'",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        model = load_assistant_model()
        rendered = render_html(model)
        _write_html_safely(args.output, rendered)
    except (ValueError, OSError, UnicodeDecodeError, KeyError, tomllib.TOMLDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
