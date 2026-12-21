"""Inline CSS and SVG icon helpers for the Nautical profile configurator."""

from __future__ import annotations

SVG_PATHS = {
    "compass": (
        '<path transform="scale(.09375)" fill="currentColor" stroke="none" fill-rule="evenodd" d="M128 14L155 101L242 128L155 155L128 242L101 155L14 128L101 101ZM128 58L143 113L198 128L143 143L128 198L113 143L58 128L113 113ZM128 90L137 119L166 128L137 137L128 166L119 137L90 128L119 119Z"/>'
    ),
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
        'M2.5 12h2M19.5 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'
    ),
    "moon": '<path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5z"/>',
    "layers": (
        '<path d="M12 4l8 4-8 4-8-4 8-4z"/>'
        '<path d="M4 12l8 4 8-4"/>'
        '<path d="M4 16l8 4 8-4"/>'
    ),
    "alert": (
        '<path d="M12 3.5L21 19H3L12 3.5z"/>'
        '<path d="M12 9.5v4.5"/>'
        '<circle cx="12" cy="16.4" r="0.7" fill="currentColor" stroke="none"/>'
    ),
    "lock": (
        '<rect x="5" y="11" width="14" height="9" rx="2"/>'
        '<path d="M8 11V8a4 4 0 0 1 8 0v3"/>'
    ),
    "terminal": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M7.5 9.5l3 2.5-3 2.5M12.5 14.5h4"/>'
    ),
    "compare": (
        '<rect x="3" y="4" width="7" height="16" rx="1.5"/>'
        '<rect x="14" y="4" width="7" height="16" rx="1.5"/>'
    ),
}


def svg_icon(name: str, size: int = 18) -> str:
    """Return a clean inline SVG line icon."""
    body = SVG_PATHS[name]
    return (
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="1.6" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{body}</svg>"
    )


