"""Offline unit tests for the native GTK4 + WebKitGTK 6.0 handbook viewer core
and updated nautical-handbook launcher.

Runs using Python 3 standard library only (no GTK/WebKit required).
Actual GTK4 / WebKitGTK 6.0 graphical verification is performed on Arch Linux.
"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

HANDBOOK_ROOT = Path(__file__).resolve().parent.parent
VIEWER_DIR = HANDBOOK_ROOT / "overlay" / "usr" / "lib" / "nautical-handbook"
VIEWER_BIN = VIEWER_DIR / "viewer"
SITE_DIR = HANDBOOK_ROOT / "overlay" / "usr" / "share" / "nautical" / "handbook"
LAUNCHER = HANDBOOK_ROOT / "overlay" / "usr" / "bin" / "nautical-handbook"

sys.path.insert(0, str(VIEWER_DIR))
import nautical_handbook_viewer as core  # noqa: E402


class TestViewerUriAndAssetSecurity(unittest.TestCase):
    def test_build_and_parse_valid_uris(self) -> None:
        self.assertEqual(
            core.build_handbook_uri("recipes", "recipe-loopback-demo"),
            "nautical-handbook://local/recipes.html#recipe-loopback-demo",
        )
        parsed = core.parse_handbook_uri(
            "nautical-handbook://local/assets/handbook.css"
        )
        self.assertEqual(parsed.rel_path, "assets/handbook.css")
        self.assertEqual(parsed.anchor, "")

        root_parsed = core.parse_handbook_uri("nautical-handbook://local/")
        self.assertEqual(root_parsed.rel_path, "index.html")

    def test_rejects_untrusted_schemes_and_hosts(self) -> None:
        bad_uris = [
            "https://example.com/index.html",
            "http://127.0.0.1:8787/index.html",
            "file:///etc/passwd",
            "file:///usr/share/nautical/handbook/index.html",
            "data:text/html,<h1>x</h1>",
            "javascript:alert(1)",
            "mailto:user@example.com",
            "ftp://example.com/index.html",
            "nautical-handbook://evil/index.html",
            "nautical-handbook://local/index.html?foo=bar",
            "nautical-handbook://local/../../etc/passwd",
            "nautical-handbook://local/%2e%2e/index.html",
            "nautical-handbook://local/assets\\handbook.css",
            "nautical-handbook://local/index.html\x00.css",
            "nautical-handbook://local/.hidden.html",
            "nautical-handbook://local/script.py",
            "nautical-handbook://local/archive.tar.gz",
            "nautical-handbook://local/a/b/c/d/e/f/g.html",
        ]
        for uri in bad_uris:
            with self.subTest(uri=uri):
                with self.assertRaises(core.AssetError):
                    core.parse_handbook_uri(uri)

    def test_loads_real_allowlisted_handbook_assets(self) -> None:
        cases = [
            ("nautical-handbook://local/index.html", "text/html; charset=utf-8"),
            ("nautical-handbook://local/recipes.html#recipe-loopback-demo", "text/html; charset=utf-8"),
            ("nautical-handbook://local/assets/handbook.css", "text/css; charset=utf-8"),
            ("nautical-handbook://local/assets/handbook.js", "application/javascript; charset=utf-8"),
            ("nautical-handbook://local/assets/nautical-star.svg", "image/svg+xml"),
            ("nautical-handbook://local/assets/search-index.json", "application/json; charset=utf-8"),
        ]
        for uri, expected_mime in cases:
            with self.subTest(uri=uri):
                data, mime = core.load_trusted_asset(uri, root=SITE_DIR)
                self.assertEqual(mime, expected_mime)
                self.assertGreater(len(data), 0)

    def test_rejects_oversized_asset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            big = root / "big.html"
            big.write_bytes(b"a" * (core.MAX_ASSET_BYTES + 16))
            with self.assertRaises(core.AssetError):
                core.load_trusted_asset("nautical-handbook://local/big.html", root=root)

    def test_rejects_symlink_in_path_via_lstat(self) -> None:
        real_lstat = os.lstat

        def fake_lstat(path: Path | str, *args, **kwargs):
            res = real_lstat(path, *args, **kwargs)
            if Path(path).name == "index.html":
                fake = list(res)
                fake[0] = stat.S_IFLNK | 0o777
                return os.stat_result(fake)
            return res

        with mock.patch("os.lstat", side_effect=fake_lstat):
            with self.assertRaises(core.AssetError):
                core.resolve_trusted_asset(
                    "nautical-handbook://local/index.html", root=SITE_DIR
                )

    def test_navigation_and_response_policy_guards(self) -> None:
        self.assertTrue(
            core.is_navigation_allowed(
                "nautical-handbook://local/recipes.html#recipe-hardware-check",
                root=SITE_DIR,
            )
        )
        self.assertFalse(
            core.is_navigation_allowed(
                "nautical-handbook://local/assets/handbook.js", root=SITE_DIR
            )
        )
        self.assertFalse(
            core.is_navigation_allowed("https://archlinux.org/", root=SITE_DIR)
        )
        self.assertFalse(
            core.is_navigation_allowed("file:///etc/passwd", root=SITE_DIR)
        )

        self.assertTrue(
            core.is_response_allowed(
                "nautical-handbook://local/assets/handbook.css",
                "text/css; charset=utf-8",
                root=SITE_DIR,
            )
        )
        self.assertFalse(
            core.is_response_allowed(
                "nautical-handbook://local/index.html",
                "application/octet-stream",
                root=SITE_DIR,
            )
        )
        self.assertFalse(
            core.is_response_allowed(
                "https://example.com/index.html",
                "text/html",
                root=SITE_DIR,
            )
        )

    def test_browser_handoff_resolves_only_verified_local_html(self) -> None:
        plain = core.resolve_browser_target(
            "nautical-handbook://local/hotkeys.html", root=SITE_DIR
        )
        self.assertEqual(Path(plain), SITE_DIR / "hotkeys.html")

        with_anchor = core.resolve_browser_target(
            "nautical-handbook://local/recipes.html#recipe-undo-safely",
            root=SITE_DIR,
        )
        self.assertTrue(with_anchor.startswith("file://"))
        self.assertTrue(with_anchor.endswith("recipes.html#recipe-undo-safely"))

        with self.assertRaises(core.AssetError):
            core.resolve_browser_target(
                "nautical-handbook://local/assets/handbook.js", root=SITE_DIR
            )
        with self.assertRaises(core.AssetError):
            core.resolve_browser_target("https://example.com/", root=SITE_DIR)

    def test_theme_reader_and_zoom_clamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            self.assertEqual(core.read_nautical_theme(cfg), "light")
            nautical_dir = cfg / "nautical"
            nautical_dir.mkdir()
            (nautical_dir / "theme.toml").write_text(
                'active = "twilight"\n', encoding="utf-8"
            )
            self.assertEqual(core.read_nautical_theme(cfg), "twilight")
            (nautical_dir / "theme.toml").write_text(
                'active = "unknown"\n', encoding="utf-8"
            )
            self.assertEqual(core.read_nautical_theme(cfg), "light")

        self.assertEqual(core.clamp_zoom(0.1), 0.5)
        self.assertEqual(core.clamp_zoom(1.15), 1.15)
        self.assertEqual(core.clamp_zoom(9.0), 2.5)


class TestViewerAndLauncherContracts(unittest.TestCase):
    def test_viewer_executable_security_and_shortcut_contract(self) -> None:
        self.assertTrue(VIEWER_BIN.is_file())
        raw = VIEWER_BIN.read_bytes()
        self.assertNotIn(b"\r", raw, "viewer must use LF line endings")
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/python3 -IB\n"))
        for expected in (
            'gi.require_version("Gtk", "4.0")',
            'gi.require_version("WebKit", "6.0")',
            "WebKit.NetworkSession.new_ephemeral()",
            "download-started",
            "register_uri_scheme",
            "permission-request",
            "decide-policy",
            "set_allow_file_access_from_file_urls(False)",
            "set_enable_media_stream(False)",
            "set_enable_webrtc(False)",
            "Open in Browser",
            "Gdk.KEY_w",
            "Gdk.KEY_Left",
            "Gdk.KEY_Right",
            "Gdk.KEY_plus",
            "Gdk.KEY_minus",
            "Gdk.KEY_0",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("set_sandbox_enabled(False)", text)

    def test_launcher_prefers_viewer_and_preserves_browser_override(self) -> None:
        raw = LAUNCHER.read_bytes()
        self.assertNotIn(b"\r", raw, "nautical-handbook launcher must use LF line endings")
        text = raw.decode("utf-8")
        for expected in (
            "/usr/lib/nautical-handbook/viewer",
            "--browser",
            "--print-path",
            "--print-uri",
            "--hotkeys",
            "xdg-open",
        ):
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
