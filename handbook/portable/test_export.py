"""Focused real-markup and synthetic validation tests for handbook/portable/export.py.

Uses Python 3.11+ standard library only.
"""

from __future__ import annotations

import base64
import hashlib
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

PORTABLE_DIR = Path(__file__).resolve().parent
EXPORT_SCRIPT = PORTABLE_DIR / "export.py"

sys.path.insert(0, str(PORTABLE_DIR))
import export  # noqa: E402


class _RenderedInspector(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.text = text
        self.offsets = export._line_offsets(text)
        self.csp: str | None = None
        self.ids: set[str] = set()
        self.hrefs: list[str] = []
        self.imgs: list[dict[str, str | None]] = []
        self.links: list[dict[str, str | None]] = []
        self.scripts: list[str] = []
        self.styles: list[str] = []
        self._script_start: int | None = None
        self._style_start: int | None = None

    def _off(self) -> int:
        line, col = self.getpos()
        return export._pos_to_offset(self.offsets, line, col)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        am = {k.lower(): v for k, v in attrs}
        end_off = self._off() + len(self.get_starttag_text() or "")
        if am.get("id"):
            self.ids.add(am["id"] or "")
        if tag == "meta" and (am.get("http-equiv") or "").lower() == "content-security-policy":
            self.csp = am.get("content")
        elif tag == "a" and am.get("href") is not None:
            self.hrefs.append(am["href"] or "")
        elif tag == "img":
            self.imgs.append(am)
        elif tag == "link":
            self.links.append(am)
        elif tag == "script":
            self._script_start = end_off
        elif tag == "style":
            self._style_start = end_off

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script_start is not None:
            self.scripts.append(self.text[self._script_start : self._off()])
            self._script_start = None
        elif tag == "style" and self._style_start is not None:
            self.styles.append(self.text[self._style_start : self._off()])
            self._style_start = None


def _b64_sha256(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


class TestRealHandbookExport(unittest.TestCase):
    def test_cli_export_ten_pages_inlined_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_a = Path(td) / "Details" / "Handbook"
            out_b = Path(td) / "Second" / "Handbook"

            res_a = subprocess.run(
                [sys.executable, "-ISB", str(EXPORT_SCRIPT), "--out", str(out_a)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_a.returncode, 0, res_a.stderr)
            self.assertIn("Exported 10 portable handbook pages", res_a.stdout)

            res_b = subprocess.run(
                [sys.executable, "-ISB", str(EXPORT_SCRIPT), "--out", str(out_b)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_b.returncode, 0, res_b.stderr)

            files_a = sorted(p.name for p in out_a.iterdir())
            self.assertEqual(files_a, sorted(export.EXPECTED_PAGES))
            self.assertTrue(all(p.is_file() for p in out_a.iterdir()))

            parsed: dict[str, _RenderedInspector] = {}
            for name in export.EXPECTED_PAGES:
                bytes_a = (out_a / name).read_bytes()
                bytes_b = (out_b / name).read_bytes()
                self.assertEqual(bytes_a, bytes_b, f"Non-deterministic output for {name}")
                self.assertNotIn(b"\r", bytes_a, f"CRLF found in {name}")
                text = bytes_a.decode("utf-8")
                insp = _RenderedInspector(text)
                insp.feed(text)
                insp.close()
                parsed[name] = insp

            for name, insp in parsed.items():
                with self.subTest(page=name):
                    self.assertIsNotNone(insp.csp)
                    csp = insp.csp or ""
                    self.assertIn("default-src 'none'", csp)
                    self.assertIn("img-src data:", csp)
                    self.assertIn("connect-src 'none'", csp)
                    self.assertIn("frame-src 'none'", csp)
                    self.assertIn("object-src 'none'", csp)
                    self.assertNotIn("'unsafe-inline'", csp)
                    self.assertNotIn("file:", csp)

                    self.assertEqual(len(insp.scripts), 2)
                    for script_body in insp.scripts:
                        self.assertIn(_b64_sha256(script_body), csp)
                        self.assertNotIn("localStorage", script_body)
                        self.assertNotIn("sessionStorage", script_body)
                        self.assertNotIn("document.cookie", script_body)
                        self.assertNotIn("indexedDB", script_body)

                    self.assertIn("window.NAUTICAL_SEARCH_INDEX =", insp.scripts[0])
                    self.assertIn("function applyTheme", insp.scripts[1])
                    self.assertIn("function initSearch", insp.scripts[1])

                    expected_styles = 2 if name == "hotkeys.html" else 1
                    self.assertEqual(len(insp.styles), expected_styles)
                    for style_body in insp.styles:
                        self.assertIn(_b64_sha256(style_body), csp)
                    self.assertIn("@media print", insp.styles[0])

                    self.assertEqual(len(insp.links), 1)
                    self.assertEqual(insp.links[0].get("rel"), "icon")
                    self.assertTrue(
                        (insp.links[0].get("href") or "").startswith("data:image/svg+xml;base64,")
                    )

                    self.assertGreaterEqual(len(insp.imgs), 1)
                    for img in insp.imgs:
                        src = img.get("src") or ""
                        self.assertTrue(src.startswith("data:image/svg+xml;base64,"))
                        self.assertIn("alt", img)
                        decoded = base64.b64decode(src.split(",", 1)[1]).decode("utf-8")
                        root = ET.fromstring(decoded)
                        self.assertEqual(root.tag, f"{{{export.SVG_NS}}}svg")

                    self.assertEqual(insp.hrefs.count(export.RELEASE_HOME_HREF), 1)
                    for href in insp.hrefs:
                        if href == export.RELEASE_HOME_HREF:
                            continue
                        if href.startswith("#"):
                            self.assertIn(href[1:], insp.ids)
                        else:
                            page_part, _, frag = href.partition("#")
                            self.assertIn(page_part, parsed)
                            if frag:
                                self.assertIn(frag, parsed[page_part].ids)

            # Verify illustration alt text and logo width/height are retained.
            assistant_imgs = parsed["assistant.html"].imgs
            self.assertEqual(len(assistant_imgs), 2)
            self.assertEqual(assistant_imgs[0].get("width"), "28")
            self.assertEqual(assistant_imgs[0].get("height"), "28")
            self.assertIn("Architecture diagram", assistant_imgs[1].get("alt") or "")

    def test_cli_rejects_output_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "existing"
            out_dir.mkdir()
            sentinel = out_dir / "keep.txt"
            sentinel.write_text("unchanged", encoding="utf-8")

            res = subprocess.run(
                [sys.executable, "-ISB", str(EXPORT_SCRIPT), "--out", str(out_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("already exists", res.stderr)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "unchanged")


class TestSyntheticRejections(unittest.TestCase):
    def _clone_handbook(self, root: Path) -> Path:
        dst = root / "src_handbook"
        shutil.copytree(export.DEFAULT_SOURCE_DIR, dst)
        return dst

    def _assert_rejected(self, src: Path, out: Path, pattern: str) -> None:
        with self.assertRaises(export.ExportError) as ctx:
            export.export_portable(out_dir=out, source_dir=src)
        self.assertRegex(str(ctx.exception), re.compile(pattern, re.IGNORECASE))
        self.assertFalse(out.exists(), "Failed export must not create output directory")

    def test_rejects_unexpected_and_missing_pages(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._clone_handbook(root)
            (src / "extra.html").write_text("<!DOCTYPE html>", encoding="utf-8")
            self._assert_rejected(src, root / "out1", "Unexpected HTML")

            (src / "extra.html").unlink()
            (src / "recovery.html").unlink()
            self._assert_rejected(src, root / "out2", "Missing expected handbook")

    def test_rejects_external_navigation_and_parent_paths_in_source(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._clone_handbook(root)
            idx = src / "index.html"
            orig = idx.read_text(encoding="utf-8")

            idx.write_text(
                orig.replace("recipes.html", "https://example.com/recipes.html", 1),
                encoding="utf-8",
            )
            self._assert_rejected(src, root / "out1", "Disallowed external or traversal href")

            idx.write_text(
                orig.replace("recipes.html", "../../Start%20Here.html", 1),
                encoding="utf-8",
            )
            self._assert_rejected(src, root / "out2", "Disallowed external or traversal href")

    def test_rejects_includes_and_dangerous_markup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._clone_handbook(root)
            idx = src / "index.html"
            orig = idx.read_text(encoding="utf-8")

            cases = [
                ("<!--#include virtual='/etc/passwd'-->", "comment or include"),
                ("<iframe src='index.html'></iframe>", "Disallowed HTML tag"),
                ("<p onclick='alert(1)'>bad</p>", "Disallowed attribute"),
                ("<p style='color:red'>bad</p>", "Disallowed attribute"),
                ("<script>alert(1)</script>", "Unexpected <script>"),
            ]
            for i, (snippet, msg) in enumerate(cases):
                idx.write_text(orig.replace("</main>", f"{snippet}\n</main>", 1), encoding="utf-8")
                self._assert_rejected(src, root / f"out_{i}", msg)

    def test_rejects_unexpected_asset_paths_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._clone_handbook(root)
            idx = src / "index.html"
            orig = idx.read_text(encoding="utf-8")

            # Unexpected non-SVG image extension.
            (src / "assets" / "fake.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            idx.write_text(
                orig.replace(
                    "assets/nautical-star.svg",
                    "assets/fake.png",
                ),
                encoding="utf-8",
            )
            self._assert_rejected(src, root / "out_icon", "Unexpected icon link metadata")

            # Reset and inject unexpected SVG metadata element.
            idx.write_text(orig, encoding="utf-8")
            star = src / "assets" / "nautical-star.svg"
            star_orig = star.read_text(encoding="utf-8")
            star.write_text(
                star_orig.replace("</svg>", "<metadata><rdf/></metadata></svg>"),
                encoding="utf-8",
            )
            self._assert_rejected(src, root / "out_meta", "Disallowed SVG element")

            # Inject script inside SVG.
            star.write_text(
                star_orig.replace("</svg>", "<script>alert(1)</script></svg>"),
                encoding="utf-8",
            )
            self._assert_rejected(src, root / "out_svg_script", "Disallowed SVG element")

            # Inject external URL inside SVG.
            star.write_text(
                star_orig.replace("</svg>", '<rect fill="url(https://evil.invalid/x)"/></svg>'),
                encoding="utf-8",
            )
            self._assert_rejected(src, root / "out_svg_url", "Disallowed URI")

    def test_rejects_unsafe_css_and_js(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._clone_handbook(root)
            css = src / "assets" / "handbook.css"
            css_orig = css.read_text(encoding="utf-8")
            css.write_text('@import url("https://fonts.example/a.css");\n' + css_orig, encoding="utf-8")
            self._assert_rejected(src, root / "out_css", "Forbidden CSS construct")
            css.write_text(css_orig, encoding="utf-8")

            js = src / "assets" / "handbook.js"
            js_orig = js.read_text(encoding="utf-8")
            js.write_text(js_orig + "\nfetch('https://example.com');\n", encoding="utf-8")
            self._assert_rejected(src, root / "out_js", "Forbidden JS construct")

    def test_rejects_symlinks_in_source_and_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = self._clone_handbook(root)
            out = root / "out"

            real_link = src / "assets" / "link.svg"
            try:
                os.symlink(src / "assets" / "nautical-star.svg", real_link)
            except (OSError, NotImplementedError):
                # Fallback when Windows user lacks symlink creation privilege.
                orig_is_symlink = Path.is_symlink

                def fake_is_symlink(self_path: Path) -> bool:
                    if self_path.name == "nautical-star.svg":
                        return True
                    return orig_is_symlink(self_path)

                with mock.patch.object(Path, "is_symlink", fake_is_symlink):
                    self._assert_rejected(src, out, "Symlink rejected")
            else:
                self._assert_rejected(src, out, "Symlink rejected")


if __name__ == "__main__":
    unittest.main()
