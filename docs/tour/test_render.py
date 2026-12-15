"""Synthetic fixtures only. Run with python -B -m unittest discover -s docs/tour."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import struct
import tempfile
import unittest
import zlib
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

if __package__:
    from . import render
else:
    import render

png = render.png
HERE = Path(__file__).resolve().parent


def chunk(kind: bytes, payload: bytes = b"") -> bytes:
    return (
        struct.pack(">I", len(payload)) + kind + payload
        + struct.pack(">I", zlib.crc32(kind + payload))
    )


def picture(width=32, height=20, extra=b"", *, raw=None, data=None, interlace=0):
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, interlace)
    if data is None:
        if raw is None:
            raw = (b"\x00" + b"\x42\x82\xbf" * width) * height
        data = zlib.compress(raw)
    return (
        png.SIGNATURE + chunk(b"IHDR", header) + extra
        + chunk(b"IDAT", data) + chunk(b"IEND")
    )


def slide(**changes):
    return dict({
        "chapter": "First steps",
        "title": "A sample",
        "image": "frames/grid.png",
        "alt": "A blue test rectangle.",
        "caption": "A short description.",
    }, **changes)


def manifest():
    return {
        "schema": 1, "title": "Test tour", "intro": "Synthetic test data.",
        "slides": [
            slide(notes=["A short note."]),
            slide(title="A second sample"),
            slide(title="One more", chapter="Second chapter"),
        ],
    }


class Document(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.tags = []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def find(self, name):
        return [attrs for tag, attrs in self.tags if tag == name]


class TourTests(unittest.TestCase):
    def setUp(self):
        self.sandbox = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(self.sandbox.cleanup)
        self.base = Path(self.sandbox.name)
        self.folder = self.base / "approved"
        self.image = self.folder / "frames/grid.png"
        self.image.parent.mkdir(parents=True)
        self.image.write_bytes(picture())
        self.source = self.folder / "tour.json"
        self.output = self.base / "Visitor guide.html"
        self.put(manifest())

    def put(self, obj):
        self.source.write_text(json.dumps(obj), encoding="utf-8")
        return self.source

    def page(self):
        return "".join(render.render(render.load_tour(self.source)))

    def command(self, *args):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            result = render.main(["--input", str(self.source), *args])
        self.assertNotIn("Traceback", stream.getvalue())
        return result

    def test_deterministic_self_contained_reading_order(self):
        page = self.page()
        self.assertEqual(page, self.page())
        doc = Document(page)
        self.assertEqual(len(doc.find("article")), 3)
        self.assertEqual([a["value"] for a in doc.find("option")], ["0", "2"])
        self.assertLess(page.index("A second sample"), page.index("One more"))
        self.assertNotIn("frames/grid", page)
        self.assertNotIn(str(self.base), page)
        self.assertEqual(len(doc.find("img")), 3)
        for image in doc.find("img"):
            self.assertTrue(image.get("alt"))
            prefix, encoded = image["src"].split(",", 1)
            self.assertEqual(prefix, "data:image/png;base64")
            self.assertEqual(base64.b64decode(encoded, validate=True), picture())
        for article in doc.find("article"):
            self.assertNotIn("hidden", article)
            self.assertIn(f'id="{article["aria-labelledby"]}"', page)
        self.assertIn("@media print", page)

    def test_no_active_urls_storage_or_untrusted_attributes(self):
        page = self.page()
        doc = Document(page)
        for tag, attrs in doc.tags:
            self.assertNotIn(tag, ("a", "base", "form", "iframe", "object", "embed", "link"))
            self.assertFalse(any(a.startswith("on") or a in {"style", "href", "srcset"} for a in attrs))
            if tag != "img":
                self.assertNotIn("src", attrs)
        script = re.search(r"<script>(.*?)</script>", page, re.DOTALL)[1]
        for token in ("fetch(", "XMLHttpRequest", "clipboard", "localStorage", "sessionStorage",
                      "document.cookie", "indexedDB", "innerHTML", "eval(", "window.open"):
            self.assertNotIn(token, script)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)

    def test_exact_inline_hashes_and_no_permissive_fallbacks(self):
        page = self.page()
        policy = next(m["content"] for m in Document(page).find("meta")
                      if m.get("http-equiv") == "Content-Security-Policy")
        for tag in ("script", "style"):
            body, = re.findall(fr"<{tag}>(.*?)</{tag}>", page, re.DOTALL)
            value = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{value}'", policy)
        self.assertIn("default-src 'none'", policy)
        self.assertIn("connect-src 'none'", policy)
        self.assertNotIn("unsafe", policy)

    def test_text_cannot_escape_into_markup_or_template(self):
        attack = '"><img onerror="run()"></script> $js & $title'
        obj = dict(manifest(), title=attack, intro=attack, slides=[
            slide(chapter=attack, title=attack, caption=attack, alt=attack, notes=[attack])
        ])
        self.put(obj)
        page = self.page()
        doc = Document(page)
        self.assertEqual(len(doc.find("script")), 1)
        self.assertEqual(len(doc.find("img")), 1)
        self.assertEqual(doc.find("img")[0]["alt"], attack)
        self.assertNotIn(attack, page)
        self.assertIn("$js &amp; $title", page)
        self.assertNotIn("onerror", doc.find("img")[0])

    def test_strict_manifest_and_chapter_grouping(self):
        bad_slides = [
            slide(title=""), slide(chapter="   "), slide(alt=None), slide(extra=1),
            slide(caption="a\nb"), slide(alt="a\u202eb"), slide(title="\ud800"),
            slide(notes=["note"] * 5), slide(notes="note"), slide(notes=[True]),
            slide(notes=["x" * 181]), slide(image=1), slide(title="x" * 101),
        ]
        for obj in [
            {}, dict(manifest(), schema=True), dict(manifest(), schema=2),
            dict(manifest(), extra={}), dict(manifest(), slides=[]),
            dict(manifest(), slides=[slide()] * 37),
            dict(manifest(), slides=[slide(), slide(chapter="B"), slide()]),
            dict(manifest(), slides=[slide(), slide(chapter="FIRST STEPS")]),
            *(dict(manifest(), slides=[item]) for item in bad_slides),
        ]:
            with self.assertRaises(ValueError):
                render.load_tour(self.put(obj))

    def test_invalid_json_and_bom(self):
        for bad in [b'{"schema":1,"schema":1}', b"\xff\xfe", b"x" * (render.MAX_JSON + 1)]:
            self.source.write_bytes(bad)
            with self.assertRaises(ValueError):
                render.load_tour(self.source)
        self.source.write_text(json.dumps(manifest()), encoding="utf-8-sig")
        self.assertEqual(len(render.load_tour(self.source).slides), 3)

    def test_path_traversal_devices_and_alternate_streams(self):
        for name in [
            "/private.png", "X:/private.png", r"sub\image.png", "//server/share/file.png",
            "./file.png", "sub/../file.png", "../file.png", "sub//file.png", "~/.file.png",
            "%2e%2e/test.png", "a:secret.png", "NUL.png", "CoM1 .png", "LPT2/data.png",
            ".hidden.png", "bad./file.png", "x.svg", "x.png\0.png", "https://host/img.png",
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                png.image_parts(name)
        self.assertEqual(png.image_parts("Sub folder/Guest 02.PNG"), ("Sub folder", "Guest 02.PNG"))

    def test_links_cannot_escape_manifest_folder(self):
        other = self.base / "other"
        other.mkdir()
        (other / "file.png").write_bytes(picture())
        try:
            (self.folder / "alias").symlink_to(other, target_is_directory=True)
            (self.folder / "shortcut.png").symlink_to(other / "file.png")
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation unavailable")
        for name in ("alias/file.png", "shortcut.png"):
            with self.assertRaises(ValueError):
                render.load_tour(self.put(dict(manifest(), slides=[slide(image=name)])))

    @unittest.skipUnless(os.name == "nt", "Windows junctions only")
    def test_windows_junction_cannot_escape_manifest_folder(self):
        import _winapi

        other = self.base / "other"
        other.mkdir()
        (other / "file.png").write_bytes(picture())
        junction = self.folder / "redirect"
        _winapi.CreateJunction(str(other), str(junction))
        try:
            item = slide(image="redirect/file.png")
            with self.assertRaisesRegex(ValueError, "junction"):
                render.load_tour(self.put(dict(manifest(), slides=[item])))
        finally:
            junction.rmdir()

    def test_fail_closed_when_any_image_missing_or_invalid(self):
        self.image.unlink()
        self.assertEqual(self.command("--output", str(self.output)), 1)
        self.assertFalse(self.output.exists())
        self.image.write_bytes(b"<svg/>")
        self.assertEqual(self.command("--check"), 1)

    def test_aggregate_limits_apply_to_repeated_files(self):
        with mock.patch.object(png, "MAX_TOTAL", self.image.stat().st_size * 2):
            with self.assertRaises(ValueError):
                render.load_tour(self.source)
        with mock.patch.object(png, "MAX_TOTAL_PIXELS", 1000):
            with self.assertRaises(ValueError):
                render.load_tour(self.source)

    def test_png_metadata_removed_and_pixels_preserved(self):
        dirty = picture(extra=chunk(b"tEXt", b"Author\0fixture") + chunk(b"eXIf", b"fixture"))
        self.assertEqual(png.clean_png(dirty).data, picture())
        self.assertEqual(png.clean_png(picture(1, 1, interlace=1)).width, 1)

    def test_bad_crc_filters_deflate_dimensions_and_animation(self):
        for data in [
            picture()[:-1], picture() + b"extra", picture()[:-1] + b"\x00",
            picture(extra=chunk(b"acTL", b"\0" * 8)), picture(extra=chunk(b"FAKE")),
            picture(1, 1, raw=b"\x05abc"), picture(1, 1, data=b"invalid"),
            picture(1, 1, data=zlib.compress(b"\x00abc") + b"unused"),
            picture(1, 1, raw=b"\x00" * 65536), picture(8193, 1, raw=b""),
            picture(0, 0, raw=b""), picture(8192, 8192, raw=b""),
        ]:
            with self.assertRaises(ValueError):
                png.clean_png(data)

    def test_cli_check_no_overwrite_and_force(self):
        self.assertEqual(self.command("--check"), 0)
        self.assertFalse(self.output.exists())
        args = ["--output", str(self.output)]
        self.assertEqual(self.command(*args), 0)
        self.assertEqual(self.output.read_bytes(), self.page().encode("utf-8"))
        self.output.write_text("old", encoding="utf-8")
        self.assertEqual(self.command(*args), 1)
        self.assertEqual(self.output.read_text(), "old")
        self.assertEqual(self.command(*args, "--force"), 0)
        original = self.output.read_bytes()
        self.image.write_bytes(b"invalid")
        self.assertEqual(self.command(*args, "--force"), 1)
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(self.command("--output", str(self.source), "--force"), 1)


if __name__ == "__main__":
    unittest.main()
