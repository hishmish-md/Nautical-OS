#!/usr/bin/env python3
"""Unit tests for Nautical's offline quick reference renderer."""

from __future__ import annotations

import html
import re
import tempfile
import unittest
from pathlib import Path

import render

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_GUIDES_DIR = REPO_ROOT / "assistant" / "guides"


def _write_toml(directory: Path, name: str, content: str) -> Path:
    path = directory / name
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


class ParserTests(unittest.TestCase):
    def test_loads_real_87_topics_across_six_categories(self) -> None:
        categories = render.load_catalog(REAL_GUIDES_DIR)
        self.assertEqual(
            [c.key for c in categories],
            ["nautical", "workstation", "system", "shell", "development", "foundations"],
        )
        all_topics = [t for c in categories for t in c.topics]
        self.assertEqual(len(all_topics), 87)
        self.assertEqual(len({t.id for t in all_topics}), 87)
        for cat in categories:
            titles = [t.title.lower() for t in cat.topics]
            self.assertEqual(titles, sorted(titles))
            for topic in cat.topics:
                self.assertTrue(topic.keywords)
                self.assertTrue(topic.body)

    def test_rejects_missing_or_empty_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                render.load_catalog(root / "missing")
            with self.assertRaises(ValueError):
                render.load_catalog(root)

    def test_rejects_unknown_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _write_toml(
                Path(tmp),
                "sample.toml",
                """[[topic]]
id = "sample-topic"
title = "Sample title"
source = "sample(1)"
groups = [["sample"], ["topic"]]
avoid = ["skip"]
example = "What is a sample?"
body = "Sample body."
extra = "nope"
""",
            )
            with self.assertRaises(ValueError):
                render.load_catalog(Path(tmp))

    def test_rejects_duplicate_id_across_files(self) -> None:
        entry = """[[topic]]
id = "dup-topic"
title = "Duplicate"
source = "dup(1)"
groups = [["dup"], ["topic"]]
avoid = []
example = "What is dup?"
body = "Duplicate body."
"""
        with tempfile.TemporaryDirectory() as tmp:
            _write_toml(Path(tmp), "a.toml", entry)
            _write_toml(Path(tmp), "b.toml", entry)
            with self.assertRaises(ValueError):
                render.load_catalog(Path(tmp))

    def test_rejects_invalid_id_and_control_chars(self) -> None:
        bad_cases = [
            ("Bad_ID", '"Title"', '"Body"'),
            ("valid-id", '"Bad\\u0000Title"', '"Body"'),
            ("valid-id", '"Title"', '"Bad\\u0007Body"'),
        ]
        for tid, title_toml, body_toml in bad_cases:
            with tempfile.TemporaryDirectory() as tmp:
                _write_toml(
                    Path(tmp),
                    "sample.toml",
                    f"""[[topic]]
id = "{tid}"
title = {title_toml}
source = "sample(1)"
groups = [["sample"], ["topic"]]
avoid = []
example = "Question?"
body = {body_toml}
""",
                )
                with self.assertRaises(ValueError):
                    render.load_catalog(Path(tmp))


