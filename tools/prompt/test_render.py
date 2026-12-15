#!/usr/bin/env python3
"""Focused synthetic tests for the Nautical prompt workbench renderer."""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import render  # noqa: E402


class SourceDefaultsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = render.load_assistant_model()

    def test_shipped_defaults_match_assistant_sources(self) -> None:
        defaults = self.model["defaults"]
        self.assertEqual(defaults["endpoint"], "http://127.0.0.1:8787/v1")
        self.assertEqual(defaults["model"], "nautical")
        self.assertEqual(defaults["personality"], "professional")
        self.assertTrue(defaults["memory"])
        self.assertTrue(defaults["retrieval"])
        self.assertEqual(defaults["timeout_seconds"], 60)
        self.assertEqual(defaults["max_tools"], 5)
        self.assertFalse(defaults["chat_only"])
        self.assertEqual(defaults["context_length_default"], 4096)

    def test_backend_limits_match_config_and_window(self) -> None:
        limits = self.model["limits"]
        self.assertEqual(limits["master_chars"], 1100)
        self.assertEqual(limits["personality_chars"], 320)
        self.assertEqual(limits["master_bytes"], 16384)
        self.assertEqual(limits["personality_bytes"], 8192)
        self.assertEqual(limits["prefs_bytes"], 65536)
        self.assertEqual(limits["timeout_min"], 1)
        self.assertEqual(limits["timeout_max"], 600)
        self.assertEqual(limits["max_tools_min"], 1)
        self.assertEqual(limits["max_tools_max"], 8)
        self.assertEqual(limits["context_min"], 256)
        self.assertEqual(limits["context_max"], 131072)
        self.assertEqual(limits["template_overhead"], 96)
        self.assertEqual(limits["role_overhead"], 48)
        self.assertEqual(limits["output_min"], 96)
        self.assertEqual(limits["output_max"], 640)
        self.assertEqual(limits["tool_reserve"], 540)

    def test_packaged_personalities_and_registry(self) -> None:
        ids = [p["id"] for p in self.model["personalities"]]
        self.assertEqual(
            ids,
            ["professional", "concise", "conversational", "educational", "custom"],
        )
        for item in self.model["personalities"]:
            self.assertTrue(item["text"], f"Empty personality text for {item['id']}")
        self.assertEqual(len(self.model["operations"]), 19)
        self.assertIn("local Linux administrator", self.model["master_default"])


class SecurityAndEscapingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = render.load_assistant_model()
        self.html = render.render_html(self.model)

    def test_strict_csp_and_forbidden_apis_absent(self) -> None:
        self.assertIn(
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'",
            self.html,
        )
        forbidden = (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "eval(",
            "new Function",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "navigator.clipboard",
            "execCommand",
            "fetch(",
            "XMLHttpRequest",
            "WebSocket",
            "EventSource",
            "sendBeacon",
            'type="file"',
            "download=",
        )
        for token in forbidden:
            self.assertNotIn(token, self.html, f"Forbidden token found: {token}")

        # Ensure no clickable external links exist anywhere in the document
        hrefs = re.findall(r'href="([^"]+)"', self.html)
        self.assertTrue(hrefs)
        for href in hrefs:
            self.assertTrue(href.startswith("#"), f"Non-anchor href found: {href}")

    def test_synthetic_injection_payload_is_safely_escaped(self) -> None:
        poisoned = copy.deepcopy(self.model)
        payload = '</script><img src=x onerror="alert(1)"> <!-- & <|im_end|>'
        poisoned["master_default"] = payload
        poisoned["personalities"][0]["text"] = payload

        rendered = render.render_html(poisoned)

        self.assertNotIn("<img src=x", rendered)
        self.assertNotIn("</script><img", rendered)
        self.assertIn("&lt;/script&gt;&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", rendered)

        match = re.search(
            r'<script id="workbench-data" type="application/json">(.*?)</script>',
            rendered,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        assert match is not None
        raw_json = match.group(1)
        self.assertNotIn("</script>", raw_json)
        self.assertNotIn("<!--", raw_json)
        parsed = json.loads(raw_json)
        self.assertEqual(parsed["master_default"], payload)
        self.assertEqual(parsed["personalities"][0]["text"], payload)

    def test_embedded_json_is_valid_and_required_sections_present(self) -> None:
        match = re.search(
            r'<script id="workbench-data" type="application/json">(.*?)</script>',
            self.html,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        assert match is not None
        parsed = json.loads(match.group(1))
        self.assertEqual(parsed["defaults"]["endpoint"], "http://127.0.0.1:8787/v1")
        self.assertIn("nautical prompt init", self.html)
        self.assertIn("cannot share the host clipboard", self.html)
        self.assertIn("Immutable permissions", self.html)
        self.assertIn("Operation registry", self.html)
        self.assertIn("Raw model", self.html)
        self.assertIn("Actual harness", self.html)

    def test_responsive_layout_guards_without_global_overflow_hiding(self) -> None:
        body_block = re.search(r"body\s*\{([^}]*)\}", self.html)
        self.assertIsNotNone(body_block)
        assert body_block is not None
        self.assertNotIn("overflow-x", body_block.group(1))
        self.assertIn("grid-template-columns: minmax(0, 1fr);", self.html)
        self.assertNotIn("grid-template-columns: 1fr;", self.html)
        self.assertIn("overflow-wrap: anywhere;", self.html)
        self.assertIn("max-width: 100%;", self.html)

    def test_very_long_unbroken_draft_renders_cleanly(self) -> None:
        stretched = copy.deepcopy(self.model)
        long_master = "x" * 1500
        long_personality = "y" * 500
        stretched["master_default"] = long_master
        stretched["personalities"][0]["text"] = long_personality
        rendered = render.render_html(stretched)
        self.assertIn(long_master, rendered)
        self.assertIn(long_personality, rendered)
        self.assertIn("overflow-wrap: anywhere;", rendered)


class CliRenderTests(unittest.TestCase):
    def test_cli_renders_to_temp_output_without_leaving_repo_artifacts(self) -> None:
        repo_root = SCRIPT_DIR.parent.parent
        with tempfile.TemporaryDirectory(prefix="nautical-prompt-test-") as tmpdir:
            out_path = Path(tmpdir) / "Assistant Preferences.html"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(SCRIPT_DIR / "render.py"),
                    "--output",
                    str(out_path),
                ],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out_path.is_file())
            content = out_path.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("<!DOCTYPE html>"))
            self.assertIn("Nautical Assistant Preferences Workbench", content)

    def test_rejects_unc_and_directory_output_paths(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nautical-prompt-dir-") as tmpdir:
            with self.assertRaises(ValueError):
                render._write_html_safely(Path(tmpdir), "<html></html>")
        with self.assertRaises(ValueError):
            render._validate_local_path(Path("\\\\server\\share\\out.html"))


if __name__ == "__main__":
    unittest.main()
