#!/usr/bin/env python3
"""Build local offline search index (search-index.js and search-index.json)
from the handbook HTML pages using Python 3 standard library only.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys

HANDBOOK_DIR = (
    Path(__file__).resolve().parent.parent
    / "overlay"
    / "usr"
    / "share"
    / "nautical"
    / "handbook"
)

PAGE_ORDER = [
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
]


class SectionExtractor(HTMLParser):
    """Extract page title and h2[id]-delimited sections from <main>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.page_title_parts: list[str] = []
        self.in_main = False
        self.main_depth = 0
        self.skip_depth = 0
        self.in_h1 = False
        self.h1_parts: list[str] = []
        self.in_h2 = False
        self.current_h2_id: str | None = None
        self.current_h2_parts: list[str] = []
        self.current_section: dict[str, str] | None = None
        self.sections: list[dict[str, str]] = []
        self.intro_parts: list[str] = []
        self.keywords_parts: list[str] = []
        self.in_code_or_kbd = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "title":
            self.in_title = True
            return
        if tag == "main":
            self.in_main = True
            self.main_depth = 1
            return
        if not self.in_main:
            return
        self.main_depth += 1
        if tag in ("nav", "script", "style") or "footer-note" in (attr_map.get("class") or ""):
            self.skip_depth += 1
            return
        if self.skip_depth:
            self.skip_depth += 1
            return
        if tag == "h1":
            self.in_h1 = True
        elif tag == "h2" and attr_map.get("id"):
            self._flush_section()
            self.in_h2 = True
            self.current_h2_id = attr_map["id"]
            self.current_h2_parts = []
        elif tag in ("code", "kbd"):
            self.in_code_or_kbd = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
            return
        if not self.in_main:
            return
        if self.skip_depth:
            self.skip_depth -= 1
            self.main_depth -= 1
            if self.main_depth <= 0:
                self.in_main = False
            return
        if tag == "h1":
            self.in_h1 = False
        elif tag == "h2" and self.in_h2:
            self.in_h2 = False
            heading = _clean(" ".join(self.current_h2_parts))
            self.current_section = {
                "anchor": self.current_h2_id or "",
                "title": heading,
                "text_parts": [],
                "kw_parts": [],
            }
        elif tag in ("code", "kbd"):
            self.in_code_or_kbd = False
        self.main_depth -= 1
        if self.main_depth <= 0:
            self._flush_section()
            self.in_main = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.page_title_parts.append(data)
            return
        if not self.in_main or self.skip_depth:
            return
        if self.in_h1:
            self.h1_parts.append(data)
        if self.in_h2:
            self.current_h2_parts.append(data)
            return
        if self.current_section is not None:
            self.current_section["text_parts"].append(data)
            if self.in_code_or_kbd:
                self.current_section["kw_parts"].append(data)
        else:
            self.intro_parts.append(data)
            if self.in_code_or_kbd:
                self.keywords_parts.append(data)

    def _flush_section(self) -> None:
        if self.current_section is not None:
            text = _clean(" ".join(self.current_section["text_parts"]))
            kw = _clean(" ".join(self.current_section["kw_parts"]))
            self.sections.append(
                {
                    "anchor": self.current_section["anchor"],
                    "title": self.current_section["title"],
                    "text": text,
                    "keywords": kw,
                }
            )
            self.current_section = None


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def build_index(handbook_dir: Path = HANDBOOK_DIR) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    html_files = [handbook_dir / name for name in PAGE_ORDER if (handbook_dir / name).is_file()]
    extra = sorted(p for p in handbook_dir.glob("*.html") if p not in html_files)
    html_files.extend(extra)

    for path in html_files:
        parser = SectionExtractor()
        parser.feed(path.read_text(encoding="utf-8"))
        raw_title = _clean(" ".join(parser.page_title_parts))
        page_title = raw_title.split("—")[0].strip() or path.stem
        h1_title = _clean(" ".join(parser.h1_parts)) or page_title
        intro_text = _clean(" ".join(parser.intro_parts))
        if intro_text:
            entries.append(
                {
                    "url": path.name,
                    "anchor": "",
                    "pageTitle": page_title,
                    "title": h1_title,
                    "keywords": _clean(" ".join(parser.keywords_parts)),
                    "text": intro_text,
                }
            )
        for sec in parser.sections:
            if not sec["title"] or not sec["text"]:
                continue
            entries.append(
                {
                    "url": path.name,
                    "anchor": sec["anchor"],
                    "pageTitle": page_title,
                    "title": sec["title"],
                    "keywords": sec["keywords"],
                    "text": sec["text"],
                }
            )
    return entries


def write_index(handbook_dir: Path = HANDBOOK_DIR) -> int:
    entries = build_index(handbook_dir)
    assets_dir = handbook_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    json_text = json.dumps(entries, indent=2, ensure_ascii=False) + "\n"
    (assets_dir / "search-index.json").write_text(json_text, encoding="utf-8")
    js_text = (
        "/* Auto-generated by tools/build_search_index.py — offline handbook search index */\n"
        "window.NAUTICAL_SEARCH_INDEX = "
        + json.dumps(entries, ensure_ascii=False)
        + ";\n"
    )
    (assets_dir / "search-index.js").write_text(js_text, encoding="utf-8")
    return len(entries)


def main() -> int:
    count = write_index()
    print(f"Indexed {count} handbook sections.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
