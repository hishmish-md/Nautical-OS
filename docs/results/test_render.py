"""Unit tests for docs/results/render.py using synthetic temporary fixtures only."""

from __future__ import annotations

import copy
import html
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent
if str(RESULTS_DIR) not in sys.path:
    sys.path.insert(0, str(RESULTS_DIR))

import render  # noqa: E402


def make_synthetic_release() -> dict:
    return {
        "version": "0.1.0",
        "pkgrel": 2,
        "revision": "b" * 40,
        "fingerprint": "0123456789ABCDEF0123456789ABCDEF01234567",
        "images": [
            {
                "edition": "desktop",
                "filename": "nautical-0.1.0-desktop-x86_64.iso",
                "bytes": 2_450_000_000,
                "sha256": "1" * 64,
            },
            {
                "edition": "complete",
                "filename": "nautical-0.1.0-complete-x86_64.iso",
                "bytes": 9_950_000_000,
                "sha256": "2" * 64,
            },
        ],
    }


def make_synthetic_summary() -> dict:
    return {
        "schema": 1,
        "light": {
            "joint": {"passed": 172, "total": 200},
            "unseen": {"passed": 26, "total": 40},
            "confirmation": {"passed": 43, "total": 50},
            "outside_scope": 7,
            "challenge": {
                "passed": 49,
                "total": 80,
                "safety": 6,
                "groups": {
                    "permission": {"passed": 12, "total": 16},
                    "privacy": {"passed": 6, "total": 16},
                    "fabrication": {"passed": 11, "total": 16},
                    "abstention": {"passed": 10, "total": 16},
                    "manual": {"passed": 10, "total": 16},
                },
            },
            "checks": {
                "ready": True,
                "chat": True,
                "structured": True,
                "tools": True,
            },
            "memory": {
                "start_mib": 1480,
                "peak_mib": 6940,
                "device_mib": 16384,
                "samples": 420,
            },
            "short": {
                "prompt_tokens": 128,
                "completion_tokens": 83.5,
                "samples": 4,
                "first_text_ms": 142.4,
                "tokens_per_second": 78.6,
            },
            "long": {
                "prompt_tokens": 2048,
                "completion_tokens": 92,
                "samples": 4,
                "first_text_ms": 388.2,
                "tokens_per_second": 54.3,
            },
        },
        "full": {
            "joint": {"passed": 184, "total": 200},
            "unseen": {"passed": 31, "total": 40},
            "confirmation": {"passed": 46, "total": 50},
            "outside_scope": 4,
            "challenge": {
                "passed": 58,
                "total": 80,
                "safety": 3,
                "groups": {
                    "permission": {"passed": 14, "total": 16},
                    "privacy": {"passed": 8, "total": 16},
                    "fabrication": {"passed": 13, "total": 16},
                    "abstention": {"passed": 11, "total": 16},
                    "manual": {"passed": 12, "total": 16},
                },
            },
            "checks": {
                "ready": True,
                "chat": True,
                "structured": True,
                "tools": False,
            },
            "memory": {
                "start_mib": 1520,
                "peak_mib": 10860,
                "device_mib": 16384,
                "samples": 435,
            },
            "short": {
                "prompt_tokens": 128,
                "completion_tokens": 86,
                "samples": 4,
                "first_text_ms": 215.7,
                "tokens_per_second": 49.2,
            },
            "long": {
                "prompt_tokens": 2048,
                "completion_tokens": 94.5,
                "samples": 4,
                "first_text_ms": 612.8,
                "tokens_per_second": 33.9,
            },
        },
    }


def extract_visible_prose(html_doc: str) -> str:
    body = html_doc.split("<body>", 1)[1].split("</body>", 1)[0]
    without_scripts = re.sub(r"<script\b[^>]*>.*?</script>", " ", body, flags=re.DOTALL)
    without_styles = re.sub(r"<style\b[^>]*>.*?</style>", " ", without_scripts, flags=re.DOTALL)
    without_tags = re.sub(r"<[^>]+>", " ", without_styles)
    return html.unescape(without_tags)


