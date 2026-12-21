"""Offline validation suite for the Nautical OS User Handbook.

Uses Python 3 standard library only — zero external dependencies.
Validates local links, anchor targets, search index freshness and integrity,
absence of remote assets/JS, SVG well-formedness, launcher script, and .desktop entry.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import unittest
import xml.etree.ElementTree as ET

HANDBOOK_ROOT = Path(__file__).resolve().parent.parent
OVERLAY_DIR = HANDBOOK_ROOT / "overlay"
SITE_DIR = OVERLAY_DIR / "usr" / "share" / "nautical" / "handbook"
LAUNCHER = OVERLAY_DIR / "usr" / "bin" / "nautical-handbook"
DESKTOP = OVERLAY_DIR / "usr" / "share" / "applications" / "nautical-handbook.desktop"

sys.path.insert(0, str(HANDBOOK_ROOT / "tools"))
import build_search_index  # noqa: E402


class HtmlInspector(HTMLParser):
    """Collect ids, links, assets, and structural landmarks from an HTML page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.html_lang: str | None = None
        self.ids: set[str] = set()
        self.links: list[tuple[str, str]] = []  # (tag, href)
        self.srcs: list[tuple[str, str]] = []   # (tag, src)
        self.has_title = False
        self.has_main = False
        self.has_skip = False
        self.has_search = False
        self.has_theme_toggle = False
        self.has_print_btn = False
        self.text_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "html":
            self.html_lang = attr_map.get("lang")
        if attr_map.get("id"):
            self.ids.add(attr_map["id"])
        if tag == "title":
            self.has_title = True
        if tag == "main" and attr_map.get("id") == "main-content":
            self.has_main = True
        if tag == "a" and "skip-link" in (attr_map.get("class") or ""):
            self.has_skip = True
        if attr_map.get("id") == "handbook-search":
            self.has_search = True
        if attr_map.get("id") == "theme-toggle":
            self.has_theme_toggle = True
        if attr_map.get("id") == "print-btn":
            self.has_print_btn = True

        href = attr_map.get("href")
        if href is not None:
            self.links.append((tag, href))
        src = attr_map.get("src")
        if src is not None:
            self.srcs.append((tag, src))

    def handle_data(self, data: str) -> None:
        self.text_chunks.append(data)


class TestHandbookStructureAndLinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html_files = sorted(SITE_DIR.glob("*.html"))
        cls.parsed: dict[str, HtmlInspector] = {}
        for path in cls.html_files:
            inspector = HtmlInspector()
            inspector.feed(path.read_text(encoding="utf-8"))
            cls.parsed[path.name] = inspector

    def test_expected_pages_exist(self) -> None:
        expected = {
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
        }
        self.assertTrue(expected.issubset(set(self.parsed.keys())))

    def test_accessibility_and_ui_landmarks(self) -> None:
        for name, doc in self.parsed.items():
            with self.subTest(page=name):
                self.assertEqual(doc.html_lang, "en")
                self.assertTrue(doc.has_title, f"{name} missing <title>")
                self.assertTrue(doc.has_main, f"{name} missing <main id='main-content'>")
                self.assertTrue(doc.has_skip, f"{name} missing skip-link")
                self.assertTrue(doc.has_search, f"{name} missing #handbook-search")
                self.assertTrue(doc.has_theme_toggle, f"{name} missing #theme-toggle")
                self.assertTrue(doc.has_print_btn, f"{name} missing #print-btn")

    def test_all_local_links_and_anchors_resolve(self) -> None:
        for name, doc in self.parsed.items():
            for tag, href in doc.links:
                with self.subTest(page=name, tag=tag, href=href):
                    self.assertFalse(
                        re.match(r"^(https?:|//|data:)", href, re.IGNORECASE),
                        f"Remote or non-local href in {name}: {href}",
                    )
                    if href.startswith("#"):
                        target_id = href[1:]
                        self.assertIn(
                            target_id,
                            doc.ids,
                            f"Missing local anchor #{target_id} in {name}",
                        )
                    else:
                        file_part, _, frag = href.partition("#")
                        target_path = (SITE_DIR / file_part).resolve()
                        self.assertTrue(
                            target_path.is_file(),
                            f"Broken local link {href} in {name}",
                        )
                        if frag and target_path.suffix == ".html":
                            target_doc = self.parsed[target_path.name]
                            self.assertIn(
                                frag,
                                target_doc.ids,
                                f"Broken anchor #{frag} in {href} referenced from {name}",
                            )

    def test_all_local_assets_resolve_and_no_remote_scripts(self) -> None:
        for name, doc in self.parsed.items():
            for tag, src in doc.srcs:
                with self.subTest(page=name, tag=tag, src=src):
                    self.assertFalse(
                        re.match(r"^(https?:|//)", src, re.IGNORECASE),
                        f"Remote asset src in {name}: {src}",
                    )
                    asset_path = (SITE_DIR / src).resolve()
                    self.assertTrue(
                        asset_path.is_file(),
                        f"Missing local asset {src} referenced in {name}",
                    )

    def test_css_and_js_have_no_remote_urls(self) -> None:
        remote_pat = re.compile(r"(https?://|@import\s+['\"]?//|fetch\s*\(|XMLHttpRequest)", re.IGNORECASE)
        for asset in (SITE_DIR / "assets").glob("*"):
            if asset.suffix in (".css", ".js"):
                text = asset.read_text(encoding="utf-8")
                if asset.name == "search-index.js":
                    continue
                self.assertIsNone(
                    remote_pat.search(text),
                    f"Remote URL or network call detected in {asset.name}",
                )

    def test_no_destructive_disk_or_broad_sudo_shell_commands(self) -> None:
        forbidden = [
            re.compile(r"\bdd\s+if="),
            re.compile(r"\bwipefs\s+-a"),
            re.compile(r"\bsgdisk\s+--zap-all"),
            re.compile(r"\bmkfs\."),
            re.compile(r"\bsudo\s+(-i|su\b|bash\b|sh\b)"),
        ]
        for name, doc in self.parsed.items():
            body = " ".join(doc.text_chunks)
            for pat in forbidden:
                self.assertIsNone(
                    pat.search(body),
                    f"Forbidden command pattern {pat.pattern!r} found in {name}",
                )


