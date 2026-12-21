#!/usr/bin/env python3
"""Render Nautical's offline single-file HTML owner manual from exported Markdown.

Reads the explicit set of exported Markdown files in Details/Guides and
Details/Workspace using markdown-it-py (build time only) and the Python
standard library, then embeds sibling manual.css and manual.js into one
standalone HTML document with a strict Content Security Policy.
"""

from __future__ import annotations

import argparse
import html
import posixpath
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token

MAX_DOC_BYTES = 2 * 1024 * 1024
SAFE_PNG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.png$", re.ASCII)
SLUG_STRIP_RE = re.compile(r"[^\w\s-]", re.UNICODE)
WHITESPACE_RE = re.compile(r"\s+")
MULTI_HYPHEN_RE = re.compile(r"-{2,}")

CSP = (
    "default-src 'none'; "
    "img-src 'self'; "
    "style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; "
    "base-uri 'none'; "
    "form-action 'none'"
)


@dataclass(frozen=True)
class ChapterSpec:
    rel_path: str
    chapter_id: str
    label: str
    section_key: str
    section_label: str


@dataclass(frozen=True)
class HeadingEntry:
    dom_id: str
    level: int
    text: str


@dataclass(frozen=True)
class ParsedChapter:
    spec: ChapterSpec
    title: str
    has_h1: bool
    tokens: list[Token]
    headings: tuple[HeadingEntry, ...]
    anchor_map: dict[str, str]


@dataclass(frozen=True)
class RenderedChapter:
    spec: ChapterSpec
    title: str
    has_h1: bool
    body_html: str
    headings: tuple[HeadingEntry, ...]


# Explicit ordered manifest. Directory walking is never used.
CHAPTER_MANIFEST: tuple[ChapterSpec, ...] = (
    ChapterSpec("Guides/Release notes.md", "release-notes", "Release notes", "start", "Start here"),
    ChapterSpec("Guides/First steps.md", "first-steps", "First steps", "start", "Start here"),
    ChapterSpec("Guides/Hardware.md", "hardware", "Hardware", "start", "Start here"),
    ChapterSpec("Guides/Installer.md", "installer", "Installer", "start", "Start here"),
    ChapterSpec("Workspace/Launch Guide.md", "launch-guide", "Launch menu", "workspace", "Windows workspace"),
    ChapterSpec("Workspace/Practice Guide.md", "practice-guide", "Practice guide", "workspace", "Windows workspace"),
    ChapterSpec("Workspace/GPU Guide.md", "gpu-guide", "GPU guide", "workspace", "Windows workspace"),
    ChapterSpec("Guides/Assistant owner guide.md", "assistant-owner-guide", "Assistant guide", "assistant", "Assistant and models"),
    ChapterSpec("Guides/Assistant exercises.md", "assistant-exercises", "Five exercises", "assistant", "Assistant and models"),
    ChapterSpec("Guides/Local models.md", "local-models", "Local models", "assistant", "Assistant and models"),
    ChapterSpec("Guides/Optional models.md", "optional-models", "Optional models", "assistant", "Assistant and models"),
    ChapterSpec("Guides/Development.md", "development", "Development", "workstation", "Workstation"),
    ChapterSpec("Guides/Hosting.md", "hosting", "Hosting", "workstation", "Workstation"),
    ChapterSpec("Guides/AUR review.md", "aur-review", "AUR review", "workstation", "Workstation"),
    ChapterSpec("Guides/Updating.md", "updating", "Updating", "care", "Care and recovery"),
    ChapterSpec("Guides/Update image.md", "update-image", "Update image", "care", "Care and recovery"),
    ChapterSpec("Guides/Recovery.md", "recovery", "Recovery", "care", "Care and recovery"),
    ChapterSpec("Guides/Rescue.md", "rescue", "Rescue", "care", "Care and recovery"),
    ChapterSpec("Guides/Build.md", "build", "Build", "build", "Build and training"),
    ChapterSpec("Guides/Training workflow.md", "training-workflow", "Training workflow", "build", "Build and training"),
    ChapterSpec("Guides/Colab.md", "colab", "Colab", "build", "Build and training"),
    ChapterSpec("Guides/Export a model.md", "export-a-model", "Export a model", "build", "Build and training"),
    ChapterSpec("Guides/Evaluation.md", "evaluation", "Evaluation", "build", "Build and training"),
)


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def create_markdown() -> MarkdownIt:
    """Create the configured CommonMark + table parser with raw HTML disabled."""
    md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")

    def _table_open(tokens: list[Token], idx: int, options: Any, env: Any) -> str:
        return '<div class="table-wrap"><table>\n'

    def _table_close(tokens: list[Token], idx: int, options: Any, env: Any) -> str:
        return "</table></div>\n"

    md.renderer.rules["table_open"] = _table_open
    md.renderer.rules["table_close"] = _table_close
    return md


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _inline_plain_text(token: Token) -> str:
    """Extract plain text from an inline or image token's children."""
    if not token.children:
        return token.content
    parts: list[str] = []
    for child in token.children:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif child.type == "image":
            parts.append(_inline_plain_text(child))
    return "".join(parts)