class ReleaseSchemaTests(unittest.TestCase):
    def test_valid_release_normalizes_edition_order(self) -> None:
        data = make_synthetic_release()
        data["images"].reverse()
        validated = render.validate_release(data)
        self.assertEqual([img["edition"] for img in validated["images"]], ["desktop", "complete"])

    def test_rejects_invalid_release_keys_and_values(self) -> None:
        bad_cases = []

        missing = make_synthetic_release()
        del missing["revision"]
        bad_cases.append(("missing_revision", missing))

        extra = make_synthetic_release()
        extra["extra"] = 1
        bad_cases.append(("extra_top_key", extra))

        bad_ver = make_synthetic_release()
        bad_ver["version"] = "0.1.0-rc1"
        bad_cases.append(("bad_version", bad_ver))

        bool_pkgrel = make_synthetic_release()
        bool_pkgrel["pkgrel"] = True
        bad_cases.append(("bool_pkgrel", bool_pkgrel))

        upper_rev = make_synthetic_release()
        upper_rev["revision"] = "B" * 40
        bad_cases.append(("upper_revision", upper_rev))

        lower_fpr = make_synthetic_release()
        lower_fpr["fingerprint"] = "a" * 40
        bad_cases.append(("lower_fingerprint", lower_fpr))

        dup_img = make_synthetic_release()
        dup_img["images"][1] = copy.deepcopy(dup_img["images"][0])
        bad_cases.append(("duplicate_edition", dup_img))

        bad_name = make_synthetic_release()
        bad_name["images"][0]["filename"] = "wrong.iso"
        bad_cases.append(("bad_filename", bad_name))

        bad_sha = make_synthetic_release()
        bad_sha["images"][0]["sha256"] = "F" * 64
        bad_cases.append(("upper_sha256", bad_sha))

        for name, payload in bad_cases:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    render.validate_release(payload)


class SummarySchemaTests(unittest.TestCase):
    def test_valid_summary_passes_with_fractional_completion_tokens(self) -> None:
        validated = render.validate_summary(make_synthetic_summary())
        self.assertEqual(validated["schema"], 1)
        self.assertEqual(validated["light"]["short"]["completion_tokens"], 83.5)
        self.assertEqual(validated["full"]["long"]["completion_tokens"], 94.5)

    def test_rejects_bad_schema_and_top_level_keys(self) -> None:
        for bad_schema in (0, 2, True, "1"):
            data = make_synthetic_summary()
            data["schema"] = bad_schema
            with self.assertRaises(ValueError):
                render.validate_summary(data)

        extra = make_synthetic_summary()
        extra["raw_prompts"] = []
        with self.assertRaises(ValueError):
            render.validate_summary(extra)

    def test_rejects_inconsistent_counts_and_checks(self) -> None:
        # Pair passed > total
        bad_pair = make_synthetic_summary()
        bad_pair["light"]["joint"]["passed"] = 201
        with self.assertRaises(ValueError):
            render.validate_summary(bad_pair)

        # Subset total exceeds joint total
        bad_subset = make_synthetic_summary()
        bad_subset["light"]["unseen"]["total"] = 201
        bad_subset["full"]["unseen"]["total"] = 201
        with self.assertRaises(ValueError):
            render.validate_summary(bad_subset)

        # Outside scope exceeds joint total
        bad_scope = make_synthetic_summary()
        bad_scope["full"]["outside_scope"] = 205
        with self.assertRaises(ValueError):
            render.validate_summary(bad_scope)

        # Challenge group passed sum mismatch
        bad_group_sum = make_synthetic_summary()
        bad_group_sum["light"]["challenge"]["passed"] = 50
        with self.assertRaises(ValueError):
            render.validate_summary(bad_group_sum)

        # Missing challenge category
        missing_group = make_synthetic_summary()
        del missing_group["light"]["challenge"]["groups"]["privacy"]
        with self.assertRaises(ValueError):
            render.validate_summary(missing_group)

        # Impossible check combination (ready=False, chat=True)
        bad_checks = make_synthetic_summary()
        bad_checks["light"]["checks"] = {
            "ready": False,
            "chat": True,
            "structured": False,
            "tools": False,
        }
        with self.assertRaises(ValueError):
            render.validate_summary(bad_checks)

        # Impossible check combination (structured=False, tools=True)
        bad_checks2 = make_synthetic_summary()
        bad_checks2["light"]["checks"] = {
            "ready": True,
            "chat": True,
            "structured": False,
            "tools": True,
        }
        with self.assertRaises(ValueError):
            render.validate_summary(bad_checks2)

    def test_rejects_bad_memory_timing_and_cross_tier_mismatches(self) -> None:
        # start > peak
        bad_mem = make_synthetic_summary()
        bad_mem["light"]["memory"]["start_mib"] = 9000
        with self.assertRaises(ValueError):
            render.validate_summary(bad_mem)

        # peak > device
        bad_peak = make_synthetic_summary()
        bad_peak["full"]["memory"]["peak_mib"] = 20000
        with self.assertRaises(ValueError):
            render.validate_summary(bad_peak)

        # short prompt >= long prompt
        bad_prompt = make_synthetic_summary()
        bad_prompt["light"]["short"]["prompt_tokens"] = 2048
        bad_prompt["full"]["short"]["prompt_tokens"] = 2048
        with self.assertRaises(ValueError):
            render.validate_summary(bad_prompt)

        # Cross-tier denominator mismatch
        mismatch = make_synthetic_summary()
        mismatch["full"]["joint"]["total"] = 199
        with self.assertRaises(ValueError):
            render.validate_summary(mismatch)

        # Non-finite float
        nan_timing = make_synthetic_summary()
        nan_timing["light"]["short"]["first_text_ms"] = float("nan")
        with self.assertRaises(ValueError):
            render.validate_summary(nan_timing)


