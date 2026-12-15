"""Render the standalone offline HTML document for the profile configurator."""

from __future__ import annotations

import html
import json
from typing import Any

from client_js import CLIENT_JS
from styles import CSS_STYLES, svg_icon

CSP_POLICY = (
    "default-src 'none'; "
    "img-src data:; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "connect-src 'none'; "
    "font-src 'none'; "
    "frame-src 'none'; "
    "object-src 'none'"
)


def esc(value: Any) -> str:
    """Escape text for safe inclusion in HTML content and attributes."""
    return html.escape(str(value), quote=True)


def safe_json_for_script(data: Any) -> str:
    """Serialize JSON with HTML-significant characters escaped for script tags."""
    raw = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _render_noscript_table(model: dict[str, Any]) -> str:
    """Render a static read-only summary table for environments without JavaScript."""
    rows: list[str] = []
    for pid in model["profile_order"]:
        prof = model["profiles"][pid]
        m = prof["manifest"]
        groups_text = ", ".join(prof["groups"]) if prof["groups"] else "None"
        compile_text = ", ".join(m["compile"]) if m["compile"] else "None"
        rows.append(
            "<tr>"
            f'<td class="mono">{esc(pid)}</td>'
            f"<td>{esc(prof['summary'])}</td>"
            f'<td class="mono">{esc(groups_text)}</td>'
            f"<td>{len(m['modules'])}</td>"
            f'<td class="mono">{esc(compile_text)}</td>'
            f"<td>{len(m['requested'])}</td>"
            f'<td class="mono">{esc(m["template"])}</td>'
            "</tr>"
        )
    return (
        "<noscript>"
        '<div class="no-js-note">'
        "JavaScript is disabled. Interactive omission previews require JavaScript. "
        "Checked-in profile baselines are shown below."
        "</div>"
        '<div class="table-wrap" style="margin-top:0.75rem">'
        "<table>"
        "<thead><tr>"
        "<th>Profile</th><th>Summary</th><th>Groups</th><th>Modules</th>"
        "<th>Compile units</th><th>Direct Arch requests</th><th>Template</th>"
        "</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        "</table></div>"
        "</noscript>"
    )


def render_html(model: dict[str, Any]) -> str:
    """Build the complete self-contained offline HTML profile configurator."""
    project = model["project"]
    version = project["version"]
    arch = project["architecture"]
    embedded_json = safe_json_for_script(model)
    noscript_block = _render_noscript_table(model)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP_POLICY}">
<meta name="color-scheme" content="light dark">
<title>Nautical {esc(version)} ({esc(arch)}) Build Profile Configurator</title>
<style>
{CSS_STYLES}
</style>
</head>
<body>
<a class="skip-link" href="#main-content">Skip to main content</a>

<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <span class="brand-mark">{svg_icon("compass", 18)}</span>
      <div>
        <h1 class="brand-title">Nautical Build Profile Configurator</h1>
        <div class="brand-meta">
          <span class="pill">v{esc(version)}</span>
          <span class="pill">{esc(arch)}</span>
          <span class="pill pill-accent">Offline read-only planner</span>
        </div>
      </div>
    </div>
    <div class="topbar-actions no-print">
      <nav class="nav-links" aria-label="Page sections">
        <a href="#sec-profiles">Profiles</a>
        <a href="#sec-components">Components</a>
        <a href="#sec-diff">Diff</a>
        <a href="#sec-packages">Packages</a>
        <a href="#sec-compare">Compare</a>
        <a href="#sec-snippets">Snippets</a>
      </nav>
      <button type="button" id="theme-toggle" class="btn btn-secondary" aria-label="Switch theme">
        <span class="icon-moon">{svg_icon("moon", 15)}</span>
        <span class="icon-sun">{svg_icon("sun", 15)}</span>
        <span class="theme-label">Nautical Twilight</span>
      </button>
    </div>
  </div>
</header>