def slugify_heading(text: str) -> tuple[str, str]:
    """Return (canonical_slug, github_slug) for a heading string."""
    cleaned = SLUG_STRIP_RE.sub("", text.strip().lower())
    github_slug = cleaned.replace(" ", "-")
    canonical = MULTI_HYPHEN_RE.sub("-", WHITESPACE_RE.sub("-", cleaned)).strip("-")
    if not canonical:
        canonical = "section"
    if not github_slug:
        github_slug = canonical
    return canonical, github_slug


def _safe_child_path(base_dir: Path, rel_posix: str) -> Path:
    """Resolve a known relative path under base_dir, rejecting symlinks and escapes."""
    current = base_dir
    for part in rel_posix.split("/"):
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Symlink not permitted: {rel_posix}")
    resolved = current.resolve()
    if not resolved.is_relative_to(base_dir.resolve()):
        raise ValueError(f"Path escapes details directory: {rel_posix}")
    return current


def _read_markdown_file(details_dir: Path, spec: ChapterSpec) -> str:
    path = _safe_child_path(details_dir, spec.rel_path)
    if not path.is_file():
        raise ValueError(f"Required manual file not found: {spec.rel_path}")
    size = path.stat().st_size
    if size <= 0 or size > MAX_DOC_BYTES:
        raise ValueError(f"{spec.rel_path}: file size out of range ({size} bytes)")
    text = path.read_text(encoding="utf-8")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parse_chapter(md: MarkdownIt, spec: ChapterSpec, source_text: str) -> ParsedChapter:
    tokens = md.parse(source_text)
    seen_slugs: dict[str, int] = {}
    anchor_map: dict[str, str] = {}
    headings: list[HeadingEntry] = []
    title = spec.label
    has_h1 = False

    for idx, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        level = int(token.tag[1]) if len(token.tag) == 2 and token.tag[1].isdigit() else 2
        inline_token = tokens[idx + 1] if idx + 1 < len(tokens) else None
        heading_text = (
            _inline_plain_text(inline_token).strip()
            if inline_token is not None and inline_token.type == "inline"
            else ""
        )
        if not heading_text:
            heading_text = spec.label

        canonical, github_slug = slugify_heading(heading_text)
        count = seen_slugs.get(canonical, 0)
        seen_slugs[canonical] = count + 1
        suffix = f"-{count}" if count > 0 else ""
        unique_slug = f"{canonical}{suffix}"
        dom_id = f"{spec.chapter_id}--{unique_slug}"

        token.attrSet("id", dom_id)
        token.attrSet("tabindex", "-1")

        if level == 1 and not has_h1:
            has_h1 = True
            title = heading_text
            token.attrSet("class", "chapter-title")

        anchor_map.setdefault(unique_slug, dom_id)
        gh_key = f"{github_slug}{suffix}"
        anchor_map.setdefault(gh_key, dom_id)

        if level in (2, 3):
            headings.append(HeadingEntry(dom_id=dom_id, level=level, text=heading_text))

    return ParsedChapter(
        spec=spec,
        title=title,
        has_h1=has_h1,
        tokens=tokens,
        headings=tuple(headings),
        anchor_map=anchor_map,
    )


