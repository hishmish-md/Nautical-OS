#!/usr/bin/env python3
"""Portable offline HTML exporter for the Nautical OS User Handbook.

Uses Python 3.11+ standard library only. Reads the fixed bundled handbook
directory relative to this script and writes ten self-contained HTML pages
with inlined CSS, JS, search index, and base64 SVG data URIs.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import sys
import xml.etree.ElementTree as ET

DEFAULT_SOURCE_DIR = (
    Path(__file__).resolve().parent.parent
    / "overlay"
    / "usr"
    / "share"
    / "nautical"
    / "handbook"
)

EXPECTED_PAGES: tuple[str, ...] = (
    "index.html",
    "recipes.html",
    "install.html",
    "desktop.html",
    "development.html",
    "packages-containers.html",
    "recovery.html",
    "assistant.html",
    "troubleshooting.html",
    "hotkeys.html",
)
EXPECTED_PAGE_SET: frozenset[str] = frozenset(EXPECTED_PAGES)

RELEASE_HOME_HREF = "../../Start%20Here.html"
RELEASE_HOME_LINK_HTML = (
    '<a class="btn btn-quiet" href="../../Start%20Here.html" '
    'title="Return to release home">Start Here</a>'
)

PORTABLE_EXTRA_CSS = """
/* Keep the search label accessible when the top bar wraps to three rows. */
label.skip-link {
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  padding: 0;
  white-space: nowrap;
}
.topbar-actions { flex-wrap: wrap; }
@media screen and (max-width: 800px) {
  html { scroll-padding-top: 10rem; }
  .topbar-actions { row-gap: .3rem; }
  .topbar-actions .btn { padding: .32rem .5rem; }
}
@media screen and (max-width: 360px) {
  .topbar-actions { column-gap: .2rem; }
  .topbar-actions .btn { padding: .28rem .34rem; }
}
/* Portable companion quiet link */
.btn-quiet {
  background: transparent;
  color: var(--fg-muted);
  border-color: transparent;
}
.btn-quiet:hover {
  color: var(--fg);
  background: var(--surface-hover);
  border-color: var(--border-inactive);
}
"""

MAX_HTML_BYTES = 256 * 1024
MAX_CSS_BYTES = 256 * 1024
MAX_JS_BYTES = 256 * 1024
MAX_SEARCH_INDEX_BYTES = 1024 * 1024
MAX_SVG_BYTES = 256 * 1024

SVG_NS = "http://www.w3.org/2000/svg"
ALLOWED_SVG_TAGS: frozenset[str] = frozenset(
    {
        "svg",
        "defs",
        "linearGradient",
        "radialGradient",
        "stop",
        "g",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "text",
        "tspan",
        "title",
        "desc",
    }
)

FORBIDDEN_HTML_TAGS: frozenset[str] = frozenset(
    {
        "iframe",
        "frame",
        "frameset",
        "object",
        "embed",
        "applet",
        "form",
        "textarea",
        "select",
        "base",
        "audio",
        "video",
        "source",
        "track",
        "picture",
        "canvas",
        "svg",
        "math",
        "template",
        "slot",
        "portal",
        "marquee",
        "noscript",
    }
)

FORBIDDEN_HTML_ATTRS: frozenset[str] = frozenset(
    {
        "style",
        "srcdoc",
        "srcset",
        "ping",
        "formaction",
        "xlink:href",
        "xmlns",
        "target",
        "download",
    }
)

ALLOWED_META_NAMES: frozenset[str] = frozenset({"viewport", "description"})
SEARCH_INDEX_KEYS: frozenset[str] = frozenset(
    {"url", "anchor", "pageTitle", "title", "keywords", "text"}
)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_CSS_FORBIDDEN_RE = re.compile(
    r"(</style|@import\b|url\s*\(|expression\s*\(|(?<![A-Za-z0-9-])behavior\s*:|-moz-binding|"
    r"https?://|//|javascript:|<!--|<\?|<%)",
    re.IGNORECASE,
)
_JS_FORBIDDEN_RE = re.compile(
    r"(</script|<!--|<\?|<%|\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b|"
    r"\bEventSource\b|\bsendBeacon\b|\bimportScripts\b|\bimport\s*\(|"
    r"\beval\s*\(|\bnew\s+Function\b|\bdocument\.write\b|\bdocument\.cookie\b|"
    r"\bsessionStorage\b|\bindexedDB\b|\bcaches\b|\bserviceWorker\b|"
    r"https?://)",
    re.IGNORECASE,
)
_SVG_ATTR_FORBIDDEN_RE = re.compile(
    r"(https?://|//|javascript:|data:|file:|@import|expression\s*\()",
    re.IGNORECASE,
)
_SVG_URL_RE = re.compile(r"url\s*\(([^)]*)\)", re.IGNORECASE)
_SVG_LOCAL_FRAGMENT_RE = re.compile(r"^#[A-Za-z0-9][A-Za-z0-9._-]*$")
_XML_DECL_RE = re.compile(
    r'^<\?xml\s+version="1\.0"\s+encoding="UTF-8"\s*\?>\s*',
    re.IGNORECASE,
)


class ExportError(Exception):
    """Raised when input validation, asset vetting, or output safety fails."""


def _sha256_csp_hash(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def _line_offsets(text: str) -> list[int]:
    offsets = [0]
    idx = 0
    while True:
        pos = text.find("\n", idx)
        if pos == -1:
            break
        offsets.append(pos + 1)
        idx = pos + 1
    return offsets


def _pos_to_offset(offsets: list[int], line: int, col: int) -> int:
    return offsets[line - 1] + col


def _read_utf8_file(path: Path, max_bytes: int, label: str) -> str:
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise ExportError(f"Missing or unreadable {label} ({exc})") from exc
    if stat.S_ISLNK(st.st_mode):
        raise ExportError(f"Symlink rejected for {label}")
    if not stat.S_ISREG(st.st_mode):
        raise ExportError(f"Non-regular file rejected for {label}")
    if st.st_size > max_bytes:
        raise ExportError(
            f"Asset too large for {label} ({st.st_size} bytes, limit {max_bytes})"
        )
    raw = path.read_bytes()
    if len(raw) > max_bytes:
        raise ExportError(f"Asset too large for {label}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExportError(f"Invalid UTF-8 in {label} ({exc})") from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if _CONTROL_CHAR_RE.search(text):
        raise ExportError(f"Control characters rejected in {label}")
    return text


def _resolve_vetted_path(
    base_dir: Path,
    raw_rel: str,
    *,
    allowed_dirs: tuple[str, ...],
    allowed_suffixes: tuple[str, ...],
    label: str,
) -> Path:
    if not raw_rel or raw_rel != raw_rel.strip():
        raise ExportError(f"Invalid asset path in {label}")
    if _CONTROL_CHAR_RE.search(raw_rel):
        raise ExportError(f"Control characters in asset path in {label}")
    if (
        "\\" in raw_rel
        or raw_rel.startswith("/")
        or ":" in raw_rel
        or "?" in raw_rel
        or "#" in raw_rel
        or "//" in raw_rel
    ):
        raise ExportError(f"Unsafe asset path {raw_rel!r} in {label}")

    parts = raw_rel.split("/")
    for seg in parts:
        if seg in ("", ".", "..") or not _SAFE_SEGMENT_RE.match(seg):
            raise ExportError(f"Unexpected path segment {seg!r} in {raw_rel!r} ({label})")

    parent_posix = "/".join(parts[:-1])
    if parent_posix not in allowed_dirs:
        raise ExportError(f"Unexpected asset directory {raw_rel!r} in {label}")

    suffix = Path(parts[-1]).suffix.lower()
    if suffix not in allowed_suffixes:
        raise ExportError(f"Unexpected asset type {raw_rel!r} in {label}")

    if base_dir.is_symlink():
        raise ExportError("Source directory cannot be a symlink")

    cur = base_dir
    for seg in parts:
        cur = cur / seg
        if cur.is_symlink():
            raise ExportError(f"Symlink rejected in asset path {raw_rel!r}")

    resolved_base = base_dir.resolve()
    resolved_target = cur.resolve()
    if not resolved_target.is_relative_to(resolved_base):
        raise ExportError(f"Path escapes source root for {raw_rel!r}")
    return cur


def _validate_source_tree(source_dir: Path) -> None:
    if source_dir.is_symlink():
        raise ExportError("Source handbook directory cannot be a symlink")
    if not source_dir.exists() or not source_dir.is_dir():
        raise ExportError(f"Source handbook directory not found at {source_dir}")

    found_html: set[str] = set()
    for entry in sorted(source_dir.iterdir(), key=lambda p: p.name):
        if entry.is_symlink():
            raise ExportError(f"Symlink rejected in source directory ({entry.name})")
        if entry.is_file() and entry.suffix.lower() == ".html":
            found_html.add(entry.name)
        elif entry.is_dir() and entry.name == "assets":
            for asset_entry in sorted(entry.rglob("*"), key=lambda p: p.as_posix()):
                if asset_entry.is_symlink():
                    raise ExportError(
                        f"Symlink rejected in assets ({asset_entry.relative_to(source_dir).as_posix()})"
                    )
        elif entry.is_dir():
            raise ExportError(f"Unexpected directory in source root ({entry.name})")

    missing = sorted(EXPECTED_PAGE_SET - found_html)
    if missing:
        raise ExportError(f"Missing expected handbook pages ({', '.join(missing)})")
    unexpected = sorted(found_html - EXPECTED_PAGE_SET)
    if unexpected:
        raise ExportError(f"Unexpected HTML pages in source ({', '.join(unexpected)})")

    assets_dir = source_dir / "assets"
    if not assets_dir.exists() or not assets_dir.is_dir() or assets_dir.is_symlink():
        raise ExportError("Source assets directory is missing or invalid")


def _validate_out_dir(out_dir: Path, source_dir: Path) -> None:
    raw = str(out_dir)
    if not raw or not raw.strip() or "\x00" in raw:
        raise ExportError("Output directory path is invalid")
    if out_dir.is_symlink() or out_dir.exists():
        raise ExportError(f"Output path already exists, refusing to overwrite ({out_dir})")

    for parent in out_dir.parents:
        if parent.is_symlink():
            raise ExportError(f"Symlink rejected in output ancestor path ({parent})")

    resolved_source = source_dir.resolve()
    resolved_out = out_dir.resolve()
    if (
        resolved_out == resolved_source
        or resolved_out.is_relative_to(resolved_source)
        or resolved_source.is_relative_to(resolved_out)
    ):
        raise ExportError("Output directory cannot overlap with source handbook directory")


def _vet_css(css_text: str, label: str) -> str:
    match = _CSS_FORBIDDEN_RE.search(css_text)
    if match:
        raise ExportError(f"Forbidden CSS construct {match.group(0)!r} in {label}")
    return css_text


def _vet_and_strip_handbook_js(js_text: str) -> str:
    match = _JS_FORBIDDEN_RE.search(js_text)
    if match:
        raise ExportError(f"Forbidden JS construct {match.group(0)!r} in assets/handbook.js")

    updated = js_text

    # Remove theme storage key declaration if present.
    updated = re.sub(
        r'^[ \t]*var THEME_KEY = "nautical-handbook-theme";\n+',
        "",
        updated,
        count=1,
        flags=re.MULTILINE,
    )

    # Remove localStorage.setItem block inside applyTheme.
    set_pat = re.compile(
        r"\n[ \t]*try \{\n"
        r"[ \t]*window\.localStorage\.setItem\(THEME_KEY, resolved\);\n"
        r"[ \t]*\} catch \([^)]*\) \{\n"
        r"(?:[ \t]*/\*[^\n]*\*/\n)?"
        r"[ \t]*\}",
    )
    updated, set_count = set_pat.subn("", updated, count=1)
    if set_count != 1:
        raise ExportError("Unable to strip localStorage.setItem from assets/handbook.js")

    # Remove localStorage.getItem block inside initTheme and keep matchMedia default.
    get_pat = re.compile(
        r"[ \t]*var saved = null;\n"
        r"[ \t]*try \{\n"
        r"[ \t]*saved = window\.localStorage\.getItem\(THEME_KEY\);\n"
        r"[ \t]*\} catch \([^)]*\) \{\n"
        r"[ \t]*saved = null;\n"
        r"[ \t]*\}\n"
        r'[ \t]*if \(saved === "light" \|\| saved === "twilight"\) \{\n'
        r"[ \t]*applyTheme\(saved\);\n"
        r"[ \t]*\} else if \(",
    )
    updated, get_count = get_pat.subn("    if (", updated, count=1)
    if get_count != 1:
        raise ExportError("Unable to strip localStorage.getItem from assets/handbook.js")

    if re.search(
        r"\b(localStorage|sessionStorage|document\.cookie|indexedDB|THEME_KEY)\b",
        updated,
    ):
        raise ExportError("Persistence API still present after stripping assets/handbook.js")

    for required_fn in (
        "function applyTheme",
        "function initTheme",
        "function initSearch",
        "function initPrintButton",
        "function initMobileMenu",
        "function buildPageToc",
    ):
        if required_fn not in updated:
            raise ExportError(f"Expected function {required_fn!r} missing from assets/handbook.js")

    return updated


def _vet_search_index_js(js_text: str, ids_by_page: dict[str, set[str]]) -> str:
    if re.search(r"(</script|<!--|<\?|<%)", js_text, re.IGNORECASE):
        raise ExportError("Forbidden markup sequence in assets/search-index.js")

    stripped = js_text.strip()
    if stripped.startswith("/*"):
        end_comment = stripped.find("*/")
        if end_comment == -1:
            raise ExportError("Unterminated comment in assets/search-index.js")
        stripped = stripped[end_comment + 2 :].strip()

    prefix = "window.NAUTICAL_SEARCH_INDEX = "
    if not stripped.startswith(prefix) or not stripped.endswith(";"):
        raise ExportError("Unexpected structure in assets/search-index.js")

    raw_json = stripped[len(prefix) : -1].strip()
    try:
        entries = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ExportError(f"Invalid JSON in assets/search-index.js ({exc})") from exc

    if not isinstance(entries, list) or not entries:
        raise ExportError("Search index must be a non-empty JSON array")

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry.keys()) != SEARCH_INDEX_KEYS:
            raise ExportError(f"Unexpected keys in search index entry {idx}")
        for key in SEARCH_INDEX_KEYS:
            if not isinstance(entry[key], str):
                raise ExportError(f"Non-string value for {key!r} in search index entry {idx}")
        url = entry["url"]
        anchor = entry["anchor"]
        if url not in EXPECTED_PAGE_SET:
            raise ExportError(f"Search index entry {idx} targets unexpected page {url!r}")
        if anchor and anchor not in ids_by_page.get(url, set()):
            raise ExportError(
                f"Search index entry {idx} targets missing anchor #{anchor} on {url}"
            )

    serialized = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
    serialized = (
        serialized.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return f"window.NAUTICAL_SEARCH_INDEX = {serialized};"


def _vet_svg_to_data_uri(svg_path: Path, rel_label: str) -> str:
    raw = _read_utf8_file(svg_path, MAX_SVG_BYTES, rel_label)
    body_for_pi = _XML_DECL_RE.sub("", raw, count=1)
    if re.search(r"(<\?|<!DOCTYPE|<!ENTITY|<!\[CDATA\[|<!--#|<%)", body_for_pi, re.IGNORECASE):
        raise ExportError(f"Unsafe XML directive or include rejected in {rel_label}")

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ExportError(f"Malformed SVG XML in {rel_label} ({exc})") from exc

    if root.tag != f"{{{SVG_NS}}}svg":
        raise ExportError(f"Unexpected SVG root element {root.tag!r} in {rel_label}")
    if not root.attrib.get("viewBox"):
        raise ExportError(f"SVG missing viewBox in {rel_label}")
    if root.attrib.get("role") != "img":
        raise ExportError(f"SVG missing role='img' in {rel_label}")
    if not (root.attrib.get("aria-label") or "").strip():
        raise ExportError(f"SVG missing aria-label in {rel_label}")

    svg_ids: set[str] = set()
    for elem in root.iter():
        if not elem.tag.startswith(f"{{{SVG_NS}}}"):
            raise ExportError(f"Unexpected XML namespace or metadata tag {elem.tag!r} in {rel_label}")
        local_name = elem.tag[len(SVG_NS) + 2 :]
        if local_name not in ALLOWED_SVG_TAGS:
            raise ExportError(f"Disallowed SVG element <{local_name}> in {rel_label}")
        elem_id = elem.attrib.get("id")
        if elem_id:
            svg_ids.add(elem_id)

    for elem in root.iter():
        for attr_name, attr_val in elem.attrib.items():
            if "{" in attr_name:
                raise ExportError(
                    f"Unexpected namespaced SVG attribute {attr_name!r} in {rel_label}"
                )
            lower_name = attr_name.lower()
            if lower_name.startswith("on") or lower_name in ("href", "src", "style"):
                raise ExportError(f"Disallowed SVG attribute {attr_name!r} in {rel_label}")
            if _SVG_ATTR_FORBIDDEN_RE.search(attr_val):
                raise ExportError(f"Disallowed URI or expression in {attr_name!r} of {rel_label}")
            for url_match in _SVG_URL_RE.finditer(attr_val):
                ref = url_match.group(1).strip().strip("\"'")
                if not _SVG_LOCAL_FRAGMENT_RE.match(ref) or ref[1:] not in svg_ids:
                    raise ExportError(
                        f"Disallowed or unresolved SVG url({ref!r}) in {rel_label}"
                    )

    encoded = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


def _format_tag(tag: str, attrs: list[tuple[str, str | None]]) -> str:
    parts = [f"<{tag}"]
    for name, value in attrs:
        if value is None:
            parts.append(f" {name}")
        else:
            escaped = html.escape(value, quote=True)
            parts.append(f' {name}="{escaped}"')
    parts.append(">")
    return "".join(parts)


class SourcePageParser(HTMLParser):
    """Strict validator and span locator for one handbook HTML page."""

    def __init__(self, page_name: str, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.page_name = page_name
        self.text = text
        self.offsets = _line_offsets(text)

        self.has_doctype = False
        self.html_lang: str | None = None
        self.in_head = False
        self.in_body = False
        self.has_main = False
        self.has_search = False
        self.has_theme_toggle = False
        self.has_print_btn = False

        self.ids: set[str] = set()
        self.anchor_hrefs: list[str] = []
        self.referenced_svgs: set[str] = set()

        self.csp_spans: list[tuple[int, int]] = []
        self.icon_spans: list[tuple[int, int, list[tuple[str, str | None]]]] = []
        self.stylesheet_spans: list[tuple[int, int]] = []
        self.img_spans: list[tuple[int, int, list[tuple[str, str | None]]]] = []
        self.topbar_actions_insert_offsets: list[int] = []
        self.script_spans: list[tuple[int, int, str]] = []
        self.inline_style_contents: list[str] = []

        self._active_script_start: int | None = None
        self._active_script_src: str | None = None
        self._active_script_body: list[str] = []

        self._active_style_content_start: int | None = None

    def _current_offset(self) -> int:
        line, col = self.getpos()
        return _pos_to_offset(self.offsets, line, col)

    def handle_decl(self, decl: str) -> None:
        if decl.strip().lower() == "doctype html":
            self.has_doctype = True
            return
        raise ExportError(f"Unexpected HTML declaration <!{decl}> in {self.page_name}")

    def handle_pi(self, data: str) -> None:
        raise ExportError(f"Processing instruction rejected in {self.page_name}")

    def handle_comment(self, data: str) -> None:
        raise ExportError(f"HTML comment or include rejected in {self.page_name}")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower_tag = tag.lower()
        if lower_tag in FORBIDDEN_HTML_TAGS:
            raise ExportError(f"Disallowed HTML tag <{lower_tag}> in {self.page_name}")

        attr_map: dict[str, str | None] = {}
        for k, v in attrs:
            lk = k.lower()
            if lk.startswith("on") or lk in FORBIDDEN_HTML_ATTRS:
                raise ExportError(
                    f"Disallowed attribute {k!r} on <{lower_tag}> in {self.page_name}"
                )
            if lk in attr_map:
                raise ExportError(
                    f"Duplicate attribute {k!r} on <{lower_tag}> in {self.page_name}"
                )
            attr_map[lk] = v

        raw_tag = self.get_starttag_text() or ""
        start_off = self._current_offset()
        end_off = start_off + len(raw_tag)

        elem_id = attr_map.get("id")
        if elem_id:
            if not _SAFE_ID_RE.match(elem_id):
                raise ExportError(f"Unsafe id {elem_id!r} in {self.page_name}")
            self.ids.add(elem_id)

        if lower_tag == "html":
            self.html_lang = attr_map.get("lang")
        elif lower_tag == "head":
            self.in_head = True
        elif lower_tag == "body":
            self.in_body = True
        elif lower_tag == "main" and elem_id == "main-content":
            self.has_main = True
        elif lower_tag == "input":
            if elem_id != "handbook-search" or attr_map.get("type") != "search":
                raise ExportError(f"Unexpected <input> element in {self.page_name}")
            self.has_search = True
        elif lower_tag == "button" and elem_id == "theme-toggle":
            self.has_theme_toggle = True
        elif lower_tag == "button" and elem_id == "print-btn":
            self.has_print_btn = True
        elif lower_tag == "div" and "topbar-actions" in (attr_map.get("class") or "").split():
            self.topbar_actions_insert_offsets.append(end_off)
        elif lower_tag == "meta":
            self._handle_meta(attr_map, start_off, end_off)
        elif lower_tag == "link":
            self._handle_link(attrs, attr_map, start_off, end_off)
        elif lower_tag == "style":
            if not self.in_head:
                raise ExportError(f"<style> outside <head> in {self.page_name}")
            if attrs:
                raise ExportError(f"Unexpected attributes on <style> in {self.page_name}")
            self._active_style_content_start = end_off
        elif lower_tag == "script":
            src = attr_map.get("src")
            if set(attr_map.keys()) != {"src"} or src not in (
                "assets/search-index.js",
                "assets/handbook.js",
            ):
                raise ExportError(f"Unexpected <script> tag in {self.page_name}")
            self._active_script_start = start_off
            self._active_script_src = src
            self._active_script_body = []
        elif lower_tag == "img":
            src = attr_map.get("src")
            if src is None:
                raise ExportError(f"<img> missing src in {self.page_name}")
            if "alt" not in attr_map:
                raise ExportError(f"<img> missing alt in {self.page_name}")
            self.referenced_svgs.add(src)
            self.img_spans.append((start_off, end_off, list(attrs)))
        elif lower_tag == "a":
            href = attr_map.get("href")
            if href is None:
                raise ExportError(f"<a> missing href in {self.page_name}")
            self.anchor_hrefs.append(href)

    def _handle_meta(
        self, attr_map: dict[str, str | None], start_off: int, end_off: int
    ) -> None:
        if not self.in_head:
            raise ExportError(f"<meta> outside <head> in {self.page_name}")
        if attr_map.get("charset") is not None:
            if (attr_map.get("charset") or "").lower() != "utf-8":
                raise ExportError(f"Unsupported charset in {self.page_name}")
            return
        http_equiv = attr_map.get("http-equiv")
        if http_equiv is not None:
            if http_equiv.lower() != "content-security-policy":
                raise ExportError(
                    f"Disallowed meta http-equiv {http_equiv!r} in {self.page_name}"
                )
            self.csp_spans.append((start_off, end_off))
            return
        name = (attr_map.get("name") or "").lower()
        if name not in ALLOWED_META_NAMES:
            raise ExportError(f"Unexpected meta name {name!r} in {self.page_name}")

    def _handle_link(
        self,
        attrs: list[tuple[str, str | None]],
        attr_map: dict[str, str | None],
        start_off: int,
        end_off: int,
    ) -> None:
        if not self.in_head:
            raise ExportError(f"<link> outside <head> in {self.page_name}")
        rel = (attr_map.get("rel") or "").lower()
        href = attr_map.get("href") or ""
        if rel == "stylesheet":
            if set(attr_map.keys()) != {"rel", "href"} or href != "assets/handbook.css":
                raise ExportError(f"Unexpected stylesheet link {href!r} in {self.page_name}")
            self.stylesheet_spans.append((start_off, end_off))
        elif rel == "icon":
            if (
                set(attr_map.keys()) != {"rel", "type", "href"}
                or attr_map.get("type") != "image/svg+xml"
                or href != "assets/nautical-star.svg"
            ):
                raise ExportError(f"Unexpected icon link metadata in {self.page_name}")
            self.referenced_svgs.add(href)
            self.icon_spans.append((start_off, end_off, list(attrs)))
        else:
            raise ExportError(f"Disallowed <link rel={rel!r}> in {self.page_name}")

    def handle_data(self, data: str) -> None:
        if self._active_script_start is not None:
            self._active_script_body.append(data)

    def handle_endtag(self, tag: str) -> None:
        lower_tag = tag.lower()
        if lower_tag == "head":
            self.in_head = False
        elif lower_tag == "body":
            self.in_body = False
        elif lower_tag == "style" and self._active_style_content_start is not None:
            content_end = self._current_offset()
            css_body = self.text[self._active_style_content_start : content_end]
            _vet_css(css_body, f"{self.page_name} inline <style>")
            self.inline_style_contents.append(css_body)
            self._active_style_content_start = None
        elif lower_tag == "script" and self._active_script_start is not None:
            if "".join(self._active_script_body).strip():
                raise ExportError(f"Unexpected inline script content in {self.page_name}")
            end_start = self._current_offset()
            close_gt = self.text.find(">", end_start)
            if close_gt == -1:
                raise ExportError(f"Malformed </script> tag in {self.page_name}")
            assert self._active_script_src is not None
            self.script_spans.append(
                (self._active_script_start, close_gt + 1, self._active_script_src)
            )
            self._active_script_start = None
            self._active_script_src = None
            self._active_script_body = []

    def validate_completeness(self) -> None:
        if not self.has_doctype:
            raise ExportError(f"Missing <!DOCTYPE html> in {self.page_name}")
        if self.html_lang != "en":
            raise ExportError(f"Expected <html lang='en'> in {self.page_name}")
        if not self.has_main:
            raise ExportError(f"Missing <main id='main-content'> in {self.page_name}")
        if not self.has_search:
            raise ExportError(f"Missing #handbook-search in {self.page_name}")
        if not self.has_theme_toggle:
            raise ExportError(f"Missing #theme-toggle in {self.page_name}")
        if not self.has_print_btn:
            raise ExportError(f"Missing #print-btn in {self.page_name}")
        if len(self.csp_spans) != 1:
            raise ExportError(f"Expected exactly one CSP meta tag in {self.page_name}")
        if len(self.stylesheet_spans) != 1:
            raise ExportError(f"Expected exactly one stylesheet link in {self.page_name}")
        if len(self.icon_spans) != 1:
            raise ExportError(f"Expected exactly one icon link in {self.page_name}")
        if len(self.topbar_actions_insert_offsets) != 1:
            raise ExportError(f"Expected exactly one .topbar-actions header container in {self.page_name}")
        script_srcs = [src for _, _, src in self.script_spans]
        if script_srcs != ["assets/search-index.js", "assets/handbook.js"]:
            raise ExportError(
                f"Expected exact search-index.js and handbook.js scripts in {self.page_name}"
            )


def _validate_source_href(
    page_name: str, href: str, ids_by_page: dict[str, set[str]]
) -> None:
    if not href or href != href.strip():
        raise ExportError(f"Empty or padded href in {page_name}")
    if _CONTROL_CHAR_RE.search(href) or any(ch.isspace() for ch in href):
        raise ExportError(f"Unsafe whitespace or control char in href {href!r} ({page_name})")
    if ":" in href or "/" in href or "\\" in href or "?" in href or ".." in href:
        raise ExportError(f"Disallowed external or traversal href {href!r} in {page_name}")

    if href.startswith("#"):
        frag = href[1:]
        if not frag or frag not in ids_by_page[page_name]:
            raise ExportError(f"Broken local fragment {href!r} in {page_name}")
        return

    file_part, sep, frag = href.partition("#")
    if file_part not in EXPECTED_PAGE_SET:
        raise ExportError(f"Disallowed link target {href!r} in {page_name}")
    if sep and (not frag or frag not in ids_by_page[file_part]):
        raise ExportError(f"Broken cross-page fragment {href!r} in {page_name}")


class RenderedPageVerifier(HTMLParser):
    """Post-render verifier ensuring strict CSP, inlining, and link bounds."""

    def __init__(self, page_name: str, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.page_name = page_name
        self.text = text
        self.offsets = _line_offsets(text)
        self.csp_content: str | None = None
        self.script_hashes: list[str] = []
        self.style_hashes: list[str] = []
        self.release_home_count = 0
        self.ids: set[str] = set()
        self.hrefs: list[str] = []

        self._style_start: int | None = None
        self._script_start: int | None = None

    def _current_offset(self) -> int:
        line, col = self.getpos()
        return _pos_to_offset(self.offsets, line, col)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lt = tag.lower()
        am = {k.lower(): v for k, v in attrs}
        raw_tag = self.get_starttag_text() or ""
        end_off = self._current_offset() + len(raw_tag)

        if am.get("id"):
            self.ids.add(am["id"] or "")

        if lt == "meta" and (am.get("http-equiv") or "").lower() == "content-security-policy":
            self.csp_content = am.get("content")
        elif lt == "link":
            rel = (am.get("rel") or "").lower()
            href = am.get("href") or ""
            if rel != "icon" or not href.startswith("data:image/svg+xml;base64,"):
                raise ExportError(f"Non-inlined <link> remained in rendered {self.page_name}")
        elif lt == "img":
            src = am.get("src") or ""
            if not src.startswith("data:image/svg+xml;base64,"):
                raise ExportError(f"Non-inlined <img> remained in rendered {self.page_name}")
        elif lt == "script":
            if am:
                raise ExportError(f"Unexpected attributes on rendered <script> in {self.page_name}")
            self._script_start = end_off
        elif lt == "style":
            if am:
                raise ExportError(f"Unexpected attributes on rendered <style> in {self.page_name}")
            self._style_start = end_off
        elif lt == "a":
            href = am.get("href") or ""
            if href == RELEASE_HOME_HREF:
                self.release_home_count += 1
            else:
                self.hrefs.append(href)

    def handle_endtag(self, tag: str) -> None:
        lt = tag.lower()
        if lt == "style" and self._style_start is not None:
            body = self.text[self._style_start : self._current_offset()]
            self.style_hashes.append(_sha256_csp_hash(body))
            self._style_start = None
        elif lt == "script" and self._script_start is not None:
            body = self.text[self._script_start : self._current_offset()]
            if re.search(
                r"\b(localStorage|sessionStorage|document\.cookie|indexedDB)\b", body
            ):
                raise ExportError(f"Storage API found in rendered {self.page_name}")
            self.script_hashes.append(_sha256_csp_hash(body))
            self._script_start = None

    def verify(self, ids_by_page: dict[str, set[str]]) -> None:
        if not self.csp_content:
            raise ExportError(f"Missing CSP in rendered {self.page_name}")
        if "default-src 'none'" not in self.csp_content or "img-src data:" not in self.csp_content:
            raise ExportError(f"Invalid CSP directives in rendered {self.page_name}")
        for forbidden_tok in ("'unsafe-inline'", "'unsafe-eval'", "'self'", "file:", "http:"):
            if forbidden_tok in self.csp_content:
                raise ExportError(
                    f"Disallowed CSP token {forbidden_tok!r} in rendered {self.page_name}"
                )
        for h in self.script_hashes:
            if h not in self.csp_content:
                raise ExportError(f"Missing script hash in CSP of rendered {self.page_name}")
        for h in self.style_hashes:
            if h not in self.csp_content:
                raise ExportError(f"Missing style hash in CSP of rendered {self.page_name}")
        if self.release_home_count != 1:
            raise ExportError(
                f"Expected exactly one release home link in rendered {self.page_name}"
            )
        for href in self.hrefs:
            _validate_source_href(self.page_name, href, ids_by_page)


def export_portable(
    out_dir: Path,
    source_dir: Path = DEFAULT_SOURCE_DIR,
) -> list[Path]:
    """Validate source assets, render all 10 portable pages, and write them."""
    _validate_source_tree(source_dir)
    _validate_out_dir(out_dir, source_dir)

    # Pass 1: Read and validate all 10 source HTML pages.
    raw_pages: dict[str, str] = {}
    parsed_pages: dict[str, SourcePageParser] = {}
    ids_by_page: dict[str, set[str]] = {}
    all_svg_refs: set[str] = set()

    for page_name in EXPECTED_PAGES:
        page_path = source_dir / page_name
        html_text = _read_utf8_file(page_path, MAX_HTML_BYTES, page_name)
        parser = SourcePageParser(page_name, html_text)
        parser.feed(html_text)
        parser.close()
        parser.validate_completeness()
        raw_pages[page_name] = html_text
        parsed_pages[page_name] = parser
        ids_by_page[page_name] = parser.ids
        all_svg_refs.update(parser.referenced_svgs)

    # Cross-validate all links and fragments across the 10 pages.
    for page_name in EXPECTED_PAGES:
        for href in parsed_pages[page_name].anchor_hrefs:
            _validate_source_href(page_name, href, ids_by_page)

    # Vet and load shared CSS, JS, search index, and all referenced SVGs.
    css_path = _resolve_vetted_path(
        source_dir,
        "assets/handbook.css",
        allowed_dirs=("assets",),
        allowed_suffixes=(".css",),
        label="stylesheet",
    )
    handbook_css = _vet_css(
        _read_utf8_file(css_path, MAX_CSS_BYTES, "assets/handbook.css"),
        "assets/handbook.css",
    )
    combined_css = "\n" + handbook_css.rstrip("\n") + "\n" + PORTABLE_EXTRA_CSS.lstrip("\n")

    js_path = _resolve_vetted_path(
        source_dir,
        "assets/handbook.js",
        allowed_dirs=("assets",),
        allowed_suffixes=(".js",),
        label="script",
    )
    portable_js = "\n" + _vet_and_strip_handbook_js(
        _read_utf8_file(js_path, MAX_JS_BYTES, "assets/handbook.js")
    ).rstrip("\n") + "\n"

    index_path = _resolve_vetted_path(
        source_dir,
        "assets/search-index.js",
        allowed_dirs=("assets",),
        allowed_suffixes=(".js",),
        label="search index",
    )
    portable_search_index = "\n" + _vet_search_index_js(
        _read_utf8_file(index_path, MAX_SEARCH_INDEX_BYTES, "assets/search-index.js"),
        ids_by_page,
    ) + "\n"

    svg_data_uris: dict[str, str] = {}
    for rel_svg in sorted(all_svg_refs):
        svg_path = _resolve_vetted_path(
            source_dir,
            rel_svg,
            allowed_dirs=("assets", "assets/illustrations"),
            allowed_suffixes=(".svg",),
            label="image asset",
        )
        svg_data_uris[rel_svg] = _vet_svg_to_data_uri(svg_path, rel_svg)

    base_css_hash = _sha256_csp_hash(combined_css)
    search_index_hash = _sha256_csp_hash(portable_search_index)
    handbook_js_hash = _sha256_csp_hash(portable_js)

    # Pass 2: Render all 10 portable pages in memory.
    rendered_pages: dict[str, str] = {}
    for page_name in EXPECTED_PAGES:
        text = raw_pages[page_name]
        parser = parsed_pages[page_name]

        style_hashes = [base_css_hash]
        for inline_css in parser.inline_style_contents:
            h = _sha256_csp_hash(inline_css)
            if h not in style_hashes:
                style_hashes.append(h)

        csp_value = (
            "default-src 'none'; "
            f"script-src {search_index_hash} {handbook_js_hash}; "
            f"style-src {' '.join(style_hashes)}; "
            "img-src data:; "
            "font-src 'none'; "
            "connect-src 'none'; "
            "frame-src 'none'; "
            "object-src 'none'; "
            "media-src 'none'; "
            "worker-src 'none'; "
            "base-uri 'none'; "
            "form-action 'none'"
        )
        csp_tag = f'<meta http-equiv="Content-Security-Policy" content="{csp_value}">'

        replacements: list[tuple[int, int, str]] = []

        csp_start, csp_end = parser.csp_spans[0]
        replacements.append((csp_start, csp_end, csp_tag))

        icon_start, icon_end, icon_attrs = parser.icon_spans[0]
        new_icon_attrs = [
            (k, svg_data_uris[v] if k.lower() == "href" and v is not None else v)
            for k, v in icon_attrs
        ]
        replacements.append((icon_start, icon_end, _format_tag("link", new_icon_attrs)))

        css_start, css_end = parser.stylesheet_spans[0]
        replacements.append((css_start, css_end, f"<style>{combined_css}</style>"))

        for img_start, img_end, img_attrs in parser.img_spans:
            new_img_attrs = [
                (k, svg_data_uris[v] if k.lower() == "src" and v is not None else v)
                for k, v in img_attrs
            ]
            replacements.append((img_start, img_end, _format_tag("img", new_img_attrs)))

        actions_off = parser.topbar_actions_insert_offsets[0]
        replacements.append((actions_off, actions_off, f"\n      {RELEASE_HOME_LINK_HTML}"))

        for s_start, s_end, s_src in parser.script_spans:
            if s_src == "assets/search-index.js":
                replacements.append(
                    (s_start, s_end, f"<script>{portable_search_index}</script>")
                )
            else:
                replacements.append((s_start, s_end, f"<script>{portable_js}</script>"))

        replacements.sort(key=lambda item: (item[0], item[1]), reverse=True)
        rendered = text
        prev_start = len(rendered) + 1
        for start, end, repl in replacements:
            if end > prev_start:
                raise ExportError(f"Overlapping rewrite spans in {page_name}")
            rendered = rendered[:start] + repl + rendered[end:]
            prev_start = start

        # Pass 3: Self-verify rendered output before touching the filesystem.
        verifier = RenderedPageVerifier(page_name, rendered)
        verifier.feed(rendered)
        verifier.close()
        verifier.verify(ids_by_page)

        rendered_pages[page_name] = rendered

    # Write fresh output directory and files exclusively (no overwrites).
    try:
        out_dir.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        raise ExportError(f"Unable to create fresh output directory {out_dir} ({exc})") from exc

    written: list[Path] = []
    for page_name in EXPECTED_PAGES:
        target = out_dir / page_name
        data = rendered_pages[page_name].encode("utf-8")
        try:
            with open(target, "xb") as fh:
                fh.write(data)
        except OSError as exc:
            raise ExportError(f"Failed writing {target} ({exc})") from exc
        written.append(target)

    return written


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="export.py",
        description="Export a self-contained 10-page portable copy of the Nautical Handbook.",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Path to a fresh output directory that does not yet exist.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    out_dir = Path(args.out)
    try:
        written = export_portable(out_dir=out_dir, source_dir=DEFAULT_SOURCE_DIR)
    except ExportError as exc:
        print(f"Export failed - {exc}", file=sys.stderr)
        return 1
    print(f"Exported {len(written)} portable handbook pages to {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
