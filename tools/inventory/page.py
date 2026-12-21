"""Render the standalone offline HTML desktop package explorer for Nautical."""

from __future__ import annotations

import html
import json
from typing import Any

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

SVG_ICONS = {
    "compass": (
        '<path transform="scale(.09375)" fill="currentColor" stroke="none" fill-rule="evenodd" d="M128 14L155 101L242 128L155 155L128 242L101 155L14 128L101 101ZM128 58L143 113L198 128L143 143L128 198L113 143L58 128L113 113ZM128 90L137 119L166 128L137 137L128 166L119 137L90 128L119 119Z"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="6.5"/>'
        '<path d="M16 16l4.2 4.2"/>'
    ),
    "moon": '<path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5z"/>',
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
        'M2.5 12h2M19.5 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'
    ),
    "arrow-left": '<path d="M15 6l-6 6 6 6"/>',
}


def svg_icon(name: str, size: int = 16) -> str:
    """Return a clean inline SVG line icon."""
    body = SVG_ICONS[name]
    return (
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="1.6" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{body}</svg>"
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


def _format_bytes_py(size: int | None) -> str:
    if size is None:
        return "Unlisted"
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KiB", "MiB", "GiB"):
        value /= 1024.0
        if value < 1024.0 or unit == "GiB":
            return f"{value:.1f} {unit}"
    return f"{size} B"


CSS_STYLES = """
:root {
  color-scheme: light;
  --bg: #fbfcfe;
  --surface: #ffffff;
  --surface-subtle: #f3f6fb;
  --surface-active: #edf2fb;
  --ink: #10253f;
  --ink-muted: #465d78;
  --ink-faint: #677d96;
  --navy: #174982;
  --navy-soft: #eaf2fb;
  --twilight: #6c5ba6;
  --twilight-soft: #f3f0fc;
  --twilight-line: #c9bfe8;
  --border: #dce4ef;
  --border-strong: #b6c5d9;
  --warn-bg: #fdf8ec;
  --warn-border: #dfd0a8;
  --warn-ink: #644a12;
  --radius: 8px;
  --radius-sm: 5px;
  --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: "Cascadia Mono", "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
}

:root[data-theme="twilight"] {
  color-scheme: dark;
  --bg: #08121f;
  --surface: #0e1c2f;
  --surface-subtle: #13253d;
  --surface-active: #172e4c;
  --ink: #edf3fb;
  --ink-muted: #a1b6cf;
  --ink-faint: #7b93b0;
  --navy: #76b6f6;
  --navy-soft: #142c49;
  --twilight: #b5a7ee;
  --twilight-soft: #211d3b;
  --twilight-line: #4d4279;
  --border: #1e334f;
  --border-strong: #324f75;
  --warn-bg: #241c0f;
  --warn-border: #665025;
  --warn-ink: #f0d599;
}

*, *::before, *::after { box-sizing: border-box; }

html {
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font-sans);
  font-size: 15px;
  line-height: 1.5;
  -webkit-text-size-adjust: 100%;
}

body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  min-height: 100vh;
}

.skip-link {
  position: absolute;
  left: -9999px;
  top: 0;
  background: var(--navy);
  color: #ffffff;
  padding: 0.55rem 0.9rem;
  z-index: 100;
  text-decoration: none;
  font-size: 0.88rem;
}

.skip-link:focus {
  left: 1rem;
  top: 0.75rem;
  border-radius: var(--radius-sm);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.icon {
  flex-shrink: 0;
  vertical-align: -0.15em;
}

.icon-sun { display: none; }
:root[data-theme="twilight"] .icon-sun { display: inline-flex; }
:root[data-theme="twilight"] .icon-moon { display: none; }

.topbar {
  background: var(--surface);
  border-top: 2px solid var(--twilight);
  border-bottom: 1px solid var(--border);
}

.topbar-inner {
  max-width: 1320px;
  margin: 0 auto;
  padding: 0.85rem 1.25rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1.25rem;
}

.brand {
  display: flex;
  align-items: center;
  gap: 0.7rem;
}

.brand-mark {
  width: 34px;
  height: 34px;
  border-radius: var(--radius);
  border: 1px solid var(--twilight-line);
  background: var(--twilight-soft);
  color: var(--twilight);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.brand-title {
  margin: 0;
  font-size: 1.05rem;
  font-weight: 650;
  letter-spacing: -0.01em;
  color: var(--ink);
}

.brand-sub {
  margin: 0.1rem 0 0;
  font-size: 0.8rem;
  color: var(--ink-muted);
}

.topbar-meta {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  flex-wrap: wrap;
}

.stat-strip {
  display: flex;
  align-items: center;
  gap: 0.9rem;
  flex-wrap: wrap;
  padding-right: 0.5rem;
  border-right: 1px solid var(--border);
}

.stat-item {
  display: flex;
  flex-direction: column;
  line-height: 1.2;
}

.stat-value {
  font-size: 0.92rem;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  color: var(--ink);
}

.stat-label {
  font-size: 0.72rem;
  color: var(--ink-faint);
}

.btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.42rem 0.75rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--ink);
  font: inherit;
  font-size: 0.82rem;
  font-weight: 550;
  cursor: pointer;
}

.btn:hover:not(:disabled) {
  border-color: var(--twilight);
  background: var(--surface-subtle);
}

.btn:focus-visible,
input:focus-visible,
select:focus-visible,
button:focus-visible {
  outline: 2px solid var(--twilight);
  outline-offset: 2px;
}

.btn:disabled {
  opacity: 0.48;
  cursor: not-allowed;
}

.btn-subtle {
  background: var(--surface-subtle);
  border-color: var(--border);
}

.shell {
  max-width: 1320px;
  margin: 0 auto;
  padding: 1rem 1.25rem 2.5rem;
}

.controls {
  display: grid;
  grid-template-columns: minmax(220px, 1.8fr) auto minmax(170px, 1fr) minmax(165px, 0.9fr) auto;
  gap: 0.65rem;
  align-items: end;
  padding-bottom: 0.95rem;
  border-bottom: 1px solid var(--border);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 0.28rem;
  min-width: 0;
}

.field label {
  font-size: 0.74rem;
  font-weight: 600;
  color: var(--ink-muted);
  letter-spacing: 0.01em;
}

.search-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.search-wrap .icon {
  position: absolute;
  left: 0.65rem;
  color: var(--ink-faint);
  pointer-events: none;
}

.input,
.select {
  width: 100%;
  height: 36px;
  padding: 0.4rem 0.65rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--ink);
  font: inherit;
  font-size: 0.86rem;
}

.search-wrap .input {
  padding-left: 2.1rem;
  padding-right: 2rem;
}

.kbd-hint {
  position: absolute;
  right: 0.5rem;
  font-family: var(--font-mono);
  font-size: 0.7rem;
  color: var(--ink-faint);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 0.04rem 0.34rem;
  pointer-events: none;
}

.segmented {
  display: inline-flex;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  padding: 2px;
  height: 36px;
}

.seg-btn {
  border: 0;
  background: transparent;
  color: var(--ink-muted);
  font: inherit;
  font-size: 0.82rem;
  font-weight: 550;
  padding: 0 0.7rem;
  border-radius: 4px;
  cursor: pointer;
  white-space: nowrap;
}

.seg-btn[aria-pressed="true"] {
  background: var(--surface);
  color: var(--ink);
  box-shadow: inset 0 0 0 1px var(--twilight-line);
}

.status-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  padding: 0.6rem 0;
  font-size: 0.8rem;
  color: var(--ink-muted);
}

.status-bar strong {
  color: var(--ink);
  font-variant-numeric: tabular-nums;
}

.workspace {
  display: grid;
  grid-template-columns: minmax(310px, 0.92fr) minmax(0, 1.38fr);
  gap: 1.25rem;
  align-items: start;
}

.pane {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
}

.list-pane {
  overflow: hidden;
}

.list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.55rem 0.85rem;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: 0.74rem;
  font-weight: 600;
  color: var(--ink-muted);
}

.pkg-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 70vh;
  overflow-y: auto;
}

.pkg-row-btn {
  width: 100%;
  text-align: left;
  border: 0;
  border-bottom: 1px solid var(--border);
  border-left: 3px solid transparent;
  background: var(--surface);
  color: var(--ink);
  padding: 0.62rem 0.8rem;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
  font: inherit;
}

.pkg-list li:last-child .pkg-row-btn {
  border-bottom: 0;
}

.pkg-row-btn:hover {
  background: var(--surface-subtle);
}

.pkg-row-btn[aria-current="true"] {
  background: var(--surface-active);
  border-left-color: var(--twilight);
}

.pkg-row-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
}

.pkg-name-group {
  display: inline-flex;
  align-items: center;
  gap: 0.42rem;
  min-width: 0;
}

.pkg-name {
  font-family: var(--font-mono);
  font-size: 0.86rem;
  font-weight: 650;
  color: var(--ink);
  overflow-wrap: anywhere;
}

.pkg-size {
  font-family: var(--font-mono);
  font-size: 0.76rem;
  color: var(--ink-muted);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.pkg-row-sub {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  font-size: 0.78rem;
  color: var(--ink-muted);
}

.pkg-desc-snippet {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.pkg-counts {
  font-size: 0.72rem;
  color: var(--ink-faint);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.detail-pane {
  position: sticky;
  top: 0.85rem;
  padding: 1.15rem 1.25rem;
}

.detail-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.85rem;
  padding-bottom: 0.7rem;
  border-bottom: 1px solid var(--border);
}

.detail-nav-left {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  flex-wrap: wrap;
}

.mobile-only {
  display: none;
}

.detail-header {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  padding-bottom: 0.9rem;
  border-bottom: 1px solid var(--border);
}

.detail-title-row {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
}

.detail-name {
  margin: 0;
  font-family: var(--font-mono);
  font-size: 1.22rem;
  font-weight: 700;
  color: var(--ink);
  overflow-wrap: anywhere;
}

.detail-version {
  font-family: var(--font-mono);
  font-size: 0.86rem;
  color: var(--navy);
  overflow-wrap: anywhere;
}

.detail-desc {
  margin: 0.2rem 0 0;
  font-size: 0.92rem;
  color: var(--ink-muted);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.badge {
  display: inline-flex;
  align-items: center;
  font-size: 0.71rem;
  font-weight: 600;
  padding: 0.12rem 0.46rem;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink-muted);
  white-space: nowrap;
}

.badge-nautical {
  background: var(--twilight-soft);
  border-color: var(--twilight-line);
  color: var(--twilight);
}

.badge-navy {
  background: var(--navy-soft);
  border-color: var(--border-strong);
  color: var(--navy);
}

.badge-warn {
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 0.75rem 1rem;
  padding: 0.9rem 0;
  border-bottom: 1px solid var(--border);
}

.meta-cell {
  display: flex;
  flex-direction: column;
  gap: 0.16rem;
  min-width: 0;
}

.meta-label {
  font-size: 0.72rem;
  font-weight: 600;
  color: var(--ink-faint);
}

.meta-val {
  font-size: 0.86rem;
  color: var(--ink);
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}

.meta-sub {
  font-size: 0.74rem;
  color: var(--ink-faint);
}

.mono {
  font-family: var(--font-mono);
}

.detail-section {
  padding: 0.9rem 0;
  border-bottom: 1px solid var(--border);
}

.detail-section:last-child {
  border-bottom: 0;
  padding-bottom: 0.1rem;
}

.section-heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
  margin: 0 0 0.5rem;
}

.section-heading h3 {
  margin: 0;
  font-size: 0.88rem;
  font-weight: 650;
  color: var(--ink);
}

.section-note {
  font-size: 0.75rem;
  color: var(--ink-faint);
}

.chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}

.chip-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.28rem 0.55rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--navy);
  font-family: var(--font-mono);
  font-size: 0.79rem;
  cursor: pointer;
}

.chip-btn:hover {
  border-color: var(--twilight);
  background: var(--twilight-soft);
  color: var(--ink);
}

.chip-static {
  display: inline-flex;
  align-items: center;
  padding: 0.24rem 0.52rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: 0.78rem;
  overflow-wrap: anywhere;
}

.dep-table {
  display: flex;
  flex-direction: column;
  gap: 0.42rem;
}

.dep-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  flex-wrap: wrap;
  padding: 0.42rem 0.55rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
}

.dep-raw {
  font-family: var(--font-mono);
  font-size: 0.81rem;
  color: var(--ink);
  overflow-wrap: anywhere;
}

.dep-targets {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  flex-wrap: wrap;
}

.opt-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}

.opt-list li {
  font-family: var(--font-mono);
  font-size: 0.79rem;
  color: var(--ink-muted);
  padding: 0.36rem 0.55rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  overflow-wrap: anywhere;
}

.empty-state {
  padding: 2rem 1.25rem;
  text-align: center;
  color: var(--ink-muted);
}

.empty-state h3 {
  margin: 0 0 0.35rem;
  font-size: 0.96rem;
  color: var(--ink);
}

.empty-state p {
  margin: 0 0 0.85rem;
  font-size: 0.84rem;
}

.limits-section {
  margin-top: 1.5rem;
  padding-top: 1rem;
  border-top: 1px solid var(--twilight-line);
}

.limits-title {
  margin: 0 0 0.55rem;
  font-size: 0.88rem;
  font-weight: 650;
  color: var(--ink);
}

.limits-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 0.75rem 1.25rem;
}

.limit-item {
  border-left: 2px solid var(--twilight-line);
  padding-left: 0.7rem;
  font-size: 0.8rem;
  color: var(--ink-muted);
}

.limit-item strong {
  display: block;
  margin-bottom: 0.15rem;
  font-size: 0.81rem;
  color: var(--ink);
}

.noscript-box {
  margin-bottom: 1rem;
  padding: 0.85rem 1rem;
  border: 1px solid var(--warn-border);
  border-radius: var(--radius);
  background: var(--warn-bg);
  color: var(--warn-ink);
  font-size: 0.85rem;
}

.noscript-table {
  width: 100%;
  border-collapse: collapse;
  margin-top: 0.75rem;
  font-size: 0.8rem;
  background: var(--surface);
  color: var(--ink);
}

.noscript-table th,
.noscript-table td {
  text-align: left;
  padding: 0.42rem 0.55rem;
  border-bottom: 1px solid var(--border);
}

@media (max-width: 960px) {
  .controls {
    grid-template-columns: 1fr 1fr;
  }
  .controls .field-search {
    grid-column: 1 / -1;
  }
}

@media (max-width: 820px) {
  .workspace {
    grid-template-columns: 1fr;
  }
  .pkg-list {
    max-height: 46vh;
  }
  .detail-pane {
    position: static;
  }
  .mobile-only {
    display: inline-flex;
  }
  .stat-strip {
    border-right: 0;
    padding-right: 0;
  }
}

@media (max-width: 560px) {
  .controls {
    grid-template-columns: 1fr;
  }
  .topbar-inner,
  .shell {
    padding-left: 0.85rem;
    padding-right: 0.85rem;
  }
}
"""

CLIENT_JS = r"""
(function () {
  "use strict";

  var dataEl = document.getElementById("nautical-inventory-data");
  if (!dataEl) {
    return;
  }

  var model = JSON.parse(dataEl.textContent || "{}");
  var packages = Array.isArray(model.packages) ? model.packages : [];
  var byName = Object.create(null);
  for (var i = 0; i < packages.length; i += 1) {
    byName[packages[i].name] = packages[i];
  }

  var state = {
    query: "",
    scope: "all",
    license: "",
    sort: "name-asc",
    selected: packages.length > 0 ? packages[0].name : null,
    history: [],
    filtered: packages.slice()
  };

  var searchInput = document.getElementById("pkg-search");
  var scopeAllBtn = document.getElementById("scope-all");
  var scopeNauticalBtn = document.getElementById("scope-nautical");
  var licenseSelect = document.getElementById("license-filter");
  var sortSelect = document.getElementById("sort-order");
  var resetBtn = document.getElementById("reset-filters");
  var statusText = document.getElementById("result-status");
  var listEl = document.getElementById("pkg-list");
  var detailEl = document.getElementById("pkg-detail");
  var themeToggle = document.getElementById("theme-toggle");
  var themeLabel = themeToggle ? themeToggle.querySelector(".theme-label") : null;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined) {
      return "Unlisted";
    }
    if (bytes < 1024) {
      return bytes + " B";
    }
    var units = ["KiB", "MiB", "GiB"];
    var val = bytes;
    for (var idx = 0; idx < units.length; idx += 1) {
      val = val / 1024;
      if (val < 1024 || idx === units.length - 1) {
        return val.toFixed(1) + " " + units[idx];
      }
    }
    return bytes + " B";
  }

  function formatNumber(n) {
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }

  function reasonDisplay(pkg) {
    if (pkg.reason === "dependency") {
      return {
        label: "Dependency (reason 1)",
        note: "Recorded in pacman desc metadata"
      };
    }
    if (pkg.reason === "explicit") {
      return {
        label: "Explicit (reason 0)",
        note: "Recorded in pacman desc metadata"
      };
    }
    if (pkg.reason === "unspecified") {
      return {
        label: "Not recorded",
        note: "Pacman omits reason for explicit installs, intention is not inferred"
      };
    }
    return {
      label: "Metadata value " + String(pkg.reason_raw || pkg.reason),
      note: "Recorded verbatim from pacman desc metadata"
    };
  }

  function populateLicenses() {
    clearNode(licenseSelect);
    var allOpt = el("option", "", "All licenses");
    allOpt.value = "";
    licenseSelect.appendChild(allOpt);

    var licenses = Array.isArray(model.licenses) ? model.licenses : [];
    for (var idx = 0; idx < licenses.length; idx += 1) {
      var item = licenses[idx];
      var opt = el("option", "", item.id + " (" + item.count + ")");
      opt.value = item.id;
      licenseSelect.appendChild(opt);
    }

    var unlistedCount = 0;
    for (var j = 0; j < packages.length; j += 1) {
      if (!packages[j].licenses || packages[j].licenses.length === 0) {
        unlistedCount += 1;
      }
    }
    if (unlistedCount > 0) {
      var noneOpt = el("option", "", "Unlisted (" + unlistedCount + ")");
      noneOpt.value = "__UNLISTED__";
      licenseSelect.appendChild(noneOpt);
    }
  }

  function hasActiveFilters() {
    return Boolean(state.query.trim() || state.scope !== "all" || state.license !== "");
  }

  function matchesQuery(pkg, terms) {
    if (terms.length === 0) {
      return true;
    }
    var haystack = pkg._search;
    for (var idx = 0; idx < terms.length; idx += 1) {
      if (haystack.indexOf(terms[idx]) === -1) {
        return false;
      }
    }
    return true;
  }

  function buildSearchIndex() {
    for (var idx = 0; idx < packages.length; idx += 1) {
      var pkg = packages[idx];
      var parts = [
        pkg.name,
        pkg.version,
        pkg.description || "",
        (pkg.licenses || []).join(" "),
        (pkg.groups || []).join(" "),
        (pkg.provides || []).join(" ")
      ];
      pkg._search = parts.join(" ").toLowerCase();
    }
  }

  function applyFiltersAndSort() {
    var rawQuery = state.query.trim().toLowerCase();
    var terms = rawQuery ? rawQuery.split(/\s+/) : [];
    var out = [];

    for (var idx = 0; idx < packages.length; idx += 1) {
      var pkg = packages[idx];
      if (state.scope === "nautical" && !pkg.nautical) {
        continue;
      }
      if (state.license === "__UNLISTED__") {
        if (pkg.licenses && pkg.licenses.length > 0) {
          continue;
        }
      } else if (state.license !== "") {
        if (!pkg.licenses || pkg.licenses.indexOf(state.license) === -1) {
          continue;
        }
      }
      if (!matchesQuery(pkg, terms)) {
        continue;
      }
      out.push(pkg);
    }

    out.sort(function (a, b) {
      if (state.sort === "name-desc") {
        return b.name.localeCompare(a.name);
      }
      if (state.sort === "size-desc") {
        var sa = a.installed_size === null ? -1 : a.installed_size;
        var sb = b.installed_size === null ? -1 : b.installed_size;
        if (sb !== sa) {
          return sb - sa;
        }
        return a.name.localeCompare(b.name);
      }
      if (state.sort === "size-asc") {
        var s1 = a.installed_size === null ? Number.MAX_SAFE_INTEGER : a.installed_size;
        var s2 = b.installed_size === null ? Number.MAX_SAFE_INTEGER : b.installed_size;
        if (s1 !== s2) {
          return s1 - s2;
        }
        return a.name.localeCompare(b.name);
      }
      if (state.sort === "rev-desc") {
        var ra = a.required_by ? a.required_by.length : 0;
        var rb = b.required_by ? b.required_by.length : 0;
        if (rb !== ra) {
          return rb - ra;
        }
        return a.name.localeCompare(b.name);
      }
      return a.name.localeCompare(b.name);
    });

    state.filtered = out;
    // Keep an explicit selection while it is visible. An exact package
    // name takes precedence over incidental matches in a description.
    var exact = out.find(function (pkg) { return pkg.name.toLowerCase() === rawQuery; });
    if (exact) {
      state.selected = exact.name;
    } else if (!out.some(function (pkg) { return pkg.name === state.selected; })) {
      state.selected = out.length ? out[0].name : null;
    }

    resetBtn.disabled = !hasActiveFilters();
    renderStatus();
    renderList();
    renderDetail();
  }

  function renderStatus() {
    clearNode(statusText);
    var shown = state.filtered.length;
    var total = packages.length;
    statusText.appendChild(document.createTextNode("Showing "));
    statusText.appendChild(el("strong", "", formatNumber(shown)));
    statusText.appendChild(document.createTextNode(" of "));
    statusText.appendChild(el("strong", "", formatNumber(total)));
    statusText.appendChild(document.createTextNode(" packages"));

    var tags = [];
    if (state.scope === "nautical") {
      tags.push("Nautical packages");
    }
    if (state.license === "__UNLISTED__") {
      tags.push("license Unlisted");
    } else if (state.license) {
      tags.push("license " + state.license);
    }
    if (state.query.trim()) {
      tags.push("matching \"" + state.query.trim() + "\"");
    }
    if (tags.length > 0) {
      statusText.appendChild(document.createTextNode(" — " + tags.join(", ")));
    }
  }

  function renderList() {
    clearNode(listEl);

    if (packages.length === 0) {
      var emptyInv = el("li", "empty-state");
      emptyInv.appendChild(el("h3", "", "No packages in this snapshot"));
      emptyInv.appendChild(el("p", "", "The exported package inventory contains zero entries."));
      listEl.appendChild(emptyInv);
      return;
    }

    if (state.filtered.length === 0) {
      var empty = el("li", "empty-state");
      empty.appendChild(el("h3", "", "No matching packages"));
      empty.appendChild(
        el("p", "", "Adjust your search terms, license filter, or Nautical scope to view installed packages.")
      );
      var clearBtn = el("button", "btn", "Clear filters");
      clearBtn.type = "button";
      clearBtn.addEventListener("click", resetFilters);
      empty.appendChild(clearBtn);
      listEl.appendChild(empty);
      return;
    }

    var frag = document.createDocumentFragment();
    for (var idx = 0; idx < state.filtered.length; idx += 1) {
      var pkg = state.filtered[idx];
      var li = document.createElement("li");
      var btn = el("button", "pkg-row-btn");
      btn.type = "button";
      btn.setAttribute("data-pkg", pkg.name);
      if (pkg.name === state.selected) {
        btn.setAttribute("aria-current", "true");
      }

      var top = el("span", "pkg-row-top");
      var nameGroup = el("span", "pkg-name-group");
      nameGroup.appendChild(el("span", "pkg-name", pkg.name));
      if (pkg.nautical) {
        nameGroup.appendChild(el("span", "badge badge-nautical", "Nautical"));
      }
      top.appendChild(nameGroup);
      top.appendChild(el("span", "pkg-size", formatBytes(pkg.installed_size)));
      btn.appendChild(top);

      var sub = el("span", "pkg-row-sub");
      var firstLine = (pkg.description || "No description in metadata").split("\n")[0];
      sub.appendChild(el("span", "pkg-desc-snippet", firstLine));
      var depCount = pkg.depends ? pkg.depends.length : 0;
      var revCount = pkg.required_by ? pkg.required_by.length : 0;
      sub.appendChild(el("span", "pkg-counts", depCount + " req / " + revCount + " rev"));
      btn.appendChild(sub);

      li.appendChild(btn);
      frag.appendChild(li);
    }
    listEl.appendChild(frag);
  }

  function selectPackage(name, pushHistory, scrollDetail) {
    if (!name || !byName[name]) {
      return;
    }
    if (pushHistory && state.selected && state.selected !== name) {
      state.history.push(state.selected);
      if (state.history.length > 60) {
        state.history.shift();
      }
    }
    state.selected = name;

    var buttons = listEl.querySelectorAll(".pkg-row-btn");
    for (var idx = 0; idx < buttons.length; idx += 1) {
      var b = buttons[idx];
      if (b.getAttribute("data-pkg") === name) {
        b.setAttribute("aria-current", "true");
      } else {
        b.removeAttribute("aria-current");
      }
    }

    renderDetail();
    if (scrollDetail && window.innerWidth <= 820) {
      detailEl.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function goBack() {
    while (state.history.length > 0) {
      var prev = state.history.pop();
      if (prev && byName[prev]) {
        selectPackage(prev, false, false);
        return;
      }
    }
  }

  function renderDetail() {
    clearNode(detailEl);

    if (!state.selected || !byName[state.selected]) {
      var empty = el("div", "empty-state");
      empty.appendChild(el("h3", "", "No matching package"));
      empty.appendChild(
        el("p", "", "Try a shorter search or reset the filters to browse the installed packages.")
      );
      detailEl.appendChild(empty);
      return;
    }

    var pkg = byName[state.selected];

    var nav = el("div", "detail-nav");
    var navLeft = el("div", "detail-nav-left");

    var backBtn = el("button", "btn btn-subtle", "Back");
    backBtn.type = "button";
    backBtn.disabled = state.history.length === 0;
    backBtn.title = "Return to previous package (Alt+Left)";
    backBtn.addEventListener("click", goBack);
    navLeft.appendChild(backBtn);

    var toListBtn = el("button", "btn btn-subtle mobile-only", "Jump to list");
    toListBtn.type = "button";
    toListBtn.addEventListener("click", function () {
      listEl.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    navLeft.appendChild(toListBtn);

    nav.appendChild(navLeft);
    nav.appendChild(
      el("span", "section-note", "Name-only resolution with no version solving")
    );
    detailEl.appendChild(nav);

    var header = el("div", "detail-header");
    var titleRow = el("div", "detail-title-row");
    titleRow.appendChild(el("h2", "detail-name", pkg.name));
    if (pkg.nautical) {
      titleRow.appendChild(el("span", "badge badge-nautical", "Nautical package"));
    }
    if (pkg.arch) {
      titleRow.appendChild(el("span", "badge", pkg.arch));
    }
    header.appendChild(titleRow);
    header.appendChild(el("div", "detail-version", pkg.version));
    header.appendChild(
      el("p", "detail-desc", pkg.description || "No description recorded in pacman metadata.")
    );
    detailEl.appendChild(header);

    var metaGrid = el("div", "meta-grid");

    var sizeCell = el("div", "meta-cell");
    sizeCell.appendChild(el("span", "meta-label", "Installed size"));
    sizeCell.appendChild(el("span", "meta-val mono", formatBytes(pkg.installed_size)));
    if (pkg.installed_size !== null && pkg.installed_size !== undefined) {
      sizeCell.appendChild(
        el("span", "meta-sub mono", formatNumber(pkg.installed_size) + " bytes")
      );
    }
    metaGrid.appendChild(sizeCell);

    var reasonInfo = reasonDisplay(pkg);
    var reasonCell = el("div", "meta-cell");
    reasonCell.appendChild(el("span", "meta-label", "Pacman reason metadata"));
    reasonCell.appendChild(el("span", "meta-val", reasonInfo.label));
    reasonCell.appendChild(el("span", "meta-sub", reasonInfo.note));
    metaGrid.appendChild(reasonCell);

    var groupCell = el("div", "meta-cell");
    groupCell.appendChild(el("span", "meta-label", "Groups"));
    if (pkg.groups && pkg.groups.length > 0) {
      groupCell.appendChild(el("span", "meta-val mono", pkg.groups.join(", ")));
    } else {
      groupCell.appendChild(el("span", "meta-val", "None"));
    }
    metaGrid.appendChild(groupCell);

    var countCell = el("div", "meta-cell");
    countCell.appendChild(el("span", "meta-label", "Direct links"));
    var reqLen = pkg.depends ? pkg.depends.length : 0;
    var revLen = pkg.required_by ? pkg.required_by.length : 0;
    countCell.appendChild(
      el("span", "meta-val", reqLen + " required / " + revLen + " reverse")
    );
    metaGrid.appendChild(countCell);

    detailEl.appendChild(metaGrid);

    var licSec = el("section", "detail-section");
    var licHead = el("div", "section-heading");
    licHead.appendChild(el("h3", "", "Packaged license identifiers"));
    licHead.appendChild(el("span", "section-note", "Metadata labels only, not a legal review"));
    licSec.appendChild(licHead);

    var licChips = el("div", "chip-list");
    if (pkg.licenses && pkg.licenses.length > 0) {
      for (var l = 0; l < pkg.licenses.length; l += 1) {
        (function (licId) {
          var licBtn = el("button", "chip-btn", licId);
          licBtn.type = "button";
          licBtn.title = "Filter list by this license identifier";
          licBtn.addEventListener("click", function () {
            state.license = licId;
            licenseSelect.value = licId;
            applyFiltersAndSort();
          });
          licChips.appendChild(licBtn);
        })(pkg.licenses[l]);
      }
    } else {
      licChips.appendChild(el("span", "chip-static", "Unlisted in metadata"));
    }
    licSec.appendChild(licChips);
    detailEl.appendChild(licSec);

    if (pkg.provides && pkg.provides.length > 0) {
      var provSec = el("section", "detail-section");
      var provHead = el("div", "section-heading");
      provHead.appendChild(el("h3", "", "Provides (" + pkg.provides.length + ")"));
      provHead.appendChild(el("span", "section-note", "Exact metadata strings"));
      provSec.appendChild(provHead);

      var provChips = el("div", "chip-list");
      for (var p = 0; p < pkg.provides.length; p += 1) {
        provChips.appendChild(el("span", "chip-static", pkg.provides[p]));
      }
      provSec.appendChild(provChips);
      detailEl.appendChild(provSec);
    }

    var depSec = el("section", "detail-section");
    var depHead = el("div", "section-heading");
    depHead.appendChild(el("h3", "", "Direct requirements (" + reqLen + ")"));
    depHead.appendChild(el("span", "section-note", "Exact strings kept, name-matched only"));
    depSec.appendChild(depHead);

    if (reqLen === 0) {
      depSec.appendChild(el("span", "section-note", "No direct dependencies listed in metadata."));
    } else {
      var depTable = el("div", "dep-table");
      for (var d = 0; d < pkg.depends.length; d += 1) {
        var dep = pkg.depends[d];
        var row = el("div", "dep-row");
        row.appendChild(el("span", "dep-raw", dep.raw));

        var targetsWrap = el("div", "dep-targets");
        if (dep.match === "package" && dep.targets && dep.targets.length > 0) {
          for (var t1 = 0; t1 < dep.targets.length; t1 += 1) {
            (function (targetName) {
              var linkBtn = el("button", "chip-btn", targetName);
              linkBtn.type = "button";
              linkBtn.addEventListener("click", function () {
                selectPackage(targetName, true, true);
              });
              targetsWrap.appendChild(linkBtn);
            })(dep.targets[t1]);
          }
        } else if (dep.match === "virtual" && dep.targets && dep.targets.length > 0) {
          targetsWrap.appendChild(el("span", "badge badge-navy", "Virtual provider"));
          for (var t2 = 0; t2 < dep.targets.length; t2 += 1) {
            (function (providerName) {
              var provBtn = el("button", "chip-btn", providerName);
              provBtn.type = "button";
              provBtn.addEventListener("click", function () {
                selectPackage(providerName, true, true);
              });
              targetsWrap.appendChild(provBtn);
            })(dep.targets[t2]);
          }
        } else {
          targetsWrap.appendChild(el("span", "badge badge-warn", "Unresolved name"));
        }

        row.appendChild(targetsWrap);
        depTable.appendChild(row);
      }
      depSec.appendChild(depTable);
    }
    detailEl.appendChild(depSec);

    var revSec = el("section", "detail-section");
    var revHead = el("div", "section-heading");
    revHead.appendChild(el("h3", "", "Directly needed by (" + revLen + ")"));
    revHead.appendChild(el("span", "section-note", "Direct metadata links only, no removal advice"));
    revSec.appendChild(revHead);

    if (revLen === 0) {
      revSec.appendChild(
        el("span", "section-note", "No installed package directly lists this package or its provides.")
      );
    } else {
      var revChips = el("div", "chip-list");
      for (var r = 0; r < pkg.required_by.length; r += 1) {
        (function (entry) {
          var label = entry.via ? entry.package + " (via " + entry.via + ")" : entry.package;
          var revBtn = el("button", "chip-btn", label);
          revBtn.type = "button";
          revBtn.title = "Inspect " + entry.package;
          revBtn.addEventListener("click", function () {
            selectPackage(entry.package, true, true);
          });
          revChips.appendChild(revBtn);
        })(pkg.required_by[r]);
      }
      revSec.appendChild(revChips);
    }
    detailEl.appendChild(revSec);

    if (pkg.optdepends && pkg.optdepends.length > 0) {
      var optSec = el("section", "detail-section");
      var optHead = el("div", "section-heading");
      optHead.appendChild(el("h3", "", "Optional dependencies (" + pkg.optdepends.length + ")"));
      optHead.appendChild(el("span", "section-note", "Informational pacman metadata only"));
      optSec.appendChild(optHead);

      var optList = el("ul", "opt-list");
      for (var o = 0; o < pkg.optdepends.length; o += 1) {
        optList.appendChild(el("li", "", pkg.optdepends[o]));
      }
      optSec.appendChild(optList);
      detailEl.appendChild(optSec);
    }
  }

  function resetFilters() {
    state.query = "";
    state.scope = "all";
    state.license = "";
    searchInput.value = "";
    licenseSelect.value = "";
    scopeAllBtn.setAttribute("aria-pressed", "true");
    scopeNauticalBtn.setAttribute("aria-pressed", "false");
    applyFiltersAndSort();
  }

  function moveSelection(delta) {
    if (state.filtered.length === 0) {
      return;
    }
    var currentIdx = -1;
    for (var idx = 0; idx < state.filtered.length; idx += 1) {
      if (state.filtered[idx].name === state.selected) {
        currentIdx = idx;
        break;
      }
    }
    var nextIdx = currentIdx === -1 ? 0 : currentIdx + delta;
    if (nextIdx < 0) {
      nextIdx = 0;
    }
    if (nextIdx >= state.filtered.length) {
      nextIdx = state.filtered.length - 1;
    }
    var nextPkg = state.filtered[nextIdx];
    selectPackage(nextPkg.name, false, false);
    var activeBtn = listEl.querySelector('.pkg-row-btn[aria-current="true"]');
    if (activeBtn && typeof activeBtn.scrollIntoView === "function") {
      activeBtn.scrollIntoView({ block: "nearest" });
    }
  }

  listEl.addEventListener("click", function (event) {
    var target = event.target;
    while (target && target !== listEl) {
      if (target.classList && target.classList.contains("pkg-row-btn")) {
        var name = target.getAttribute("data-pkg");
        selectPackage(name, true, true);
        return;
      }
      target = target.parentNode;
    }
  });

  searchInput.addEventListener("input", function () {
    state.query = searchInput.value;
    applyFiltersAndSort();
  });

  scopeAllBtn.addEventListener("click", function () {
    state.scope = "all";
    scopeAllBtn.setAttribute("aria-pressed", "true");
    scopeNauticalBtn.setAttribute("aria-pressed", "false");
    applyFiltersAndSort();
  });

  scopeNauticalBtn.addEventListener("click", function () {
    state.scope = "nautical";
    scopeAllBtn.setAttribute("aria-pressed", "false");
    scopeNauticalBtn.setAttribute("aria-pressed", "true");
    applyFiltersAndSort();
  });

  licenseSelect.addEventListener("change", function () {
    state.license = licenseSelect.value;
    applyFiltersAndSort();
  });

  sortSelect.addEventListener("change", function () {
    state.sort = sortSelect.value;
    applyFiltersAndSort();
  });

  resetBtn.addEventListener("click", resetFilters);

  if (themeToggle) {
    themeToggle.addEventListener("click", function () {
      var root = document.documentElement;
      if (root.getAttribute("data-theme") === "twilight") {
        root.removeAttribute("data-theme");
        if (themeLabel) {
          themeLabel.textContent = "Twilight";
        }
      } else {
        root.setAttribute("data-theme", "twilight");
        if (themeLabel) {
          themeLabel.textContent = "Paper";
        }
      }
    });
  }

  document.addEventListener("keydown", function (event) {
    var tag = event.target && event.target.tagName ? event.target.tagName.toLowerCase() : "";
    var inField = tag === "input" || tag === "select" || tag === "textarea";

    if (event.key === "/" && !inField && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
      return;
    }
    if (event.key === "Escape" && event.target === searchInput) {
      if (searchInput.value) {
        searchInput.value = "";
        state.query = "";
        applyFiltersAndSort();
      } else {
        searchInput.blur();
      }
      return;
    }
    if (event.altKey && event.key === "ArrowLeft") {
      event.preventDefault();
      goBack();
      return;
    }
    if ((!inField || event.target === searchInput) && event.key === "ArrowDown") {
      event.preventDefault();
      moveSelection(1);
      return;
    }
    if ((!inField || event.target === searchInput) && event.key === "ArrowUp") {
      event.preventDefault();
      moveSelection(-1);
    }
  });

  buildSearchIndex();
  populateLicenses();
  applyFiltersAndSort();
})();
"""


def _render_noscript_fallback(model: dict[str, Any]) -> str:
    """Render a static read-only summary table when JavaScript is disabled."""
    packages = model.get("packages", [])
    rows: list[str] = []
    for pkg in packages[:50]:
        licenses = ", ".join(pkg.get("licenses", [])) or "Unlisted"
        rows.append(
            "<tr>"
            f'<td class="mono">{esc(pkg["name"])}</td>'
            f'<td class="mono">{esc(pkg["version"])}</td>'
            f'<td class="mono">{esc(_format_bytes_py(pkg.get("installed_size")))}</td>'
            f"<td>{esc(licenses)}</td>"
            f"<td>{esc(pkg.get('description') or '')}</td>"
            "</tr>"
        )
    extra_note = ""
    if len(packages) > 50:
        extra_note = (
            f" Showing the first 50 of {len(packages)} installed packages. "
            "Enable JavaScript or read the JSON export to browse the full list."
        )
    table_html = ""
    if rows:
        table_html = (
            '<table class="noscript-table">'
            "<thead><tr>"
            "<th>Package</th><th>Version</th><th>Size</th><th>License</th><th>Description</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody>"
            "</table>"
        )
    return (
        "<noscript>"
        '<div class="noscript-box">'
        "JavaScript is disabled. Interactive search, filtering, and dependency navigation require local JavaScript."
        f"{esc(extra_note)}"
        f"{table_html}"
        "</div>"
        "</noscript>"
    )


def render_html(model: dict[str, Any]) -> str:
    """Build the complete self-contained offline HTML package explorer."""
    release = model.get("release", "Nautical 0.1.0")
    summary = model.get("summary", {})
    pkg_count = int(summary.get("package_count", 0))
    nautical_count = int(summary.get("nautical_count", 0))
    total_bytes = int(summary.get("total_installed_bytes", 0))
    license_count = int(summary.get("unique_licenses", 0))

    embedded_json = safe_json_for_script(model)
    noscript_block = _render_noscript_fallback(model)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP_POLICY}">