def _lookup_anchor(anchor_map: dict[str, str], raw_fragment: str) -> str | None:
    fragment = unquote(raw_fragment).strip().lower()
    if not fragment or _has_control_chars(fragment):
        return None
    if fragment in anchor_map:
        return anchor_map[fragment]
    canonical, github_slug = slugify_heading(fragment)
    if github_slug in anchor_map:
        return anchor_map[github_slug]
    if canonical in anchor_map:
        return anchor_map[canonical]
    return None


def resolve_internal_link(
    raw_href: str,
    current_spec: ChapterSpec,
    spec_by_lower_path: dict[str, ChapterSpec],
    anchors_by_chapter: dict[str, dict[str, str]],
) -> tuple[str, str] | None:
    """Resolve an allowed internal link to (target_chapter_id, target_dom_id).

    Returns None for external URLs, unsafe schemes, folders, traversals,
    files outside the explicit manifest, empty links, or missing anchors.
    """
    href = raw_href.strip()
    if not href or _has_control_chars(href) or "\\" in href:
        return None

    parsed = urlsplit(href)
    if parsed.scheme or parsed.netloc or parsed.query:
        return None

    path_part = unquote(parsed.path)
    fragment_part = parsed.fragment

    if not path_part:
        if not fragment_part:
            return None
        dom_id = _lookup_anchor(anchors_by_chapter[current_spec.chapter_id], fragment_part)
        if dom_id is None:
            return None
        return current_spec.chapter_id, dom_id

    if path_part.startswith("/") or path_part.endswith("/"):
        return None

    current_dir = posixpath.dirname(current_spec.rel_path)
    joined = posixpath.join(current_dir, path_part) if current_dir else path_part
    normalized = posixpath.normpath(joined)

    if normalized in (".", "..") or normalized.startswith("../") or normalized.startswith("/"):
        return None

    target_spec = spec_by_lower_path.get(normalized.lower())
    if target_spec is None:
        return None

    if not fragment_part:
        return target_spec.chapter_id, target_spec.chapter_id

    dom_id = _lookup_anchor(anchors_by_chapter[target_spec.chapter_id], fragment_part)
    if dom_id is None:
        return None
    return target_spec.chapter_id, dom_id


def resolve_local_image(
    raw_src: str,
    current_spec: ChapterSpec,
    details_dir: Path,
    image_case_map: dict[str, str],
) -> str | None:
    """Resolve an allowed local PNG image under Guides/Images/ to a relative path."""
    src = raw_src.strip()
    if not src or _has_control_chars(src) or "\\" in src:
        return None

    parsed = urlsplit(src)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        return None

    path_part = unquote(parsed.path)
    if not path_part or path_part.startswith("/") or path_part.endswith("/"):
        return None

    current_dir = posixpath.dirname(current_spec.rel_path)
    joined = posixpath.join(current_dir, path_part) if current_dir else path_part
    normalized = posixpath.normpath(joined)

    if normalized in (".", "..") or normalized.startswith("../") or normalized.startswith("/"):
        return None

    parts = normalized.split("/")
    if len(parts) != 3:
        return None
    if parts[0].lower() != "guides" or parts[1].lower() != "images":
        return None

    filename = parts[2]
    if not SAFE_PNG_RE.fullmatch(filename):
        return None

    exact_name = image_case_map.get(filename.lower())
    if exact_name is None:
        return None

    # Verify the resolved file is a non-symlink file inside Details/Guides/Images.
    candidate = _safe_child_path(details_dir, f"Guides/Images/{exact_name}")
    if not candidate.is_file():
        return None

    return f"Guides/Images/{exact_name}"


