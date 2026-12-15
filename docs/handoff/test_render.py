"""Unit tests for docs/handoff/render.py using synthetic temporary fixtures only."""

from __future__ import annotations

import copy
import json
import re
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

HANDOFF_DIR = Path(__file__).resolve().parent
if str(HANDOFF_DIR) not in sys.path:
    sys.path.insert(0, str(HANDOFF_DIR))

import render  # noqa: E402


def make_dummy_release() -> dict:
    return {
        "version": "0.1.0",
        "pkgrel": 1,
        "revision": "a" * 40,
        "fingerprint": "0123456789ABCDEF0123456789ABCDEF01234567",
        "images": [
            {
                "edition": "desktop",
                "filename": "nautical-0.1.0-desktop-x86_64.iso",
                "bytes": 2_400_000_000,
                "sha256": "1" * 64,
            },
            {
                "edition": "complete",
                "filename": "nautical-0.1.0-complete-x86_64.iso",
                "bytes": 9_800_000_000,
                "sha256": "2" * 64,
            },
        ],
    }


def make_tiny_png(width: int = 2, height: int = 2) -> bytes:
    """Create a minimal valid RGBA PNG in memory."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + (b"\x18\x56\xb8\xff" * width) for _ in range(height))
    idat = zlib.compress(raw_rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


class SchemaValidationTests(unittest.TestCase):
    def test_valid_release_passes_and_normalizes_order(self) -> None:
        data = make_dummy_release()
        data["images"].reverse()
        validated = render.validate_release(data)
        self.assertEqual(validated["version"], "0.1.0")
        self.assertEqual(validated["pkgrel"], 1)
        self.assertEqual([i["edition"] for i in validated["images"]], ["desktop", "complete"])

    def test_rejects_missing_or_extra_top_level_keys(self) -> None:
        missing = make_dummy_release()
        del missing["fingerprint"]
        with self.assertRaises(ValueError):
            render.validate_release(missing)

        extra = make_dummy_release()
        extra["unexpected"] = "nope"
        with self.assertRaises(ValueError):
            render.validate_release(extra)

    def test_rejects_invalid_scalar_fields(self) -> None:
        cases = [
            ("version", "0.1.0-rc1"),
            ("version", "<script>"),
            ("pkgrel", 0),
            ("pkgrel", -2),
            ("pkgrel", True),
            ("pkgrel", "1"),
            ("revision", "A" * 40),
            ("revision", "a" * 39),
            ("fingerprint", "a" * 40),
            ("fingerprint", "0123 4567" * 5),
        ]
        for key, bad_value in cases:
            with self.subTest(key=key, bad_value=bad_value):
                data = make_dummy_release()
                data[key] = bad_value
                with self.assertRaises(ValueError):
                    render.validate_release(data)

    def test_rejects_invalid_images_entries(self) -> None:
        # Wrong count
        one = make_dummy_release()
        one["images"] = one["images"][:1]
        with self.assertRaises(ValueError):
            render.validate_release(one)

        # Duplicate edition
        dup = make_dummy_release()
        dup["images"][1] = copy.deepcopy(dup["images"][0])
        with self.assertRaises(ValueError):
            render.validate_release(dup)

        # Mismatched filename
        bad_name = make_dummy_release()
        bad_name["images"][0]["filename"] = "nautical-0.1.0-complete-x86_64.iso"
        with self.assertRaises(ValueError):
            render.validate_release(bad_name)

        # Boolean or zero bytes
        for bad_bytes in (0, -10, True, "2400000000"):
            data = make_dummy_release()
            data["images"][0]["bytes"] = bad_bytes
            with self.assertRaises(ValueError):
                render.validate_release(data)

        # Uppercase sha256
        bad_sha = make_dummy_release()
        bad_sha["images"][0]["sha256"] = "A" * 64
        with self.assertRaises(ValueError):
            render.validate_release(bad_sha)

        # Extra key in image object
        extra_key = make_dummy_release()
        extra_key["images"][0]["url"] = "https://example.invalid"
        with self.assertRaises(ValueError):
            render.validate_release(extra_key)


class RenderOutputTests(unittest.TestCase):
    def test_cli_renders_standalone_offline_html_with_real_images(self) -> None:
        release = make_dummy_release()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "verified.json"
            output_path = tmp_path / "Start Here.html"
            input_path.write_text(json.dumps(release), encoding="utf-8")

            rc = render.main(["--input", str(input_path), "--output", str(output_path)])
            self.assertEqual(rc, 0)
            self.assertTrue(output_path.is_file())

            doc = output_path.read_text(encoding="utf-8")

            # Security & offline invariants
            self.assertIn("Content-Security-Policy", doc)
            self.assertIn("default-src 'none'", doc)
            self.assertNotRegex(doc, r"https?://")
            self.assertNotIn("file://", doc)

            # Never link executables, ISOs, or scripts from href
            hrefs = re.findall(r'href="([^"]+)"', doc)
            self.assertTrue(hrefs)
            for href in hrefs:
                self.assertTrue(href.startswith("#"), f"Unexpected non-anchor href: {href}")

            # Release metadata & verification commands present
            self.assertIn(release["fingerprint"], doc)
            self.assertIn(release["revision"], doc)
            for img in release["images"]:
                self.assertIn(img["filename"], doc)
                self.assertIn(img["sha256"], doc)
                self.assertIn(f"{img['bytes']:,} bytes", doc)
                self.assertIn(
                    f"python verify_media.py --fingerprint {release['fingerprint']} {img['filename']}",
                    doc,
                )

            # Windows launcher filenames described as text only
            self.assertIn("Try Nautical.cmd", doc)
            self.assertIn("Open Installer.cmd", doc)

            # Embedded real screenshots (hero + 4 gallery images)
            self.assertGreaterEqual(doc.count("data:image/png;base64,"), 5)

            # No emoji characters
            self.assertNotRegex(doc, r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

    def test_optional_gallery_omitted_cleanly_when_only_hero_exists(self) -> None:
        release = make_dummy_release()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            img_dir = tmp_path / "images"
            img_dir.mkdir()
            (img_dir / "welcome.png").write_bytes(make_tiny_png(16, 9))

            input_path = tmp_path / "verified.json"
            output_path = tmp_path / "Start Here.html"
            input_path.write_text(json.dumps(release), encoding="utf-8")

            rc = render.main(
                [
                    "--input",
                    str(input_path),
                    "--output",
                    str(output_path),
                    "--images-dir",
                    str(img_dir),
                ]
            )
            self.assertEqual(rc, 0)
            doc = output_path.read_text(encoding="utf-8")
            self.assertEqual(doc.count("data:image/png;base64,"), 1)
            body = doc.split("</style>", 1)[1]
            self.assertNotIn("gallery-grid", body)
            self.assertNotIn("gallery-card", body)

    def test_cli_fails_on_invalid_json_or_missing_hero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bad_json = tmp_path / "bad.json"
            bad_json.write_text('{"version": "0.1.0"}', encoding="utf-8")
            out_path = tmp_path / "out.html"

            rc = render.main(["--input", str(bad_json), "--output", str(out_path)])
            self.assertEqual(rc, 1)
            self.assertFalse(out_path.exists())

            good_json = tmp_path / "good.json"
            good_json.write_text(json.dumps(make_dummy_release()), encoding="utf-8")
            empty_imgs = tmp_path / "empty_imgs"
            empty_imgs.mkdir()

            rc_missing_hero = render.main(
                [
                    "--input",
                    str(good_json),
                    "--output",
                    str(out_path),
                    "--images-dir",
                    str(empty_imgs),
                ]
            )
            self.assertEqual(rc_missing_hero, 1)
            self.assertFalse(out_path.exists())


if __name__ == "__main__":
    unittest.main()