class EscapingTests(unittest.TestCase):
    def test_escapes_all_catalog_fields_and_preserves_line_breaks(self) -> None:
        raw_title = 'Check <script> & "quotes" \'here\''
        raw_source = "man(1) · <tag> & 'ref'"
        raw_example = 'How do I check <img> & "a"?'
        raw_body = "Line one with <b>html</b> & `cmd`.\n\n```sh\necho \"<ok>\"\n```"

        with tempfile.TemporaryDirectory() as tmp:
            _write_toml(
                Path(tmp),
                "custom.toml",
                f"""[[topic]]
id = "escape-check"
title = '''{raw_title}'''
source = '''{raw_source}'''
groups = [["escape", "<kw>"], ["html"]]
avoid = ["secret-avoid-token"]
example = '''{raw_example}'''
body = '''
{raw_body}
'''
""",
            )
            categories = render.load_catalog(Path(tmp))
            doc = render.render_html(categories)

        self.assertNotIn("<script>alert", doc)
        self.assertNotIn(raw_title, doc)
        self.assertNotIn("<b>html</b>", doc)
        self.assertNotIn("secret-avoid-token", doc)

        self.assertIn(html.escape(raw_title, quote=True), doc)
        self.assertIn(html.escape(raw_source, quote=True), doc)
        self.assertIn(html.escape(raw_example, quote=True), doc)
        self.assertIn("&lt;b&gt;html&lt;/b&gt; &amp; <code>cmd</code>", doc)
        self.assertIn('<code class="example-code">echo &quot;&lt;ok&gt;&quot;</code>', doc)
        self.assertNotIn("<ok>", doc)


class OutputIntegrityTests(unittest.TestCase):
    def test_cli_renders_self_contained_safe_html_for_real_catalog(self) -> None:
        categories = render.load_catalog(REAL_GUIDES_DIR)
        all_topics = [t for c in categories for t in c.topics]

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "Details" / "Quick reference.html"
            rc = render.main(["--guides", str(REAL_GUIDES_DIR), "--output", str(out_path)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_path.is_file())
            doc = out_path.read_text(encoding="utf-8")

        self.assertTrue(doc.startswith("<!DOCTYPE html>"))
        self.assertIn('<meta http-equiv="Content-Security-Policy" content="', doc)
        self.assertIn("default-src 'none'", doc)
        self.assertIn("base-uri 'none'", doc)
        self.assertIn("form-action 'none'", doc)

        # No external resources anywhere in the rendered HTML.
        for token in ("http://", "https://", "<link ", "<script src"):
            self.assertNotIn(token, doc, f"Unexpected external token in HTML: {token}")

        # Inspect embedded <style> and <script> blocks for forbidden constructs.
        style_match = re.search(r"<style>(.*?)</style>", doc, re.DOTALL)
        script_match = re.search(r"<script>(.*?)</script>", doc, re.DOTALL)
        self.assertIsNotNone(style_match)
        self.assertIsNotNone(script_match)
        css_block = style_match.group(1)
        js_block = script_match.group(1)

        self.assertNotIn("@import", css_block)
        self.assertNotIn("url(", css_block)

        forbidden_js = (
            "import ",
            "import(",
            "eval(",
            "new Function",
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "navigator.clipboard",
            "fetch(",
            "XMLHttpRequest",
        )
        for token in forbidden_js:
            self.assertNotIn(token, js_block, f"Unexpected token in embedded JS: {token}")

        # No external hrefs: every href must be a local fragment link (#...).
        hrefs = re.findall(r'href="([^"]*)"', doc)
        self.assertTrue(hrefs)
        for href in hrefs:
            self.assertTrue(href.startswith("#"), f"Non-local href found: {href}")

        # Every real topic is rendered verbatim (escaped) in static HTML for no-JS readability.
        plain = re.sub(r'</?code(?: class="example-code")?>', "", doc)
        for topic in all_topics:
            self.assertIn(f'id="{topic.id}"', doc)
            self.assertIn(html.escape(topic.title, quote=True), doc)
            self.assertIn(html.escape(topic.source, quote=True), doc)
            self.assertIn(html.escape(topic.example, quote=True), doc)
            code = chr(96)
            expected = topic.body.replace(code * 3 + "sh\n", "").replace("\n" + code * 3, "").replace(code, "")
            self.assertIn(html.escape(expected, quote=True), plain)

        # Responsive, dark theme, reduced motion and print rules present.
        self.assertIn("@media (prefers-color-scheme: dark)", doc)
        self.assertIn("@media (prefers-reduced-motion: reduce)", doc)
        self.assertIn("@media print", doc)


if __name__ == "__main__":
    unittest.main()