def _build_image_case_map(details_dir: Path) -> dict[str, str]:
    """Index existing regular PNG files inside Guides/Images without walking."""
    guides_dir = details_dir / "Guides"
    images_dir = guides_dir / "Images"
    if (
        not guides_dir.is_dir()
        or guides_dir.is_symlink()
        or not images_dir.is_dir()
        or images_dir.is_symlink()
    ):
        return {}

    result: dict[str, str] = {}
    for entry in images_dir.iterdir():
        if entry.is_symlink() or not entry.is_file():
            continue
        if SAFE_PNG_RE.fullmatch(entry.name):
            result[entry.name.lower()] = entry.name
    return result


def _rewrite_inline_children(
    children: list[Token],
    current_spec: ChapterSpec,
    spec_by_lower_path: dict[str, ChapterSpec],
    anchors_by_chapter: dict[str, dict[str, str]],
    details_dir: Path,
    image_case_map: dict[str, str],
) -> list[Token]:
    rewritten: list[Token] = []
    link_stack: list[bool] = []

    for child in children:
        if child.type == "link_open":
            raw_href = child.attrGet("href") or ""
            resolved = resolve_internal_link(
                raw_href,
                current_spec,
                spec_by_lower_path,
                anchors_by_chapter,
            )
            if resolved is not None:
                target_chapter, target_dom_id = resolved
                child.attrSet("href", f"#{target_dom_id}")
                child.attrSet("class", "internal-link")
                child.attrSet("data-chapter", target_chapter)
                link_stack.append(True)
                rewritten.append(child)
            else:
                link_stack.append(False)
            continue

        if child.type == "link_close":
            keep = link_stack.pop() if link_stack else False
            if keep:
                rewritten.append(child)
            continue

        if child.type == "image":
            raw_src = child.attrGet("src") or ""
            safe_src = resolve_local_image(raw_src, current_spec, details_dir, image_case_map)
            if safe_src is not None:
                child.attrSet("src", safe_src)
                child.attrSet("loading", "lazy")
                child.attrSet("decoding", "async")
                rewritten.append(child)
            else:
                alt_text = _inline_plain_text(child).strip()
                if alt_text:
                    fallback = Token("text", "", 0)
                    fallback.content = alt_text
                    rewritten.append(fallback)
            continue

        rewritten.append(child)

    return rewritten


def load_and_render_chapters(details_dir: Path) -> list[RenderedChapter]:
    """Load the explicit 20 manual files from details_dir and render them to HTML."""
    if not details_dir.is_dir():
        raise ValueError(f"Details directory not found: {details_dir}")

    md = create_markdown()
    parsed_chapters: list[ParsedChapter] = []

    for spec in CHAPTER_MANIFEST:
        source_text = _read_markdown_file(details_dir, spec)
        parsed_chapters.append(_parse_chapter(md, spec, source_text))

    spec_by_lower_path = {spec.rel_path.lower(): spec for spec in CHAPTER_MANIFEST}
    anchors_by_chapter = {ch.spec.chapter_id: ch.anchor_map for ch in parsed_chapters}
    image_case_map = _build_image_case_map(details_dir)

    rendered: list[RenderedChapter] = []
    for ch in parsed_chapters:
        for token in ch.tokens:
            if token.type == "inline" and token.children:
                token.children = _rewrite_inline_children(
                    token.children,
                    ch.spec,
                    spec_by_lower_path,
                    anchors_by_chapter,
                    details_dir,
                    image_case_map,
                )

        body_html = md.renderer.render(ch.tokens, md.options, {})
        if "<script" in body_html.lower():
            raise ValueError(f"{ch.spec.rel_path}: unexpected script tag in rendered HTML")

        rendered.append(
            RenderedChapter(
                spec=ch.spec,
                title=ch.title,
                has_h1=ch.has_h1,
                body_html=body_html,
                headings=ch.headings,
            )
        )

    return rendered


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
        "menu": '<path d="M4 7h16M4 12h16M4 17h16"/>',
        "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M19.5 19.5l-4.2-4.2"/>',
        "close": '<path d="M6 6l12 12M18 6l-12 12"/>',
        "back": '<path d="M19 12H5M11 6l-6 6 6 6"/>',
        "forward": '<path d="M5 12h14M13 6l6 6-6 6"/>',
        "theme": '<path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5Z"/>',
        "print": (
            '<path d="M7 8V4h10v4"/>'
            '<rect x="4" y="8" width="16" height="8" rx="2"/>'
            '<path d="M7 13h10v7H7Z"/>'
        ),
    }
    return (
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
        f"{paths[name]}"
        "</svg>"
    )