<meta name="color-scheme" content="light dark">
<title>{esc(release)} — Desktop Package Explorer</title>
<style>
{CSS_STYLES}
</style>
</head>
<body>
<a class="skip-link" href="#main-content">Skip to package explorer</a>

<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <span class="brand-mark">{svg_icon("compass", 18)}</span>
      <div>
        <h1 class="brand-title">{esc(release)} Package Explorer</h1>
        <p class="brand-sub">Offline installed-system SquashFS metadata snapshot</p>
      </div>
    </div>
    <div class="topbar-meta">
      <div class="stat-strip" aria-label="Inventory summary">
        <div class="stat-item">
          <span class="stat-value">{pkg_count:,}</span>
          <span class="stat-label">Packages</span>
        </div>
        <div class="stat-item">
          <span class="stat-value">{nautical_count:,}</span>
          <span class="stat-label">Nautical</span>
        </div>
        <div class="stat-item">
          <span class="stat-value">{esc(_format_bytes_py(total_bytes))}</span>
          <span class="stat-label">Installed size</span>
        </div>
        <div class="stat-item">
          <span class="stat-value">{license_count:,}</span>
          <span class="stat-label">License IDs</span>
        </div>
      </div>
      <button type="button" id="theme-toggle" class="btn btn-subtle" aria-label="Switch color theme">
        <span class="icon-moon">{svg_icon("moon", 15)}</span>
        <span class="icon-sun">{svg_icon("sun", 15)}</span>
        <span class="theme-label">Twilight</span>
      </button>
    </div>
  </div>