class TestSearchIndex(unittest.TestCase):
    def test_search_index_json_and_js_valid_and_fresh(self) -> None:
        json_path = SITE_DIR / "assets" / "search-index.json"
        js_path = SITE_DIR / "assets" / "search-index.js"
        self.assertTrue(json_path.is_file(), "search-index.json missing")
        self.assertTrue(js_path.is_file(), "search-index.js missing")

        data = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertIsInstance(data, list)
        self.assertGreaterEqual(len(data), 25)

        js_text = js_path.read_text(encoding="utf-8")
        self.assertIn("window.NAUTICAL_SEARCH_INDEX =", js_text)
        prefix = "window.NAUTICAL_SEARCH_INDEX = "
        idx = js_text.index(prefix) + len(prefix)
        js_payload = js_text[idx:].strip()
        self.assertTrue(js_payload.endswith(";"))
        js_data = json.loads(js_payload[:-1])
        self.assertEqual(data, js_data, "search-index.js and search-index.json differ")

        fresh = build_search_index.build_index(SITE_DIR)
        self.assertEqual(
            data,
            fresh,
            "Search index is stale — run 'python3 tools/build_search_index.py' or 'make index'",
        )

    def test_search_index_entries_point_to_real_targets(self) -> None:
        data = json.loads((SITE_DIR / "assets" / "search-index.json").read_text(encoding="utf-8"))
        ids_by_page: dict[str, set[str]] = {}
        for html_file in SITE_DIR.glob("*.html"):
            insp = HtmlInspector()
            insp.feed(html_file.read_text(encoding="utf-8"))
            ids_by_page[html_file.name] = insp.ids

        all_text = []
        for entry in data:
            url = entry["url"]
            anchor = entry["anchor"]
            self.assertIn(url, ids_by_page, f"Index references missing page {url}")
            if anchor:
                self.assertIn(
                    anchor,
                    ids_by_page[url],
                    f"Index references missing anchor #{anchor} on {url}",
                )
            self.assertTrue(entry["title"].strip())
            self.assertTrue(entry["text"].strip())
            all_text.append(entry["title"] + " " + entry["text"] + " " + entry["keywords"])

        corpus = " ".join(all_text).lower()
        for required_term in (
            "first hour",
            "super + shift + s or print",
            "host-demo",
            "hostctl.sh",
            "nautical-workbench docker preflight",
            "nautical-hardware-check",
            "nautical-model check --json",
            "nautical-model forget",
            "nautical-model pull nautical-light-3b --set-default",
            "nautical-model start custom --name nautical-light-3b",
            "nautical-model remove nautical-light-3b --delete-file",
            "nautical-full-7b",
            "temporary writable layer",
            "nautical-ui --tools",
            "empty directories",
            "uefi",
            "bootx64.efi",
            "--no-nvram",
            "luks2",
            "snapper",
            "rsync",
            "nautical-recovery-check",
            "nautical-recovery maintenance",
            "nautical-rescue",
            "nautical-host",
            "nautical-settings --page privacy",
            "pacman -syu",
            "makepkg",
            "docker",
            "podman compose",
            "nautical-workbench",
            "linux-lts",
            "nvidia-open",
            "openbox",
            "hyprland",
            "waybar",
            "nautical-settings",
            "nautical-model",
            "nautical-media",
            "llama-server",
            "nautical prompt init",
            "nautical diagnose",
            "whisper-cli",
            "nautical-recovery",
            "nautical-theme",
        ):
            self.assertIn(required_term, corpus, f"Expected topic missing from search index: {required_term}")


class TestSvgsAndLauncher(unittest.TestCase):
    def test_all_svgs_are_valid_accessible_xml(self) -> None:
        svgs = list((SITE_DIR / "assets").rglob("*.svg"))
        self.assertGreaterEqual(len(svgs), 6)
        for svg_path in svgs:
            with self.subTest(svg=svg_path.name):
                tree = ET.parse(svg_path)
                root = tree.getroot()
                self.assertTrue(root.tag.endswith("svg"))
                self.assertIsNotNone(root.attrib.get("viewBox"), f"{svg_path.name} missing viewBox")
                self.assertEqual(root.attrib.get("role"), "img", f"{svg_path.name} missing role='img'")
                self.assertTrue(
                    bool(root.attrib.get("aria-label")),
                    f"{svg_path.name} missing aria-label",
                )

    def test_launcher_script_contract(self) -> None:
        self.assertTrue(LAUNCHER.is_file(), "nautical-handbook launcher missing")
        text = LAUNCHER.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env sh\n"))
        self.assertIn("set -eu", text)
        self.assertIn("xdg-open", text)
        self.assertIn("/usr/share/nautical/handbook", text)
        self.assertIn("--hotkeys", text)

    def test_desktop_entry_contract(self) -> None:
        self.assertTrue(DESKTOP.is_file(), "nautical-handbook.desktop missing")
        text = DESKTOP.read_text(encoding="utf-8")
        for expected in (
            "[Desktop Entry]",
            "Type=Application",
            "Name=Nautical Handbook",
            "Exec=/usr/bin/nautical-handbook",
            "Icon=nautical-star",
            "Terminal=false",
            "Categories=Utility;Documentation;",
            "[Desktop Action Hotkeys]",
            "Exec=/usr/bin/nautical-handbook --hotkeys",
        ):
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
