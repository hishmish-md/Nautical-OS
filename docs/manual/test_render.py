"""Unit tests for the Nautical Owner Manual HTML renderer using synthetic tmp_path fixtures."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import tempfile
import unittest

MANUAL_DIR = Path(__file__).resolve().parent
if str(MANUAL_DIR) not in sys.path:
    sys.path.insert(0, str(MANUAL_DIR))

import collect
import render


def _make_synthetic_details(
    tmp_path: Path,
    overrides: dict[str, str] | None = None,
    images: tuple[str, ...] = ("sample-shot.png",),
) -> Path:
    """Create a synthetic Details/ directory with the full set of Markdown files."""
    details = tmp_path / "Details"
    overrides = overrides or {}

    for spec in render.CHAPTER_MANIFEST:
        target = details / spec.rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        default_md = (
            f"# {spec.label}\n\n"
            f"Overview text for {spec.label}.\n\n"
            f"## Setup\n\n"
            f"Run `echo ok`.\n\n"
            f"## Details\n\n"
            f"More notes.\n"
        )
        content = overrides.get(spec.rel_path, default_md)
        target.write_text(content, encoding="utf-8", newline="\n")

    if images:
        img_dir = details / "Guides" / "Images"
        img_dir.mkdir(parents=True, exist_ok=True)
        for name in images:
            (img_dir / name).write_bytes(b"\x89PNG\r\n\x1a\n")

    return details


class ManualTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp_path = Path(folder.name)

    def test_real_export_is_closed_and_repeat_safe(self) -> None:
        dest = self.tmp_path / "Details"
        collect.collect(dest, "f" * 40)
        self.assertEqual(
            {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
            set(collect.FILES.values()),
        )
        self.assertEqual(len(render.load_and_render_chapters(dest)), 23)
        gpu_guide = (dest / "Workspace/GPU Guide.md").read_text(encoding="utf8")
        self.assertIn("](../Guides/Console%20build.md)", gpu_guide)
        self.assertNotIn("%5C", gpu_guide)
        with self.assertRaises(FileExistsError):
            collect.collect(dest, "f" * 40)
        with self.assertRaises(ValueError):
            collect.localize("[outside](../../../private.md)", "docs/try.md", "f" * 40)

    def test_explicit_manifest_order_and_no_directory_walking(self) -> None:
        tmp_path = self.tmp_path
        details = _make_synthetic_details(tmp_path)
        # Extra unrelated Markdown files must be ignored completely.
        (details / "Guides" / "Secret extra.md").write_text("# Secret\n\nDo not include.\n", encoding="utf-8")
        (details / "Workspace" / "Notes.md").write_text("# Private notes\n", encoding="utf-8")

        chapters = render.load_and_render_chapters(details)

        assert len(chapters) == 23
        assert [c.spec.rel_path for c in chapters] == [s.rel_path for s in render.CHAPTER_MANIFEST]

        doc = render.render_html(chapters)
        assert "Secret extra" not in doc
        assert "Do not include." not in doc
        assert "Private notes" not in doc


    def test_missing_required_file_raises(self) -> None:
        tmp_path = self.tmp_path
        details = _make_synthetic_details(tmp_path)
        (details / "Guides" / "Rescue.md").unlink()

        with self.assertRaisesRegex(ValueError, "Required manual file not found"):
            render.load_and_render_chapters(details)


    def test_navigation_internal_links_percent_encoding_and_anchors(self) -> None:
        tmp_path = self.tmp_path
        details = _make_synthetic_details(
            tmp_path,
            overrides={
                "Guides/Release notes.md": (
                    "# Release Overview\n\n"
                    "See [first steps](First%20steps.md#first-login) and "
                    "[practice](../Workspace/Practice%20Guide.md#setup) and "
                    "[local section](#local-notes).\n\n"
                    "## Local notes\n\n"
                    "Short note.\n"
                ),
                "Guides/First steps.md": (
                    "# First steps\n\n"
                    "## First login\n\n"
                    "Back to [release](Release%20notes.md).\n"
                ),
            },
        )

        chapters = render.load_and_render_chapters(details)
        by_id = {c.spec.chapter_id: c for c in chapters}

        release_html = by_id["release-notes"].body_html
        assert 'href="#first-steps--first-login"' in release_html
        assert 'data-chapter="first-steps"' in release_html
        assert 'href="#practice-guide--setup"' in release_html
        assert 'data-chapter="practice-guide"' in release_html
        assert 'href="#release-notes--local-notes"' in release_html

        first_html = by_id["first-steps"].body_html
        assert 'href="#release-notes"' in first_html
        assert 'id="first-steps--first-login"' in first_html


    def test_disables_external_traversal_folder_and_unpopulated_links(self) -> None:
        tmp_path = self.tmp_path
        details = _make_synthetic_details(
            tmp_path,
            overrides={
                "Guides/Release notes.md": (
                    "# Safety checks\n\n"
                    "- [External site](https://example.com/page)\n"
                    "- [Script link](javascript:alert(1))\n"
                    "- [Parent source](../tools/verify_media.py)\n"
                    "- [Traversal](../../etc/passwd)\n"
                    "- [Folder link](../Workspace/)\n"
                    "- [Missing doc](Unknown.md)\n"
                    "- [Missing anchor](First%20steps.md#no-such-heading)\n"
                    "- [Empty href]()\n"
                    "- [Bare hash](#)\n"
                ),
            },
        )

        chapters = render.load_and_render_chapters(details)
        body = chapters[0].body_html

        assert "<a " not in body
        for label in (
            "External site",
            "Script link",
            "Parent source",
            "Traversal",
            "Folder link",
            "Missing doc",
            "Missing anchor",
            "Empty href",
            "Bare hash",
        ):
            assert label in body


    def test_raw_html_escaped_and_markdown_structures_rendered(self) -> None:
        tmp_path = self.tmp_path
        details = _make_synthetic_details(
            tmp_path,
            overrides={
                "Guides/Hardware.md": (
                    "# Hardware\n\n"
                    '<script>alert("xss")</script>\n\n'
                    '<img src="x" onerror="alert(1)">\n\n'
                    "Use `nautical-model status`.\n\n"
                    "```sh\n"
                    "echo '<safe>'\n"
                    "```\n\n"
                    "| Item | Value |\n"
                    "| --- | --- |\n"
                    "| Disk | 128 GiB |\n"
                ),
            },
        )

        chapters = render.load_and_render_chapters(details)
        body = {c.spec.chapter_id: c.body_html for c in chapters}["hardware"]

        assert "<script>" not in body
        assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in body
        assert 'onerror="alert(1)"' not in body
        assert "<code>nautical-model status</code>" in body
        assert "<pre><code" in body
        assert '<div class="table-wrap"><table>' in body
        assert "<td>128 GiB</td>" in body


    def test_images_only_allow_local_guides_images_png(self) -> None:
        tmp_path = self.tmp_path
        details = _make_synthetic_details(
            tmp_path,
            overrides={
                "Guides/First steps.md": (
                    "# First steps\n\n"
                    "![Valid relative](Images/sample-shot.png)\n\n"
                    "![Case normalized](images/sample-shot.png)\n\n"
                    "![Remote blocked](https://example.com/pic.png)\n\n"
                    "![Data blocked](data:image/png;base64,AAAA)\n\n"
                    "![Traversal blocked](../Images/sample-shot.png)\n\n"
                    "![Wrong ext blocked](Images/vector.svg)\n\n"
                    "![Missing png blocked](Images/missing.png)\n"
                ),
                "Workspace/Practice Guide.md": (
                    "# Practice guide\n\n"
                    "![From workspace](../Guides/Images/sample-shot.png)\n"
                ),
            },
            images=("sample-shot.png",),
        )
        (details / "Guides" / "Images" / "vector.svg").write_text("<svg></svg>", encoding="utf-8")

        chapters = render.load_and_render_chapters(details)
        by_id = {c.spec.chapter_id: c.body_html for c in chapters}

        first_html = by_id["first-steps"]
        img_srcs = re.findall(r'<img[^>]+src="([^"]+)"', first_html)
        assert img_srcs == ["Guides/Images/sample-shot.png", "Guides/Images/sample-shot.png"]
        assert "Remote blocked" in first_html
        assert "Data blocked" in first_html
        assert "Traversal blocked" in first_html
        assert "Wrong ext blocked" in first_html
        assert "Missing png blocked" in first_html

        practice_html = by_id["practice-guide"]
        assert 'src="Guides/Images/sample-shot.png"' in practice_html


    def test_output_html_csp_and_no_forbidden_apis(self) -> None:
        tmp_path = self.tmp_path
        details = _make_synthetic_details(tmp_path)
        output_file = tmp_path / "out" / "Owner manual.html"

        render.build_manual(details, output_file)
        html_text = output_file.read_text(encoding="utf-8")

        assert 'http-equiv="Content-Security-Policy"' in html_text
        assert "default-src 'none'; img-src 'self';" in html_text
        assert "<form" not in html_text.lower()
        for forbidden in (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "navigator.clipboard",
            "XMLHttpRequest",
            "fetch(",
            "innerHTML",
        ):
            assert forbidden not in html_text


if __name__ == "__main__":
    unittest.main()