</header>

<main id="main-content" class="shell">
  {noscript_block}

  <section class="controls" aria-label="Filter and sort packages">
    <div class="field field-search">
      <label for="pkg-search">Search name, description, provides, groups, or license</label>
      <div class="search-wrap">
        {svg_icon("search", 15)}
        <input id="pkg-search" class="input" type="search" placeholder="Filter packages..." autocomplete="off">
        <span class="kbd-hint" aria-hidden="true">/</span>
      </div>
    </div>

    <div class="field">
      <label id="scope-label">Scope</label>
      <div class="segmented" role="group" aria-labelledby="scope-label">
        <button type="button" id="scope-all" class="seg-btn" aria-pressed="true">All</button>
        <button type="button" id="scope-nautical" class="seg-btn" aria-pressed="false">Nautical</button>
      </div>
    </div>

    <div class="field">
      <label for="license-filter">License identifier</label>
      <select id="license-filter" class="select">
        <option value="">All licenses</option>
      </select>
    </div>

    <div class="field">
      <label for="sort-order">Sort order</label>
      <select id="sort-order" class="select">
        <option value="name-asc">Name A to Z</option>
        <option value="name-desc">Name Z to A</option>
        <option value="size-desc">Size largest first</option>
        <option value="size-asc">Size smallest first</option>
        <option value="rev-desc">Most reverse links</option>
      </select>
    </div>

    <div class="field">
      <label class="sr-only" for="reset-filters">Reset filters</label>
      <button type="button" id="reset-filters" class="btn" disabled>Reset</button>
    </div>
  </section>

  <div class="status-bar">
    <div id="result-status" aria-live="polite"></div>
    <div>Use Up and Down arrows to browse, slash to search, and Alt+Left to go back</div>
  </div>

  <div class="workspace">
    <section class="pane list-pane" aria-label="Installed packages">
      <div class="list-head">
        <span>Package</span>
        <span>Installed size</span>
      </div>
      <ul id="pkg-list" class="pkg-list"></ul>
    </section>

    <article id="pkg-detail" class="pane detail-pane" aria-label="Package details"></article>
  </div>

  <section class="limits-section" aria-labelledby="limits-heading">
    <h2 id="limits-heading" class="limits-title">Scope and limits</h2>
    <div class="limits-grid">
      <div class="limit-item">
        <strong>Base installed target only</strong>
        Reflects pacman metadata extracted from the base installed-system SquashFS image. Optional model weights, extra runtime payloads, live environment packages, embedded dependencies, and later system changes are outside scope.
      </div>
      <div class="limit-item">
        <strong>Metadata license labels only</strong>
        License identifiers are copied from Arch pacman desc metadata and do not represent a legal license review or compliance audit.
      </div>
      <div class="limit-item">
        <strong>Name-only dependency links</strong>
        Direct requirements and reverse links match package names and known virtual provides by name only without version constraint solving.
      </div>
      <div class="limit-item">
        <strong>No removal or intention claims</strong>
        Missing pacman reason fields are not used to infer installation intention. This explorer makes no necessity claims and does not recommend removing any package.
      </div>
    </div>
  </section>
</main>

<script id="nautical-inventory-data" type="application/json">{embedded_json}</script>
<script>
{CLIENT_JS}
</script>
</body>
</html>
"""
