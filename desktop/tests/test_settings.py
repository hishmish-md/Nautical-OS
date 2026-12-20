"""Offline control center tests. All preferences and command results are fixtures."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / "overlay/usr/share/nautical/lib"
spec = importlib.util.spec_from_file_location("nautical_control_test", LIB / "settings_backend.py")
assert spec and spec.loader
settings = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = settings
spec.loader.exec_module(settings)


class SettingsTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.config = Path(root.name)
        self.path = settings.desktop_settings_path(self.config)
        self.path.parent.mkdir()
        self.enterContext(patch.object(settings, "xdg_config_home", return_value=self.config))

    def test_safe_preference_update(self):
        self.path.write_text(
            '# first line\n[visual] # style\nanimations = true  # speed\n'
            'untouched = "mine"\n[other] # other\nanimations = false\n',
            encoding="utf-8",
        )
        settings.save_clipboard_settings(settings.ClipboardSettings(True, "persistent", True))
        settings.save_visual_settings(settings.VisualSettings(False, True, True))
        content = self.path.read_text(encoding="utf-8")
        self.assertIn("# first line", content)
        self.assertIn("animations = false  # speed", content)
        self.assertIn("[other] # other", content)
        self.assertEqual(tomllib.loads(content)["other"], {"animations": False})
        self.assertEqual(tomllib.loads(content)["visual"]["untouched"], "mine")
        self.assertEqual(settings.load_clipboard_settings(), settings.ClipboardSettings(True, "persistent", True))
        self.assertEqual(settings.load_visual_settings(), settings.VisualSettings(False, True, True))

    def test_failed_write_preserves_contents(self):
        self.path.write_text("[visual]\nanimations = true\n", encoding="utf-8")
        original = self.path.read_bytes()
        with patch.object(settings.os, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                settings.save_clipboard_settings(settings.ClipboardSettings(True))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.path.write_text("[invalid", encoding="utf-8")
        with self.assertRaises(ValueError):
            settings.save_visual_settings(settings.VisualSettings())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "[invalid")

    def test_recording_needs_an_explicit_boolean(self):
        self.path.write_text('[clipboard]\nenabled="false"\nmode="bogus"\nrecord_images=1\n', encoding="utf-8")
        self.assertEqual(settings.load_clipboard_settings(), settings.ClipboardSettings())

    def test_unavailable_recording_is_never_started(self):
        with patch.object(settings, "find_executable", return_value="/fake"), \
             patch.object(settings, "session_name", return_value="x11"), \
             patch.object(settings, "run_clipboard_service") as helper:
            ok, message = settings.configure_clipboard(settings.ClipboardSettings(True))
            self.assertFalse(ok)
            self.assertIn("Hyprland", message)
            helper.assert_not_called()
            self.assertFalse(self.path.exists())

    def test_watcher_count_and_off_on_start_failure(self):
        with patch.object(settings, "clipboard_unavailable", return_value=""), \
             patch.object(settings, "run_clipboard_service", return_value=True) as helper, \
             patch.object(settings.time, "sleep"), \
             patch.object(settings, "clipboard_watchers", side_effect=[2, 1, 0]):
            prefs = settings.ClipboardSettings(True, "session", True)
            self.assertTrue(settings.configure_clipboard(prefs)[0])
            self.assertEqual(settings.load_clipboard_settings(), prefs)
            self.assertFalse(settings.configure_clipboard(prefs)[0])
            self.assertFalse(settings.load_clipboard_settings().enabled)
            helper.assert_called_with("stop")

    def test_helper_timeout_and_malformed_status(self):
        with patch.object(settings, "find_executable", return_value="/fake"), \
             patch.object(settings.subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 1)):
            self.assertFalse(settings.apply_theme_command("twilight"))
            self.assertFalse(settings.run_clipboard_service("clear"))
            self.assertIsNone(settings.clipboard_watchers())
        for data in (b"not json", b"{}", b'{"running_pids":["named"]}', b'{"running_pids":[0]}'):
            with patch.object(settings, "_helper", return_value=data):
                self.assertIsNone(settings.clipboard_watchers())

    @unittest.skipUnless(os.name == "posix", "The service uses Linux runtime paths")
    def test_clear_verifies_both_stores_without_reading_them(self):
        session, state = self.config / "runtime", self.config / "state"
        db = state / "nautical/cliphist/db"
        db.parent.mkdir(parents=True)
        db.touch()
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(session), "XDG_STATE_HOME": str(state)}), \
             patch.object(settings, "run_clipboard_service", return_value=True):
            self.assertFalse(settings.clear_history())
            db.unlink()
            self.assertTrue(settings.clear_history())

    def test_session_appropriate_launchers(self):
        def available(name, _path=None):
            return "/usr/bin/" + name

        with patch.object(settings, "find_executable", side_effect=available):
            x11 = {v.key: v.command for v in settings.discover_tools(session_type="x11")}
            wayland = {v.key: v.command for v in settings.discover_tools(session_type="wayland")}
        self.assertEqual(x11["displays"], ("/usr/bin/arandr",))
        self.assertEqual(wayland["displays"], ("/usr/bin/nwg-displays",))
        self.assertEqual(x11["wifi"], ("/usr/bin/xterm", "-e", "/usr/bin/nmtui"))
        self.assertEqual(wayland["wifi"], ("/usr/bin/kitty", "/usr/bin/nmtui"))
        self.assertEqual(x11["recovery"], ("/usr/bin/nautical-recovery", "--gui"))
        self.assertEqual(wayland["models"], ("/usr/bin/nautical-ui", "--models"))
        self.assertEqual(wayland["host"], ("/usr/bin/nautical-host",))

    def test_optional_software_absent(self):
        def minimal(name, _path=None):
            if name in ("arandr", "nautical-fallback-diagnostics"):
                return "/usr/bin/" + name
            return None

        with patch.object(settings, "find_executable", side_effect=minimal):
            tools = {t.key: t for t in settings.discover_tools(session_type="wayland")}
        self.assertFalse(tools["displays"].available)
        self.assertFalse(tools["assistant"].available)
        self.assertFalse(tools["host"].available)
        self.assertEqual(tools["diagnostics"].command, ("/usr/bin/nautical-fallback-diagnostics",))
        self.assertTrue(all(bool(t.command) == t.available for t in tools.values()))

    def test_openbox_keys_and_invalid_shortcuts(self):
        with patch.object(settings, "session_name", return_value="x11"):
            keys = [v["keys"] for v in settings.session_shortcuts()]
        self.assertIn("Super + 1..4", keys)
        self.assertNotIn("Super + 1..9", keys)
        self.assertIn("Ctrl + Alt + T", keys)
        self.assertIn("Super + V", keys)
        source = self.config / "shortcuts.toml"
        source.write_text("shortcut = 5\n", encoding="utf-8")
        self.assertEqual(settings.load_shortcuts(source), [])

    def test_blur_strength_and_schedule_preserve_unknown_fields(self):
        self.path.write_text(
            '# user header\n[visual]\nanimations = true\nblur_strength = "balanced"  # mine\n'
            'custom_visual = 42\n[theme_schedule]\ncustom_note = "keep"\n[extra]\nflag = true\n',
            encoding="utf-8",
        )
        settings.save_visual_settings(settings.VisualSettings(True, True, False, "frosted"))
        settings.save_theme_schedule_settings(settings.ThemeScheduleSettings(True, "06:30", "18:45"))
        content = self.path.read_text(encoding="utf-8")
        parsed = tomllib.loads(content)
        self.assertIn("# user header", content)
        self.assertIn('blur_strength = "frosted"  # mine', content)
        self.assertEqual(parsed["visual"]["custom_visual"], 42)
        self.assertEqual(parsed["theme_schedule"]["custom_note"], "keep")
        self.assertEqual(parsed["extra"], {"flag": True})
        self.assertEqual(settings.load_visual_settings(), settings.VisualSettings(True, True, False, "frosted"))
        self.assertEqual(settings.load_theme_schedule_settings(), settings.ThemeScheduleSettings(True, "06:30", "18:45"))

    def test_schedule_validation_explicit_bool_and_rollback(self):
        # Non-boolean enabled and equal/malformed times fall back safely
        self.path.write_text(
            '[visual]\nblur_strength = "ultra"\n'
            '[theme_schedule]\nenabled = "true"\nlight_time = "09:00"\ntwilight_time = "09:00"\n',
            encoding="utf-8",
        )
        self.assertEqual(settings.load_visual_settings().blur_strength, "balanced")
        self.assertEqual(settings.load_theme_schedule_settings(), settings.ThemeScheduleSettings(False, "07:00", "19:00"))

        # Equal or invalid times are rejected without overwriting settings
        before = self.path.read_text(encoding="utf-8")
        ok, msg = settings.configure_theme_schedule(settings.ThemeScheduleSettings(True, "08:00", "08:00"))
        self.assertFalse(ok)
        self.assertIn("different", msg)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

        # Missing helper refuses to enable schedule
        with patch.object(settings, "find_executable", return_value=None):
            ok, msg = settings.configure_theme_schedule(settings.ThemeScheduleSettings(True, "07:00", "19:00"))
            self.assertFalse(ok)
            self.assertIn("unavailable", msg)

        # Failed sync rolls enabled back to False while keeping chosen times
        with patch.object(settings, "find_executable", return_value="/usr/bin/nautical-theme-schedule"), \
             patch.object(settings, "run_theme_schedule", return_value=False):
            ok, _ = settings.configure_theme_schedule(settings.ThemeScheduleSettings(True, "06:45", "19:15"))
            self.assertFalse(ok)
            self.assertEqual(settings.load_theme_schedule_settings(), settings.ThemeScheduleSettings(False, "06:45", "19:15"))

        # Successful enable and disable
        with patch.object(settings, "find_executable", return_value="/usr/bin/nautical-theme-schedule"), \
             patch.object(settings, "run_theme_schedule", return_value=True) as helper:
            ok, msg = settings.configure_theme_schedule(settings.ThemeScheduleSettings(True, "06:45", "19:15"))
            self.assertTrue(ok)
            self.assertIn("06:45", msg)
            helper.assert_called_with("sync", "--apply-now")
            ok_off, _ = settings.configure_theme_schedule(settings.ThemeScheduleSettings(False, "06:45", "19:15"))
            self.assertTrue(ok_off)
            helper.assert_called_with("stop")

    def test_input_middle_button_scroll_round_trip(self):
        self.assertEqual(settings.load_input_settings(), settings.InputSettings(False))
        settings.save_input_settings(settings.InputSettings(True))
        self.assertEqual(settings.load_input_settings(), settings.InputSettings(True))
        settings.save_input_settings(settings.InputSettings(False))
        self.assertEqual(settings.load_input_settings(), settings.InputSettings(False))

    def test_input_save_and_refresh_failures_are_distinct(self):
        with patch.object(settings, "apply_theme_command", return_value=False) as refresh:
            ok, message = settings.configure_input(settings.InputSettings(True))
            self.assertFalse(ok)
            self.assertIn("refresh failed", message)
            self.assertTrue(settings.load_input_settings().middle_button_scroll)
            refresh.assert_called_once_with("apply")
        with patch.object(settings, "apply_theme_command") as refresh, \
                patch.object(settings.os, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                settings.configure_input(settings.InputSettings(False))
            refresh.assert_not_called()
            self.assertTrue(settings.load_input_settings().middle_button_scroll)


if __name__ == "__main__":
    unittest.main()
