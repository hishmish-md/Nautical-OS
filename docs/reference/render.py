#!/usr/bin/env python3
"""Render Nautical's offline quick reference HTML from guide TOML files.

Reads the real guide TOML catalog (Python >=3.11 stdlib only) and embeds
sibling reference.css and reference.js into one self-contained static HTML
document with a restrictive Content Security Policy.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOPIC_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,63}$", re.ASCII)
ALNUM_RE = re.compile(r"[A-Za-z0-9]+", re.ASCII)
TOPIC_KEYS = frozenset({"id", "title", "source", "groups", "avoid", "example", "body"})
MAX_TOPICS = 120
MAX_TOML_BYTES = 512 * 1024

CATEGORY_ORDER = (
    "nautical",
    "workstation",
    "system",
    "shell",
    "development",
    "foundations",
)

CATEGORY_LABELS = {
    "nautical": "Nautical",
    "workstation": "Workstation",
    "system": "System",
    "shell": "Shell",
    "development": "Development",
    "foundations": "Foundations",
}

CSP = (
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "base-uri 'none'; "
    "form-action 'none'"
)


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    source: str
    example: str
    body: str
    keywords: tuple[str, ...]
    category: str
    category_label: str
    source_file: str


@dataclass(frozen=True)
class CategoryGroup:
    key: str
    label: str
    source_file: str
    topics: tuple[Topic, ...]


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _has_control(text: str, *, allow_newline: bool = False) -> bool:
    for ch in text:
        if ord(ch) < 32 or ord(ch) == 127:
            if allow_newline and ch == "\n":
                continue
            return True
    return False


def _has_alnum_word(term: str) -> bool:
    return bool(ALNUM_RE.search(term))


def _category_label(stem: str) -> str:
    if stem in CATEGORY_LABELS:
        return CATEGORY_LABELS[stem]
    return stem.replace("-", " ").replace("_", " ").title()


def _ordered_toml_paths(guides_dir: Path) -> list[Path]:
    if not guides_dir.is_dir():
        raise ValueError(f"Guides directory not found: {guides_dir}")
    paths = [
        p
        for p in guides_dir.iterdir()
        if p.suffix == ".toml" and p.is_file() and not p.is_symlink()
    ]
    if not paths:
        raise ValueError(f"No TOML guide files found in {guides_dir}")

    rank = {name: i for i, name in enumerate(CATEGORY_ORDER)}
    return sorted(paths, key=lambda p: (rank.get(p.stem, len(rank)), p.name))


def _validate_topic(
    raw: Any,
    *,
    category: str,
    category_label: str,
    source_file: str,
    seen_ids: set[str],
) -> Topic:
    if not isinstance(raw, dict):
        raise ValueError(f"{source_file}: topic entry must be a table")

    keys = set(raw.keys())
    if keys != TOPIC_KEYS:
        missing = sorted(TOPIC_KEYS - keys)
        extra = sorted(keys - TOPIC_KEYS)
        parts = []
        if missing:
            parts.append(f"missing: {', '.join(missing)}")
        if extra:
            parts.append(f"unexpected: {', '.join(extra)}")
        raise ValueError(f"{source_file}: invalid topic fields ({', '.join(parts)})")

    topic_id = raw["id"]
    if not isinstance(topic_id, str) or not TOPIC_ID_RE.fullmatch(topic_id):
        raise ValueError(f"{source_file}: invalid topic id {topic_id!r}")
    if topic_id in seen_ids:
        raise ValueError(f"{source_file}: duplicate topic id {topic_id!r}")
    seen_ids.add(topic_id)

    title = raw["title"]
    if not isinstance(title, str) or not (1 <= len(title) <= 200) or _has_control(title):
        raise ValueError(f"{source_file} ({topic_id}): invalid title")

    source = raw["source"]
    if not isinstance(source, str) or not (1 <= len(source) <= 200) or _has_control(source):
        raise ValueError(f"{source_file} ({topic_id}): invalid source")

    example = raw["example"]
    if not isinstance(example, str) or not example or _has_control(example):
        raise ValueError(f"{source_file} ({topic_id}): invalid example")

    body = raw["body"]
    if (
        not isinstance(body, str)
        or not (1 <= len(body) <= 1500)
        or _has_control(body, allow_newline=True)
    ):
        raise ValueError(f"{source_file} ({topic_id}): invalid body")

    groups = raw["groups"]
    if not isinstance(groups, list) or not (2 <= len(groups) <= 5):
        raise ValueError(f"{source_file} ({topic_id}): groups must have 2 to 5 lists")
    flat_terms: list[str] = []
    for group in groups:
        if not isinstance(group, list) or not group:
            raise ValueError(f"{source_file} ({topic_id}): each group must be a non-empty list")
        for term in group:
            if not isinstance(term, str) or len(term) > 200 or not _has_alnum_word(term):
                raise ValueError(f"{source_file} ({topic_id}): invalid group term {term!r}")
            flat_terms.append(term)
    if len(flat_terms) > 128:
        raise ValueError(f"{source_file} ({topic_id}): too many group terms")

    avoid = raw["avoid"]
    if not isinstance(avoid, list):
        raise ValueError(f"{source_file} ({topic_id}): avoid must be a list")
    for term in avoid:
        if not isinstance(term, str) or len(term) > 200 or not _has_alnum_word(term):
            raise ValueError(f"{source_file} ({topic_id}): invalid avoid term {term!r}")

    keywords = tuple(sorted(set(flat_terms)))
    return Topic(
        id=topic_id,
        title=title,
        source=source,
        example=example,
        body=body.rstrip("\n"),
        keywords=keywords,
        category=category,
        category_label=category_label,
        source_file=source_file,
    )


def load_catalog(guides_dir: Path) -> list[CategoryGroup]:
    """Load and validate all TOML guide files from guides_dir."""
    paths = _ordered_toml_paths(guides_dir)
    seen_ids: set[str] = set()
    categories: list[CategoryGroup] = []
    total = 0

    for path in paths:
        size = path.stat().st_size
        if size <= 0 or size > MAX_TOML_BYTES:
            raise ValueError(f"{path.name}: file size out of range ({size} bytes)")
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        if set(data.keys()) != {"topic"} or not isinstance(data["topic"], list):
            raise ValueError(f"{path.name}: expected only a [[topic]] array")

        cat_key = path.stem
        cat_label = _category_label(cat_key)
        topics = [
            _validate_topic(
                entry,
                category=cat_key,
                category_label=cat_label,
                source_file=path.name,
                seen_ids=seen_ids,
            )
            for entry in data["topic"]
        ]
        topics.sort(key=lambda t: t.title.lower())
        total += len(topics)
        categories.append(
            CategoryGroup(
                key=cat_key,
                label=cat_label,
                source_file=path.name,
                topics=tuple(topics),
            )
        )

    if not (1 <= total <= MAX_TOPICS):
        raise ValueError(f"Invalid catalog length: {total}")

    return categories


def _read_asset(path: Path, forbidden_tag: str) -> str:
    text = path.read_text(encoding="utf-8")
    if forbidden_tag in text.lower():
        raise ValueError(f"Asset {path.name} contains forbidden closing tag {forbidden_tag}")
    return text


def _icon(name: str) -> str:
    paths = {
        "compass": (
            '<path transform="scale(.09375)" fill="currentColor" stroke="none" fill-rule="evenodd" d="M128 14L155 101L242 128L155 155L128 242L101 155L14 128L101 101ZM128 58L143 113L198 128L143 143L128 198L113 143L58 128L113 113ZM128 90L137 119L166 128L137 137L128 166L119 137L90 128L119 119Z"/>'
        ),
        "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.8-3.8"/>',
        "arrow-left": '<path d="M19 12H5M11 6l-6 6 6 6"/>',
        "arrow-right": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    }
    return (
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">'
        f"{paths[name]}"
        "</svg>"
    )


def answer_html(body: str) -> str:
    """Render just the catalog's two code conventions after escaping all input."""
    pattern = r"```sh\n([\s\S]+?)\n```|`([^`\n]+)`"

    def code(match: re.Match[str]) -> str:
        if match[1] is not None:
            return f'<code class="example-code">{match[1]}</code>'
        return f"<code>{match[2]}</code>"

    return re.sub(pattern, code, esc(body))