def render_html(chapters: list[RenderedChapter], assets_dir: Path | None = None) -> str:
    """Assemble the complete standalone offline HTML owner manual."""
    base_dir = assets_dir if assets_dir is not None else Path(__file__).resolve().parent
    css = _read_asset(base_dir / "manual.css", "</style")
    js = _read_asset(base_dir / "manual.js", "</script")

    # Group sidebar links by section while preserving exact manifest order.
    sections: list[tuple[str, str, list[RenderedChapter]]] = []
    for ch in chapters:
        if not sections or sections[-1][0] != ch.spec.section_key:
            sections.append((ch.spec.section_key, ch.spec.section_label, [ch]))
        else:
            sections[-1][2].append(ch)

    nav_parts: list[str] = []
    for idx, (sec_key, sec_label, sec_chapters) in enumerate(sections):
        items: list[str] = []
        for ch in sec_chapters:
            current_attr = ' aria-current="page"' if idx == 0 and ch is sec_chapters[0] else ""
            items.append(
                f'<li><a class="nav-link" href="#{esc(ch.spec.chapter_id)}" '
                f'data-chapter-link="{esc(ch.spec.chapter_id)}"{current_attr}>'
                f"{esc(ch.spec.label)}</a></li>"
            )
        nav_parts.append(
            f'<section class="nav-group" aria-labelledby="nav-sec-{esc(sec_key)}">'
            f'<h2 class="nav-group-title" id="nav-sec-{esc(sec_key)}">{esc(sec_label)}</h2>'
            f'<ul class="nav-list">{"".join(items)}</ul>'
            "</section>"
        )

    article_parts: list[str] = []
    total = len(chapters)
    for idx, ch in enumerate(chapters):
        prev_ch = chapters[idx - 1] if idx > 0 else None
        next_ch = chapters[idx + 1] if idx + 1 < total else None

        pager_links: list[str] = []
        if prev_ch is not None:
            pager_links.append(
                f'<a class="pager-link pager-prev" href="#{esc(prev_ch.spec.chapter_id)}" '
                f'data-chapter="{esc(prev_ch.spec.chapter_id)}">'
                f'<span class="pager-dir">Previous</span>'
                f'<span class="pager-title">{esc(prev_ch.spec.label)}</span>'
                "</a>"
            )
        else:
            pager_links.append('<span class="pager-spacer" aria-hidden="true"></span>')

        if next_ch is not None:
            pager_links.append(
                f'<a class="pager-link pager-next" href="#{esc(next_ch.spec.chapter_id)}" '
                f'data-chapter="{esc(next_ch.spec.chapter_id)}">'
                f'<span class="pager-dir">Next</span>'
                f'<span class="pager-title">{esc(next_ch.spec.label)}</span>'
                "</a>"
            )

        synthetic_h1 = (
            ""
            if ch.has_h1
            else f'<h1 class="chapter-title" tabindex="-1">{esc(ch.title)}</h1>'
        )
        active_class = " is-active" if idx == 0 else ""

        article_parts.append(
            f'<article class="chapter{active_class}" id="{esc(ch.spec.chapter_id)}" '
            f'data-chapter="{esc(ch.spec.chapter_id)}" '
            f'data-section="{esc(ch.spec.section_label)}" '
            f'data-label="{esc(ch.spec.label)}">'
            f'<header class="chapter-header">'
            f'<p class="chapter-eyebrow">{esc(ch.spec.section_label)}</p>'
            f"{synthetic_h1}"
            f"</header>"
            f'<div class="chapter-body">{ch.body_html}</div>'
            f'<nav class="chapter-pager" aria-label="Chapter navigation">'
            f'{"".join(pager_links)}'
            "</nav>"
            "</article>"
        )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{CSP}">
  <title>Nautical Owner Manual</title>
  <style>
{css}
  </style>
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to chapter</a>
  <div id="live-status" class="sr-only" aria-live="polite" aria-atomic="true"></div>

  <div class="shell">
    <header class="topbar">
      <div class="topbar-left">
        <button type="button" id="menu-toggle" class="icon-btn menu-btn interactive" aria-label="Open chapters" aria-expanded="false" aria-controls="sidebar">
          {_icon("menu")}
        </button>
        <a class="brand" href="#{esc(chapters[0].spec.chapter_id)}" data-chapter="{esc(chapters[0].spec.chapter_id)}">
          <span class="brand-mark" aria-hidden="true">{_icon("compass")}</span>
          <span class="brand-text">
            <span class="brand-name">Nautical</span>
            <span class="brand-sub">Owner manual</span>
          </span>
        </a>
      </div>
      <div class="topbar-actions interactive">
        <button type="button" id="nav-back" class="tool-btn" aria-label="Go back" title="Back" disabled>
          {_icon("back")}
          <span class="tool-label">Back</span>
        </button>
        <button type="button" id="nav-forward" class="tool-btn" aria-label="Go forward" title="Forward" disabled>
          {_icon("forward")}
          <span class="tool-label">Forward</span>
        </button>
        <button type="button" id="theme-toggle" class="tool-btn" aria-label="Switch color theme" aria-pressed="false" title="Toggle Twilight">
          {_icon("theme")}
          <span class="tool-label" id="theme-label">Twilight</span>
        </button>
        <button type="button" id="print-btn" class="tool-btn" aria-label="Print current chapter" title="Print chapter">
          {_icon("print")}
          <span class="tool-label">Print</span>
        </button>
      </div>
    </header>

    <div class="drawer-backdrop interactive" id="drawer-backdrop" hidden></div>

    <div class="workspace">
      <aside class="sidebar" id="sidebar" aria-label="Manual contents">
        <div class="sidebar-top">
          <div class="search-box interactive" role="search">
            <label for="search-input" class="sr-only">Search manual</label>
            <span class="search-icon" aria-hidden="true">{_icon("search")}</span>
            <input id="search-input" type="search" placeholder="Search manual (/)" autocomplete="off" spellcheck="false" aria-controls="search-results">
            <button type="button" id="search-clear" class="icon-btn search-clear" aria-label="Clear search" hidden>
              {_icon("close")}
            </button>
          </div>
          <button type="button" id="drawer-close" class="icon-btn drawer-close interactive" aria-label="Close chapters">
            {_icon("close")}
          </button>
        </div>

        <section id="search-results" class="search-results interactive" aria-label="Search results" hidden></section>

        <nav class="chapter-nav" id="chapter-nav" aria-label="Chapters">
          {"".join(nav_parts)}
        </nav>
      </aside>

      <main id="main-content" class="reader" tabindex="-1">
        <details class="inline-outline interactive" id="inline-outline" hidden>
          <summary>On this page</summary>
          <ol class="outline-list" id="inline-outline-list"></ol>
        </details>
        {"".join(article_parts)}
      </main>

      <aside class="outline-rail interactive" id="outline-rail" aria-label="On this page" hidden>
        <div class="outline-sticky">
          <p class="outline-heading">On this page</p>
          <ol class="outline-list" id="outline-list"></ol>
        </div>
      </aside>
    </div>
  </div>

  <script>
{js}
  </script>
</body>
</html>
"""


def build_manual(details_dir: Path, output_path: Path, assets_dir: Path | None = None) -> Path:
    chapters = load_and_render_chapters(details_dir)
    document = render_html(chapters, assets_dir=assets_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(document, encoding="utf-8", newline="\n")
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the offline single-file Nautical Owner Manual HTML."
    )
    parser.add_argument(
        "--details",
        type=Path,
        required=True,
        help="Path to the Details folder containing Guides/ and Workspace/.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output HTML file path, such as Details/Owner manual.html.",
    )
    args = parser.parse_args(argv)
    try:
        out = build_manual(args.details, args.output)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