CSS_STYLES = """
:root {
  --bg: #f6f8fb;
  --surface: #ffffff;
  --surface-subtle: #eef3f9;
  --ink: #0f2035;
  --ink-muted: #475c73;
  --ink-faint: #63788f;
  --accent: #1856b8;
  --accent-soft: #e6f0fc;
  --accent-strong: #0e3b7a;
  --border: #d5e0ec;
  --border-strong: #afc2d8;
  --code-bg: #f0f4fa;
  --warn-bg: #fff8ea;
  --warn-border: #dfbf82;
  --warn-ink: #644006;
  --danger-bg: #fdf1f1;
  --danger-border: #e4b4b4;
  --danger-ink: #7a1c1c;
  --ok-bg: #eaf6f0;
  --ok-border: #a5d3bb;
  --ok-ink: #135334;
  --shadow: 0 1px 2px rgba(15, 32, 53, 0.05), 0 6px 18px rgba(15, 32, 53, 0.04);
  --radius: 10px;
  --radius-sm: 6px;
  --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: "Cascadia Mono", "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
}

@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #07101c;
    --surface: #0d1a2c;
    --surface-subtle: #12233b;
    --ink: #eaf1fa;
    --ink-muted: #9eb5cf;
    --ink-faint: #7b95b3;
    --accent: #63b3ff;
    --accent-soft: #132c4c;
    --accent-strong: #a7d5ff;
    --border: #1b314e;
    --border-strong: #2d4e78;
    --code-bg: #091423;
    --warn-bg: #241b0d;
    --warn-border: #6d5020;
    --warn-ink: #f4d491;
    --danger-bg: #2a1216;
    --danger-border: #76333d;
    --danger-ink: #f5b4be;
    --ok-bg: #0e241b;
    --ok-border: #255b44;
    --ok-ink: #9be0be;
    --shadow: 0 1px 2px rgba(0, 0, 0, 0.35), 0 10px 24px rgba(0, 0, 0, 0.25);
  }
}

:root[data-theme="twilight"] {
  --bg: #07101c;
  --surface: #0d1a2c;
  --surface-subtle: #12233b;
  --ink: #eaf1fa;
  --ink-muted: #9eb5cf;
  --ink-faint: #7b95b3;
  --accent: #63b3ff;
  --accent-soft: #132c4c;
  --accent-strong: #a7d5ff;
  --border: #1b314e;
  --border-strong: #2d4e78;
  --code-bg: #091423;
  --warn-bg: #241b0d;
  --warn-border: #6d5020;
  --warn-ink: #f4d491;
  --danger-bg: #2a1216;
  --danger-border: #76333d;
  --danger-ink: #f5b4be;
  --ok-bg: #0e241b;
  --ok-border: #255b44;
  --ok-ink: #9be0be;
  --shadow: 0 1px 2px rgba(0, 0, 0, 0.35), 0 10px 24px rgba(0, 0, 0, 0.25);
}

*, *::before, *::after { box-sizing: border-box; }

html {
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font-sans);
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
  background: var(--accent);
  color: #ffffff;
  padding: 0.6rem 1rem;
  z-index: 100;
}
.skip-link:focus { left: 1rem; top: 0.75rem; border-radius: var(--radius-sm); }

.icon { flex-shrink: 0; vertical-align: -0.15em; }
.icon-sun { display: none; }
:root[data-theme="twilight"] .icon-sun { display: inline-flex; }
:root[data-theme="twilight"] .icon-moon { display: none; }

.topbar {
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
}

.topbar-inner {
  max-width: 1180px;
  margin: 0 auto;
  padding: 0.75rem 1.25rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1rem;
}

.brand {
  display: flex;
  align-items: center;
  gap: 0.65rem;
}

.brand-mark {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  background: var(--accent);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.brand-title {
  margin: 0;
  font-size: 1.02rem;
  font-weight: 650;
  letter-spacing: -0.01em;
}

.brand-meta {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
  margin-top: 0.1rem;
}

.topbar-actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.nav-links {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  flex-wrap: wrap;
}

.nav-links a {
  color: var(--ink-muted);
  text-decoration: none;
  font-size: 0.85rem;
  font-weight: 500;
  padding: 0.35rem 0.6rem;
  border-radius: var(--radius-sm);
}

.nav-links a:hover, .nav-links a:focus-visible {
  background: var(--surface-subtle);
  color: var(--ink);
  outline: 2px solid var(--accent);
  outline-offset: 1px;
}

.btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.42rem 0.8rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--ink);
  font: inherit;
  font-size: 0.85rem;
  font-weight: 550;
  cursor: pointer;
}

.btn:hover:not(:disabled) {
  background: var(--surface-subtle);
  border-color: var(--accent);
}

.btn:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-secondary {
  background: var(--surface-subtle);
}

.shell {
  max-width: 1180px;
  margin: 0 auto;
  padding: 1.25rem 1.25rem 3.5rem;
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
}

.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.15rem 1.25rem;
  box-shadow: var(--shadow);
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.75rem 1rem;
  flex-wrap: wrap;
  margin-bottom: 0.9rem;
  padding-bottom: 0.65rem;
  border-bottom: 1px solid var(--border);
}

.section-title {
  margin: 0;
  font-size: 1.12rem;
  font-weight: 650;
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.section-sub {
  margin: 0.2rem 0 0;
  font-size: 0.88rem;
  color: var(--ink-muted);
  max-width: 78ch;
}

.pill {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.75rem;
  font-weight: 600;
  padding: 0.14rem 0.52rem;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink-muted);
  white-space: nowrap;
}

.pill-accent {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent-strong);
}

.pill-ok {
  background: var(--ok-bg);
  border-color: var(--ok-border);
  color: var(--ok-ink);
}

.pill-warn {
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}

.pill-danger {
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-ink);
}

.notice-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 0.75rem;
}

.notice {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.7rem 0.85rem;
  background: var(--surface-subtle);
  font-size: 0.85rem;
}

.notice-warn {
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}

.notice-danger {
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-ink);
}

.notice-ok {
  background: var(--ok-bg);
  border-color: var(--ok-border);
  color: var(--ok-ink);
}

.notice strong {
  display: block;
  margin-bottom: 0.2rem;
  font-size: 0.84rem;
}

.profile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 0.85rem;
}

.profile-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  padding: 0.9rem 1rem;
  border-radius: var(--radius-sm);
  border: 2px solid var(--border);
  background: var(--surface);
  color: var(--ink);
  text-align: left;
  cursor: pointer;
  font: inherit;
}

.profile-card:hover {
  border-color: var(--border-strong);
  background: var(--surface-subtle);
}

.profile-card:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.profile-card[aria-pressed="true"] {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.profile-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.profile-name {
  font-family: var(--font-mono);
  font-size: 0.96rem;
  font-weight: 700;
}

.profile-desc {
  font-size: 0.84rem;
  color: var(--ink-muted);
  margin: 0;
}

.profile-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin-top: auto;
  padding-top: 0.3rem;
}

.stats-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 0.75rem;
  margin-bottom: 0.95rem;
}

.stat-box {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.75rem 0.85rem;
  background: var(--surface-subtle);
}

.stat-label {
  font-size: 0.74rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--ink-muted);
}

.stat-value {
  font-family: var(--font-mono);
  font-size: 1.25rem;
  font-weight: 700;
  margin: 0.15rem 0;
}

.stat-sub {
  font-size: 0.78rem;
  color: var(--ink-muted);
}

.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  align-items: center;
}

.mono {
  font-family: var(--font-mono);
  font-size: 0.84rem;
}

.muted {
  color: var(--ink-muted);
  font-size: 0.86rem;
}

.component-list {
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
}

.component-row {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.8rem 0.95rem;
  background: var(--surface);
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 0.75rem;
  align-items: start;
}

.component-row.state-pinned {
  background: var(--surface-subtle);
}

.component-row.state-omitted,
.component-row.state-cascaded,
.component-row.state-base-omitted {
  background: var(--code-bg);
  border-style: dashed;
}

.comp-check {
  width: 1.15rem;
  height: 1.15rem;
  margin-top: 0.18rem;
  accent-color: var(--accent);
  cursor: pointer;
}

.comp-check:disabled {
  cursor: not-allowed;
}

.comp-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
  margin-bottom: 0.25rem;
}

.comp-title {
  font-family: var(--font-mono);
  font-weight: 700;
  font-size: 0.94rem;
}

.comp-pkg {
  font-family: var(--font-mono);
  font-size: 0.82rem;
  color: var(--ink-muted);
}

.comp-desc {
  margin: 0 0 0.4rem;
  font-size: 0.86rem;
}

.comp-details {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem 1.1rem;
  font-size: 0.8rem;
  color: var(--ink-muted);
}

.comp-reason {
  margin-top: 0.4rem;
  padding: 0.4rem 0.6rem;
  border-radius: var(--radius-sm);
  font-size: 0.82rem;
  border: 1px solid var(--warn-border);
  background: var(--warn-bg);
  color: var(--warn-ink);
}

.comp-risk {
  margin-top: 0.35rem;
  font-size: 0.8rem;
  color: var(--ink-muted);
}

.comp-risk.risk-essential {
  color: var(--danger-ink);
  font-weight: 600;
}

.comp-risk.risk-caution,
.comp-risk.risk-moderate {
  color: var(--warn-ink);
}

.diff-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 0.85rem;
}

.diff-box {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.8rem 0.9rem;
  background: var(--surface-subtle);
}

.diff-box h3 {
  margin: 0 0 0.45rem;
  font-size: 0.9rem;
  font-weight: 650;
}

.compact-list {
  margin: 0;
  padding-left: 1.15rem;
  font-size: 0.83rem;
}

.compact-list li {
  margin-bottom: 0.25rem;
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.65rem;
  align-items: end;
  margin-bottom: 0.85rem;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  min-width: 210px;
  flex: 1 1 220px;
}

.field label {
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--ink-muted);
}

.field input,
.field select {
  padding: 0.48rem 0.65rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--ink);
  font: inherit;
  font-size: 0.88rem;
}

.field input:focus-visible,
.field select:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
}

.table-wrap {
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}

.pkg-scroll {
  max-height: 430px;
  overflow-y: auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.84rem;
}

th, td {
  text-align: left;
  padding: 0.52rem 0.7rem;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}

th {
  background: var(--surface-subtle);
  font-weight: 650;
  color: var(--ink);
  position: sticky;
  top: 0;
  z-index: 2;
}

tr:last-child td {
  border-bottom: none;
}

.code-block {
  margin: 0.45rem 0 0;
  padding: 0.85rem 1rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--code-bg);
  font-family: var(--font-mono);
  font-size: 0.82rem;
  line-height: 1.5;
  overflow-x: auto;
  white-space: pre;
  user-select: all;
}

.snippet-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 1rem;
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

.no-js-note {
  border: 1px solid var(--warn-border);
  background: var(--warn-bg);
  color: var(--warn-ink);
  border-radius: var(--radius-sm);
  padding: 0.8rem 1rem;
  font-size: 0.88rem;
}

@media print {
  :root, :root[data-theme="twilight"] {
    --bg: #ffffff;
    --surface: #ffffff;
    --surface-subtle: #f5f7fa;
    --ink: #000000;
    --ink-muted: #2d3748;
    --border: #cbd5e1;
    --code-bg: #f8fafc;
    --shadow: none;
  }
  .topbar, .no-print { display: none !important; }
  .shell { max-width: none; padding: 0; }
  .card { box-shadow: none; break-inside: avoid; }
  .pkg-scroll { max-height: none; overflow: visible; }
  th { position: static; }
}
"""