def render_html(categories: list[CategoryGroup], assets_dir: Path | None = None) -> str:
    """Render the complete standalone offline HTML quick reference."""
    base_dir = assets_dir if assets_dir is not None else Path(__file__).resolve().parent
    css = _read_asset(base_dir / "reference.css", "</style")
    js = _read_asset(base_dir / "reference.js", "</script")

    total_topics = sum(len(cat.topics) for cat in categories)
    total_categories = len(categories)

    cat_nav_parts = [
        f'<a class="cat-link" href="#all-topics" data-category="all" aria-current="true">'
        f'<span>All</span><span class="cat-count">{total_topics}</span></a>'
    ]
    for cat in categories:
        cat_nav_parts.append(
            f'<a class="cat-link" href="#cat-{esc(cat.key)}" data-category="{esc(cat.key)}">'
            f'<span>{esc(cat.label)}</span>'
            f'<span class="cat-count">{len(cat.topics)}</span></a>'
        )

    jump_items: list[str] = []
    section_parts: list[str] = []

    for cat in categories:
        card_parts: list[str] = []
        for topic in cat.topics:
            tid = esc(topic.id)
            title = esc(topic.title)
            source = esc(topic.source)
            example = esc(topic.example)
            body = answer_html(topic.body)
            keywords = esc(" ".join(topic.keywords))
            cat_key = esc(topic.category)
            cat_label = esc(topic.category_label)

            jump_items.append(
                f'<li class="jump-item" data-topic-id="{tid}">'
                f'<a class="jump-link" href="#{tid}">'
                f'<span class="jump-title">{title}</span>'
                f'<span class="jump-id">{tid}</span>'
                f"</a></li>"
            )

            card_parts.append(
                f'<article class="topic-card" id="{tid}" tabindex="-1" '
                f'data-category="{cat_key}" data-category-label="{cat_label}" '
                f'data-keywords="{keywords}">'
                '<header class="topic-head">'
                f'<h3 class="topic-title"><a href="#{tid}">{title}</a></h3>'
                '<div class="topic-badges">'
                f'<a class="id-link" href="#{tid}" aria-label="Link to topic {tid}">{tid}</a>'
                "</div>"
                "</header>"
                '<dl class="topic-meta">'
                '<div class="meta-row">'
                "<dt>Question</dt>"
                f'<dd class="meta-example">{example}</dd>'
                "</div>"
                '<div class="meta-row">'
                "<dt>Source</dt>"
                f'<dd class="meta-source">{source}</dd>'
                "</div>"
                "</dl>"
                f'<div class="topic-answer">{body}</div>'
                "</article>"
            )

        section_parts.append(
            f'<section class="category-section" id="cat-{esc(cat.key)}" '
            f'data-category="{esc(cat.key)}" aria-labelledby="heading-{esc(cat.key)}">'
            '<div class="category-head">'
            f'<h2 id="heading-{esc(cat.key)}">{esc(cat.label)}</h2>'
            f'<span class="category-file">{len(cat.topics)} topics</span>'
            "</div>"
            f'<div class="topic-grid">{"".join(card_parts)}</div>'
            "</section>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="color-scheme" content="light dark">
<title>Nautical Quick Reference</title>
<style>
{css}
</style>
</head>
<body>
<a class="skip-link" href="#all-topics">Skip to topics</a>
<div class="horizon-rule" aria-hidden="true"></div>

<header class="masthead">
  <div class="shell masthead-inner">
    <div class="brand-row">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">{_icon("compass")}</span>
        <div class="brand-text">
          <h1>Nautical Quick Reference</h1>
          <p class="brand-sub">Offline notes for daily work, system administration and local tools.</p>
        </div>
      </div>
      <span class="meta-pill">{total_topics} topics · {total_categories} guides</span>
    </div>

    <div class="toolbar">
      <div class="search-row interactive">
        <div class="search-box">
          <label class="sr-only" for="search-input">Search quick reference</label>
          <span class="search-icon" aria-hidden="true">{_icon("search")}</span>
          <input id="search-input" class="search-input" type="search" autocomplete="off" spellcheck="false" placeholder="Search title, ID, question, source or answer">
          <span class="search-kbd" aria-hidden="true">/</span>
        </div>
        <button id="reset-btn" class="btn" type="button" hidden>Reset</button>
        <p id="result-status" class="result-status" role="status" aria-live="polite">{total_topics} topics</p>
      </div>

      <nav class="category-nav" aria-label="Guide categories">
        {"".join(cat_nav_parts)}
      </nav>
    </div>
  </div>
</header>

<div class="shell workspace">
  <aside class="jump-rail" aria-label="Topic index">
    <details id="jump-details" class="jump-details" open>
      <summary>
        <span>Jump to topic</span>
        <span id="jump-count" class="jump-summary-count">{total_topics}</span>
      </summary>
      <ol class="jump-list">
        {"".join(jump_items)}
      </ol>
    </details>
  </aside>

  <main id="all-topics" class="catalog">
    <div id="empty-state" class="empty-state" hidden>
      <h2 id="empty-query">No topics match this filter.</h2>
      <p>Try shorter words or clear the active filter.</p>
      <button id="empty-reset-btn" class="btn" type="button">Show all topics</button>
    </div>
    {"".join(section_parts)}
  </main>
</div>

<nav class="reading-bar interactive" aria-label="Topic reading order">
  <button id="prev-btn" class="btn" type="button" disabled>{_icon("arrow-left")}<span>Previous</span></button>
  <span id="reading-position" class="reading-position">{total_topics} topics in view</span>
  <button id="next-btn" class="btn" type="button"><span>Next</span>{_icon("arrow-right")}</button>
</nav>

<footer class="site-footer">
  <div class="shell footer-inner">
    <span>Nautical Quick Reference · Offline single-file guide</span>
    <span class="interactive">Shortcuts: / search · [ previous · ] next</span>
  </div>
</footer>

<script>
{js}
</script>
</body>
</html>
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render Nautical's offline quick reference HTML from guide TOML files."
    )
    parser.add_argument(
        "--guides",
        type=Path,
        required=True,
        help="Directory containing guide *.toml files.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Destination path for the standalone HTML file.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    categories = load_catalog(args.guides)
    document = render_html(categories)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(document, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