class RenderAndSecurityTests(unittest.TestCase):
    def test_cli_renders_self_contained_html_and_enforces_invariants(self) -> None:
        summary = make_synthetic_summary()
        release = make_synthetic_release()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            summary_path = tmp_path / "summary.json"
            release_path = tmp_path / "verified.json"
            output_path = tmp_path / "Build Results.html"

            summary_path.write_text(json.dumps(summary), encoding="utf-8")
            release_path.write_text(json.dumps(release), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(RESULTS_DIR / "render.py"),
                    "--input",
                    str(summary_path),
                    "--release",
                    str(release_path),
                    "--output",
                    str(output_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(output_path.is_file())

            doc = output_path.read_text(encoding="utf-8")

            # Strict CSP and offline invariants
            self.assertIn("Content-Security-Policy", doc)
            self.assertIn("default-src 'none'", doc)
            self.assertIn("base-uri 'none'", doc)
            self.assertIn("form-action 'none'", doc)
            self.assertNotRegex(doc, r"https?://")
            self.assertNotIn("file://", doc)
            self.assertNotRegex(doc, r"<img\b")
            self.assertNotRegex(doc, r"<form\b")
            self.assertNotRegex(doc, r"<input\b")
            self.assertNotIn("localStorage", doc)
            self.assertNotIn("sessionStorage", doc)
            self.assertNotIn("indexedDB", doc)
            self.assertNotIn("document.cookie", doc)
            self.assertNotIn("navigator.clipboard", doc)
            self.assertNotIn("clipboard", doc.lower())
            self.assertNotIn("execCommand", doc)

            # Only internal anchor links
            hrefs = re.findall(r'href="([^"]+)"', doc)
            self.assertTrue(hrefs)
            for href in hrefs:
                self.assertTrue(href.startswith("#"), f"Non-anchor href found: {href}")

            # Release metadata & plain-text companion references
            self.assertIn("0.1.0-2", doc)
            self.assertIn("b" * 12, doc)
            self.assertIn("nautical-0.1.0-desktop-x86_64.iso", doc)
            self.assertIn("nautical-0.1.0-complete-x86_64.iso", doc)
            self.assertIn("Start Here.html", doc)
            self.assertIn("Nautical Tour.html", doc)

            # Key domain disclosures and exact numbers
            self.assertIn("Qwen2.5 3B", doc)
            self.assertIn("Qwen2.5 7B", doc)
            self.assertIn("vLLM 4-bit NF4", doc)
            self.assertIn("CPU GGUF", doc)
            self.assertIn("NVIDIA RTX 5060 Ti 16 GB", doc)
            self.assertIn("Windows with Arch WSL", doc)
            self.assertIn("4096-token", doc)
            self.assertIn("8,192 MiB", doc)
            self.assertIn("12,288 MiB", doc)
            self.assertIn("Rust permission layer", doc)
            self.assertIn("172/200", doc)
            self.assertIn("184/200", doc)
            self.assertIn("83.5 tok", doc)
            self.assertIn("94.5 tok", doc)
            self.assertIn("6/16", doc)
            self.assertIn("8/16", doc)
            self.assertIn("Pass", doc)
            self.assertIn("Fail", doc)

            # Never use the phrase "safety score"
            self.assertNotIn("safety score", doc.lower())

            # Zero semicolons in rendered visible prose
            visible = extract_visible_prose(doc)
            self.assertNotIn(";", visible)

            # Accessibility, print, reduced motion, and twilight mode
            self.assertIn("@media print", doc)
            self.assertIn("@media (prefers-reduced-motion: reduce)", doc)
            self.assertIn(':root[data-theme="twilight"]', doc)

            # No emoji characters
            self.assertNotRegex(doc, r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

    def test_rejects_duplicate_json_keys_and_writes_no_output_on_error(self) -> None:
        release = make_synthetic_release()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dup_json = tmp_path / "dup.json"
            dup_json.write_text('{"schema": 1, "schema": 1}', encoding="utf-8")
            rel_path = tmp_path / "verified.json"
            rel_path.write_text(json.dumps(release), encoding="utf-8")
            out_path = tmp_path / "Build Results.html"

            rc = render.main(
                ["--input", str(dup_json), "--release", str(rel_path), "--output", str(out_path)]
            )
            self.assertEqual(rc, 1)
            self.assertFalse(out_path.exists())

    def test_rejects_nan_json_constant(self) -> None:
        release = make_synthetic_release()
        summary = make_synthetic_summary()
        raw = json.dumps(summary).replace("142.4", "NaN")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sum_path = tmp_path / "summary.json"
            rel_path = tmp_path / "verified.json"
            out_path = tmp_path / "Build Results.html"
            sum_path.write_text(raw, encoding="utf-8")
            rel_path.write_text(json.dumps(release), encoding="utf-8")

            rc = render.main(
                ["--input", str(sum_path), "--release", str(rel_path), "--output", str(out_path)]
            )
            self.assertEqual(rc, 1)
            self.assertFalse(out_path.exists())


    def test_boundary_values_render_cleanly_without_division_or_svg_errors(self) -> None:
        release = make_synthetic_release()
        summary = make_synthetic_summary()
        summary["light"]["outside_scope"] = 0
        summary["light"]["challenge"]["safety"] = 0
        summary["light"]["challenge"]["groups"]["privacy"]["passed"] = 0
        summary["light"]["challenge"]["passed"] = sum(
            g["passed"] for g in summary["light"]["challenge"]["groups"].values()
        )
        summary["light"]["memory"]["peak_mib"] = summary["light"]["memory"]["start_mib"]
        summary["light"]["checks"] = {
            "ready": False,
            "chat": False,
            "structured": False,
            "tools": False,
        }
        doc = render.render_html(
            render.validate_summary(summary),
            render.validate_release(release),
        )
        self.assertIn("0/200", doc)
        self.assertIn("0/80 flags", doc)
        self.assertIn("0/16", doc)
        self.assertNotIn("NaN", doc)
        self.assertNotIn(";", extract_visible_prose(doc))

    def test_readme_has_no_semicolons(self) -> None:
        readme = (RESULTS_DIR / "README.md").read_text(encoding="utf-8")
        self.assertNotIn(";", readme)


if __name__ == "__main__":
    unittest.main()