<main id="main-content" class="shell">
  {noscript_block}

  <section class="card" aria-labelledby="scope-heading">
    <h2 id="scope-heading" class="sr-only">Planning scope and caveats</h2>
    <div class="notice-grid">
      <div class="notice">
        <strong>No-write, no-build planner</strong>
        All data comes from checked-in TOML and package lists resolved by packaging/catalog.py. Nothing on this page writes files or runs commands.
      </div>
      <div class="notice">
        <strong>Direct requests vs image size</strong>
        Package counts reflect direct Arch package requests only. They do not measure transitive pacman dependency count or final ISO size.
      </div>
      <div class="notice notice-warn">
        <strong>No-model installer choice vs build-time omission</strong>
        Choosing No model in the installer on a standard image skips model weights while keeping assistant software. Omitting assistant or runtime at build time drops those packages completely and disables Complete images.
      </div>
      <div class="notice notice-warn">
        <strong>Untested custom combinations</strong>
        Only checked-in profiles are documented build configurations. Custom omission previews are untested and are not guaranteed to boot.
      </div>
    </div>
  </section>

  <section id="sec-profiles" class="card" aria-labelledby="profiles-heading">
    <div class="section-head">
      <div>
        <h2 id="profiles-heading" class="section-title">{svg_icon("layers", 18)} Checked-in Build Profiles</h2>
        <p class="section-sub">Select a base profile from config/profiles.toml. Omissions below explore --omit overrides without modifying the checked-in profile.</p>
      </div>
      <div class="topbar-actions no-print">
        <span id="working-status-badge" aria-live="polite"></span>
        <button type="button" id="reset-omissions" class="btn" disabled>Reset omissions</button>
      </div>
    </div>

    <div id="profile-cards" class="profile-grid" role="group" aria-label="Checked-in build profiles"></div>

    <div id="summary-stats" class="stats-grid" style="margin-top:1rem"></div>
    <div id="active-groups-bar"></div>
    <div id="group-retention-notice" style="margin-top:0.75rem"></div>
  </section>

  <section id="sec-components" class="card" aria-labelledby="components-heading">
    <div class="section-head">
      <div>
        <h2 id="components-heading" class="section-title">{svg_icon("lock", 18)} Component Compartmentalization</h2>
        <p class="section-sub">Pinned core components are enforced by packaging/catalog.py. Uncheck optional components to inspect dependency propagation and service risks.</p>
      </div>
    </div>
    <div id="components-list" class="component-list"></div>
  </section>

  <section id="sec-diff" class="card" aria-labelledby="diff-heading">
    <div class="section-head">
      <div>
        <h2 id="diff-heading" class="section-title">{svg_icon("alert", 18)} Difference vs Selected Base Profile</h2>
        <p class="section-sub">Shows active component drops, compile unit changes, program removals, and direct Arch package requests removed compared to the unmodified base profile.</p>
      </div>
    </div>
    <div id="diff-panel"></div>
  </section>

  <section id="sec-packages" class="card" aria-labelledby="packages-heading">
    <div class="section-head">
      <div>
        <h2 id="packages-heading" class="section-title">Direct Arch Package Requests</h2>
        <p class="section-sub">Filter the direct Arch package request list by package name or purpose source. Transitive pacman dependencies are resolved later by the Arch builder.</p>
      </div>
    </div>

    <div class="filter-bar no-print">
      <div class="field">
        <label for="pkg-search">Filter by package name or source</label>
        <input id="pkg-search" type="search" placeholder="e.g. docker, whisper, hyprland, base.txt" autocomplete="off">
      </div>
      <div class="field">
        <label for="pkg-source-filter">Filter by purpose or status</label>
        <select id="pkg-source-filter"></select>
      </div>
    </div>

    <p id="pkg-match-count" class="muted" aria-live="polite" style="margin:0 0 0.55rem"></p>
    <div class="table-wrap pkg-scroll">
      <table>
        <thead>
          <tr>
            <th>Arch package</th>
            <th>Status</th>
            <th>Requested by</th>
          </tr>
        </thead>
        <tbody id="pkg-table-body"></tbody>
      </table>
    </div>
  </section>

  <section id="sec-compare" class="card" aria-labelledby="compare-heading">
    <div class="section-head">
      <div>
        <h2 id="compare-heading" class="section-title">{svg_icon("compare", 18)} Side-by-Side Comparison</h2>
        <p class="section-sub">Compare the current exploratory selection against any checked-in profile, or compare two checked-in profiles directly. Formatted for browser printing.</p>
      </div>
    </div>

    <div class="filter-bar no-print">
      <div class="field">
        <label for="compare-left">Left selection</label>
        <select id="compare-left"></select>
      </div>
      <div class="field">
        <label for="compare-right">Right selection</label>
        <select id="compare-right"></select>
      </div>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Property</th>
            <th id="compare-head-left">Left</th>
            <th id="compare-head-right">Right</th>
          </tr>
        </thead>
        <tbody id="compare-table-body"></tbody>
      </table>
    </div>
  </section>

  <section id="sec-snippets" class="card" aria-labelledby="snippets-heading">
    <div class="section-head">
      <div>
        <h2 id="snippets-heading" class="section-title">{svg_icon("terminal", 18)} Preview Snippet and Read-Only Commands</h2>
        <p class="section-sub">Select text manually to copy. No files are written, no shell commands are executed, and no clipboard access is requested.</p>
      </div>
    </div>

    <div class="snippet-grid">
      <div>
        <div class="field no-print" style="margin-bottom:0.5rem">
          <label for="new-profile-id">Controlled new profile ID for config/profiles.toml</label>
          <select id="new-profile-id"></select>
        </div>
        <p class="muted" style="margin:0 0 0.35rem">Selectable TOML preview for adding a new profile under config/profiles.toml (copies omit and groups from the active base):</p>
        <pre id="toml-snippet" class="code-block" tabindex="0"></pre>
      </div>
      <div>
        <p class="muted" style="margin:0 0 0.35rem">Existing read-only packaging/catalog.py preview commands for the current selection:</p>
        <pre id="cli-snippet" class="code-block" tabindex="0"></pre>
      </div>
    </div>
  </section>
</main>

<script id="nautical-profile-data" type="application/json">{embedded_json}</script>
<script>
{CLIENT_JS}
</script>
</body>
</html>
"""
