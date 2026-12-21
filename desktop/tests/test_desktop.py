"""Portable offline validation suite for the Nautical OS Hyprland 0.57.2+ desktop layer."""

from __future__ import annotations

import configparser
import importlib.machinery
import importlib.util
import json
import os
import py_compile
import re
import signal
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OVERLAY = ROOT / "overlay"
THEMES_DIR = OVERLAY / "usr" / "share" / "nautical" / "themes"
BIN_DIR = OVERLAY / "usr" / "bin"
LIB_DIR = OVERLAY / "usr" / "share" / "nautical" / "lib"
SKEL_CFG = OVERLAY / "etc" / "skel" / ".config"


def load_python_module_from_path(name: str, path: Path):
    prev_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader = importlib.machinery.SourceFileLoader(name, str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = prev_bytecode


def check_balanced_braces(text: str, *, lua=False) -> bool:
    depth = 0
    in_string = False
    quote_char = ""
    escaped = False
    line_comment = False
    for index, ch in enumerate(text):
        if line_comment:
            line_comment = ch != "\n"
            continue
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote_char:
                in_string = False
            continue
        if lua and text.startswith("--", index):
            line_comment = True
            continue
        if ch in ('"', "'"):
            in_string = True
            quote_char = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


class TestNauticalDesktop(unittest.TestCase):
    def test_required_top_level_files_exist(self) -> None:
        self.assertTrue((ROOT / "README.md").is_file())
        self.assertTrue((ROOT / "packages.txt").is_file())
        self.assertTrue(OVERLAY.is_dir())

    BINARY_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".ico", ".gif"}

    def test_all_files_use_unix_lf_line_endings(self) -> None:
        offenders: list[str] = []
        for path in ROOT.rglob("*"):
            if (
                not path.is_file()
                or "__pycache__" in path.parts
                or path.suffix.lower() in self.BINARY_IMAGE_EXTS
            ):
                continue
            data = path.read_bytes()
            if b"\r\n" in data or b"\r" in data:
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"Non-LF line endings found in: {offenders}")

    def test_packages_txt_format(self) -> None:
        lines = (ROOT / "packages.txt").read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(lines), 50)
        seen: set[str] = set()
        pkg_re = re.compile(r"^[a-z0-9][a-z0-9@._+-]*$")
        for line in lines:
            self.assertRegex(line, pkg_re, f"Invalid Arch package name line: {line!r}")
            self.assertNotIn(line, seen, f"Duplicate package in packages.txt: {line}")
            seen.add(line)
        self.assertNotIn("weston", seen)
        self.assertNotIn("dunst", seen)

    def test_no_installer_shortcut_or_duplicate_assistant_launcher(self) -> None:
        apps_dir = OVERLAY / "usr" / "share" / "applications"
        self.assertFalse((apps_dir / "nautical-install.desktop").exists())
        self.assertFalse((apps_dir / "nautical-ui.desktop").exists())

        waybar_cfg = (SKEL_CFG / "waybar" / "config.jsonc").read_text(encoding="utf-8")
        self.assertNotIn("nautical-install", waybar_cfg)
        session_init = (BIN_DIR / "nautical-session-init").read_text(encoding="utf-8")
        self.assertNotIn("nautical-install", session_init)

    def test_portal_identity_follows_the_selected_session(self) -> None:
        common = (SKEL_CFG / "environment.d" / "10-nautical.conf").read_text(encoding="utf-8")
        x11 = (BIN_DIR / "nautical-openbox-session").read_text(encoding="utf-8")
        wayland = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "XDG_SESSION_DESKTOP"):
            self.assertNotRegex(common, rf"(?m)^{key}=")
            self.assertIn(f"export {key}=", x11)
            self.assertIn(f'hl.env("{key}",', wayland)
            for session in (x11, wayland):
                self.assertRegex(session, rf"dbus-update-activation-environment --systemd .*\b{key}\b")
                self.assertRegex(session, rf"systemctl --user import-environment .*\b{key}\b")
        self.assertLess(x11.index("dbus-update-activation-environment"), x11.index("nautical-session-init"))
        self.assertIn('export XDG_CURRENT_DESKTOP="Openbox"', x11)
        self.assertIn('hl.env("XDG_CURRENT_DESKTOP", "Hyprland")', wayland)

    def test_fallback_choice_is_limited_to_the_current_login(self) -> None:
        conf = configparser.ConfigParser(interpolation=None)
        self.assertTrue(conf.read(OVERLAY / "etc/sddm.conf.d/10-nautical.conf", encoding="utf-8"))
        self.assertFalse(conf.getboolean("Users", "RememberLastSession"))
        seed = ROOT.parent / "packaging/identity/usr/lib/nautical/select-session"
        self.assertIn("/usr/share/wayland-sessions/hyprland.desktop", seed.read_text(encoding="utf-8"))
        theme = OVERLAY / "usr/share/sddm/themes/nautical/theme.conf"
        self.assertIn("DefaultSession=hyprland", theme.read_text(encoding="utf-8").splitlines())

    def test_close_shortcut_allows_unsaved_work_confirmation(self) -> None:
        lua = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        self.assertIn('hl.bind(mod .. " + C", hl.dsp.window.close())', lua)
        self.assertNotIn('hl.dsp.window.kill()', lua)
        kitty = (SKEL_CFG / "kitty" / "kitty.conf").read_text(encoding="utf-8")
        self.assertIn("confirm_os_window_close -1", kitty.splitlines())

    def test_keyboard_pair_and_switch_are_kept_across_sessions(self) -> None:
        wayland = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        for field in ("layout", "variant", "options"):
            self.assertIn(f"kb_{field} = keyboard.{field} or ", wayland)
        # SDDM and Openbox share the Xorg layout configured by Calamares.
        for script in (SKEL_CFG / "openbox/autostart", BIN_DIR / "nautical-openbox-session"):
            self.assertNotIn("setxkbmap", script.read_text(encoding="utf-8"))

    def test_hyprland_057_parser_fixes_preserved(self) -> None:
        lua_text = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        theme_lua = (SKEL_CFG / "nautical" / "generated" / "hypr-theme.lua").read_text(encoding="utf-8")

        # Preserve all 4 verified Hyprland 0.57.2 parser fixes
        self.assertIn("tap_to_click = true", lua_text)
        self.assertNotIn('["tap-to-click"]', lua_text)
        self.assertNotRegex(lua_text, r"(?m)^\s*vfr\s*=")
        self.assertNotRegex(lua_text, r"(?m)^\s*pseudotile\s*=")
        self.assertIn('border_active = { colors = {"rgba(3b82f6eb)", "rgba(8ec5ffd9)"}, angle = 45 }', lua_text)
        self.assertIn('border_active = { colors = {"rgba(3b82f6eb)", "rgba(8ec5ffd9)"}, angle = 45 }', theme_lua)
        self.assertIn("local GAPS_IN = 8", lua_text)
        self.assertIn("local GAPS_OUT = 10", lua_text)
        self.assertIn("local ROUNDING = 10", lua_text)

        # No legacy hyprlang syntax
        self.assertNotIn("windowrulev2", lua_text)
        self.assertNotIn("layerrule =", lua_text)
        self.assertNotIn("class:", lua_text)

        # Installer locale & keyboard choices
        self.assertNotIn('hl.env("LANG"', lua_text)
        self.assertIn('pcall(dofile, "/etc/nautical/keyboard.lua")', lua_text)
        self.assertIn('keyboard = { layout = "us", variant = "" }', lua_text)

        # Privacy-first clipboard: no unconditional wl-paste watcher
        self.assertNotIn("wl-paste --type text --watch cliphist store", lua_text)
        self.assertNotIn("wl-paste --type image --watch cliphist store", lua_text)
        self.assertIn("nautical-clipboard-service sync", lua_text)

        # Welcome once & layer blur respects theme.blur_enabled
        self.assertIn("nautical-launch-ui --welcome-once", lua_text)
        self.assertIn("blur = theme.blur_enabled", lua_text)
        self.assertTrue(check_balanced_braces(lua_text, lua=True))

    def test_lock_layout_and_power_actions_use_hyprland_lua(self) -> None:
        hypr = SKEL_CFG / "hypr"
        lock = (hypr / "hyprlock.conf").read_text(encoding="utf-8")
        self.assertIn("$LAYOUT", lock)
        self.assertIn("text = $TIME", lock)
        actions = (hypr / "hypridle.conf").read_text(encoding="utf-8")
        on = """hyprctl dispatch 'hl.dsp.dpms({action = "on"})'"""
        off = """hyprctl dispatch 'hl.dsp.dpms({action = "off"})'"""
        for event, state in [("lock", "true"), ("unlock", "false")]:
            self.assertIn(f"on_{event}_cmd = sh /usr/share/nautical/lib/lock-hint.sh {state}", actions)
        self.assertIn("SetLockedHint", (LIB_DIR / "lock-hint.sh").read_text(encoding="utf-8"))
        for name, dispatcher in [("on-resume", on), ("after_sleep_cmd", on), ("on-timeout", off)]:
            self.assertIn(f"{name} = {dispatcher}", actions)
        power = (BIN_DIR / "nautical-power-menu").read_text(encoding="utf-8")
        self.assertIn("exec hyprctl dispatch 'hl.dsp.exit()'", power)
        for name in ("nautical-clipboard", "nautical-power-menu", "nautical-shortcuts"):
            self.assertIn("--placeholder=", (BIN_DIR / name).read_text(encoding="utf-8"))

    def test_only_supported_external_usb_filesystems_automount(self) -> None:
        media = OVERLAY / "usr/share/nautical/usb-media.json"
        allow, fallback = json.loads(media.read_text())["device_config"]
        self.assertEqual(fallback, {"automount": False})
        for flag in ("is_filesystem", "is_external", "automount"):
            self.assertIs(allow[flag], True)
        for flag in ("is_crypto", "is_loop", "is_ignored", "is_luks_cleartext"):
            self.assertIs(allow[flag], False)
        self.assertTrue(all("usb-" in link for link in allow["symlinks"]))
        self.assertEqual(set(allow["id_type"]), {"vfat", "exfat", "ntfs", "ext4"})
        unit = "nautical-usb-media.service"
        service = (OVERLAY / "usr/lib/systemd/user" / unit).read_text()
        self.assertIn("ConditionPathExists=!/run/archiso", service)
        self.assertIn("ConditionKernelCommandLine=!nautical.snapshot=1", service)
        for switch in ("--no-password-prompt", "--no-file-manager", "--config=/usr/share/nautical/usb-media.json"):
            self.assertIn(switch, service)
        self.assertIn(unit, (BIN_DIR / "nautical-session-init").read_text())

    def test_terminal_idle_and_remote_control_defaults(self) -> None:
        config = (SKEL_CFG / "kitty" / "kitty.conf").read_text(encoding="utf-8")
        options = dict(line.strip().split(maxsplit=1) for line in config.splitlines()
                       if line.strip() and not line.lstrip().startswith("#"))
        self.assertEqual(options["cursor_blink_interval"], "0")
        self.assertEqual(options["allow_remote_control"], "no")

    def test_privacy_first_clipboard_service_and_picker(self) -> None:
        clip_mod = load_python_module_from_path("nautical_clip_svc", BIN_DIR / "nautical-clipboard-service")
        backend = load_python_module_from_path("nautical_settings_backend_clip", LIB_DIR / "settings_backend.py")

        # No killall or wildcard kills anywhere in clipboard scripts
        for script_name in ("nautical-clipboard-service", "nautical-clipboard"):
            text = (BIN_DIR / script_name).read_text(encoding="utf-8")
            self.assertNotIn("killall", text)
            self.assertNotIn("pkill", text)

        # Default config has clipboard history OFF
        skel_clip = clip_mod.load_clipboard_config(SKEL_CFG)
        self.assertFalse(skel_clip["enabled"])
        self.assertEqual(skel_clip["mode"], "session")
        self.assertFalse(skel_clip["record_images"])

        # Picker offers Nautical Settings when off
        picker_text = (BIN_DIR / "nautical-clipboard").read_text(encoding="utf-8")
        self.assertIn("nautical-settings --page privacy", picker_text)
        self.assertIn("-db-path", picker_text)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            state = root / "state"
            runtime = root / "runtime"
            fake_user_cache_db = root / "cache" / "cliphist" / "db"
            fake_user_cache_db.parent.mkdir(parents=True, exist_ok=True)
            fake_user_cache_db.write_bytes(b"existing-user-history")

            prev_rt = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = str(runtime)
            try:
                # Session DB path must reside under XDG_RUNTIME_DIR
                session_db = clip_mod.resolve_db_path("session", state_dir=state)
                self.assertTrue(str(session_db).startswith(str(runtime)))

                # Save opt-in clipboard settings without clobbering [visual]
                backend.save_visual_settings(
                    backend.VisualSettings(animations=False, transparency=True, reduced_motion=True),
                    config_dir=cfg,
                )
                backend.save_clipboard_settings(
                    backend.ClipboardSettings(enabled=True, mode="session", record_images=False),
                    config_dir=cfg,
                )
                self.assertEqual(backend.load_visual_settings(cfg).animations, False)
                loaded_clip = backend.load_clipboard_settings(cfg)
                self.assertTrue(loaded_clip.enabled)
                self.assertEqual(loaded_clip.mode, "session")
                self.assertFalse(loaded_clip.record_images)

                # Create fake managed DB and clear it; existing user ~/.cache/cliphist/db must be untouched
                clip_mod.ensure_private_dir(session_db.parent)
                session_db.write_bytes(b"nautical-session-history")
                cleared = clip_mod.clear_managed_history(state_dir=state)
                self.assertIn(str(session_db), cleared)
                self.assertFalse(session_db.exists())
                self.assertTrue(fake_user_cache_db.is_file())
                self.assertEqual(fake_user_cache_db.read_bytes(), b"existing-user-history")
            finally:
                if prev_rt is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = prev_rt

    def test_waybar_status_and_workspace_controls(self) -> None:
        wb = json.loads((SKEL_CFG / "waybar" / "config.jsonc").read_text(encoding="utf-8"))
        left = wb["modules-left"]
        right = wb["modules-right"]
        self.assertIn("hyprland/workspaces", left)
        self.assertIn("custom/terminal", left)
        self.assertIn("custom/files", left)
        self.assertIn("custom/settings", left)
        self.assertIn("network", right)
        self.assertIn("custom/metrics", right)
        self.assertIn("custom/voice", right)
        self.assertEqual(wb["margin-top"], 0)
        self.assertEqual(wb["margin-left"], 0)
        self.assertEqual(wb["margin-right"], 0)
        self.assertEqual(wb["hyprland/workspaces"]["persistent-workspaces"]["*"], [1, 2, 3])
        self.assertEqual(wb["custom/settings"]["on-click"], "nautical-settings")
        self.assertEqual(wb["custom/files"]["on-click"], "thunar")
        self.assertEqual(wb["custom/terminal"]["on-click"], "kitty")
        self.assertEqual(wb["network"]["on-click"], "nm-connection-editor")
        # Streaming metrics, signal-only theme and immediate mic key feedback.
        self.assertEqual(wb["custom/metrics"]["exec"], "nautical-bar-metrics --watch")
        self.assertNotIn("interval", wb["custom/metrics"])
        self.assertEqual(wb["custom/metrics"]["restart-interval"], 2)
        self.assertEqual(wb["custom/theme"].get("signal"), 8)
        self.assertNotIn("interval", wb["custom/theme"])
        self.assertEqual(wb["custom/voice"].get("signal"), 9)
        # Headset hotplug and mixer changes do not emit our Waybar signal.
        self.assertEqual(wb["custom/voice"].get("interval"), 10)

    def test_hyprland_selects_a_single_vm_compatible_authentication_agent(self) -> None:
        config = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        self.assertIn(
            "if systemd-detect-virt --vm --quiet; then systemctl --user start --no-block "
            "nautical-vm-polkit.service; else systemctl --user start --no-block hyprpolkitagent.service; fi",
            config,
        )
        unit = OVERLAY / "usr/lib/systemd/user/nautical-vm-polkit.service"
        service = unit.read_text(encoding="utf-8")
        self.assertIn("ExecStart=/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1", service)
        self.assertIn("PartOf=graphical-session.target", service)
        self.assertNotIn("WantedBy=", service)
        self.assertIn("polkit-gnome", (ROOT / "packages.txt").read_text(encoding="utf-8").splitlines())

    def test_single_notification_daemon_and_nvidia_vaapi_firefox_defaults(self) -> None:
        pkgs = (ROOT / "packages.txt").read_text(encoding="utf-8").splitlines()
        self.assertNotIn("dunst", pkgs)
        self.assertIn("swaync", pkgs)
        self.assertFalse((SKEL_CFG / "dunst" / "dunstrc").exists())

        lua_text = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        self.assertIn("systemctl --user start --no-block swaync.service", lua_text)
        self.assertNotIn("|| swaync", lua_text)
        self.assertNotIn('hl.exec_cmd("swaync")', lua_text)
        self.assertLess(
            lua_text.index("systemctl --user import-environment"),
            lua_text.index("systemctl --user start --no-block swaync.service"),
        )
        self.assertIn('parts[2] == "disable"', lua_text)
        self.assertIn('key == "transform"', lua_text)
        self.assertIn('match = { class = "^nwg-displays$" }', lua_text)
        self.assertIn('LIBVA_DRIVER_NAME', lua_text)
        self.assertIn('NVD_BACKEND', lua_text)
        self.assertIn('MOZ_DISABLE_RDD_SANDBOX', lua_text)

        policies = json.loads((OVERLAY / "etc" / "firefox" / "policies" / "policies.json").read_text(encoding="utf-8"))
        self.assertEqual(policies["policies"]["OverrideFirstRunPage"], "")
        self.assertTrue(policies["policies"]["DisableTelemetry"])
        self.assertTrue(policies["policies"]["DisableFirefoxStudies"])
        prefs = policies["policies"]["Preferences"]
        self.assertTrue(prefs["media.ffmpeg.vaapi.enabled"]["Value"])
        self.assertTrue(prefs["media.rdd-ffmpeg.enabled"]["Value"])
        self.assertTrue(prefs["media.hardware-video-decoding.force-enabled"]["Value"])
        self.assertIn("nautical.snapshot=1", lua_text)
        self.assertIn("disable-nvidia-vaapi", lua_text)
        self.assertTrue(prefs["widget.dmabuf.force-enabled"]["Value"])
        self.assertTrue(prefs["general.autoScroll"]["Value"])

        # BUG-06: Fuzzel must use match-mode=fuzzy, never invalid fuzzy=yes
        fuzzel_ini = (SKEL_CFG / "fuzzel" / "fuzzel.ini").read_text(encoding="utf-8")
        self.assertNotRegex(fuzzel_ini, r"(?m)^fuzzy\s*=")
        self.assertIn("match-mode=fuzzy", fuzzel_ini)

        # BUG-03: Hyprland split user-writable override templates exist
        self.assertTrue((SKEL_CFG / "hypr" / "monitors.lua").is_file())
        self.assertTrue((SKEL_CFG / "hypr" / "user.lua").is_file())
        session_init = (BIN_DIR / "nautical-session-init").read_text(encoding="utf-8")
        self.assertIn("chmod u+w", session_init)

        # POLISH-03 / POLISH-08: monitors.lua + monitors.conf bridge, user.lua, middle-button scroll
        self.assertIn("monitors.lua", lua_text)
        self.assertIn("monitors.conf", lua_text)
        self.assertIn('pcall(dofile, xdg_config .. "/hypr/user.lua")', lua_text)
        self.assertIn('scroll_method = theme.middle_button_scroll and "on_button_down" or nil', lua_text)
        self.assertIn("scroll_button = theme.middle_button_scroll and 274 or nil", lua_text)

    def test_snipping_shortcut_keeps_print_modes_and_sidebar(self) -> None:
        config = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        bindings = config.replace('mod .. " + ', '"SUPER + ').splitlines()
        for keys, command in (
            ("SUPER + SHIFT + S", "nautical-screenshot region"),
            ("Print", "nautical-screenshot region"),
            ("SHIFT + Print", "nautical-screenshot screen"),
            ("SUPER + Print", "nautical-screenshot window"),
            ("SUPER + S", "nautical-launch-ui --sidebar"),
        ):
            matches = [line for line in bindings if line.startswith(f'hl.bind("{keys}",')]
            self.assertEqual(matches, [f'hl.bind("{keys}", hl.dsp.exec_cmd("{command}"))'])

    @unittest.skipUnless(sys.platform == "linux", "Linux Waybar socket")
    def test_metrics_share_and_takeover(self) -> None:
        import select

        def read_line(proc):
            self.assertTrue(select.select([proc.stdout], [], [], 6)[0], "timed out waiting for metrics")
            return json.loads(proc.stdout.readline())

        with tempfile.TemporaryDirectory() as tmp:
            def spawn():
                return subprocess.Popen(
                    [sys.executable, "-IB", str(BIN_DIR / "nautical-bar-metrics"), "--watch"],
                    stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                    env={**os.environ, "XDG_RUNTIME_DIR": tmp})

            with spawn() as first:
                try:
                    self.assertIn("text", read_line(first))
                    with spawn() as second:
                        try:
                            self.assertEqual(read_line(first), read_line(second))
                            self.assertEqual(Path(f"/proc/{second.pid}/comm").read_text().strip(), "cat")
                            first.terminate()
                            first.wait(timeout=3)
                            self.assertEqual(second.wait(timeout=3), 0)
                        finally:
                            second.terminate()
                finally:
                    first.terminate()
            # Waybar restarts the secondary when the primary exits.
            with spawn() as restarted:
                try:
                    self.assertIn("text", read_line(restarted))
                finally:
                    restarted.terminate()

    def test_bar_metrics_payload_builder(self) -> None:
        mod = load_python_module_from_path("nautical_bar_metrics_test", BIN_DIR / "nautical-bar-metrics")
        payload = mod.build_payload(7, (2.4, 16.0), (1.1, 16.0))
        self.assertEqual(payload["text"], "CPU 7% · RAM 2.4G · VRAM 1.1G")
        self.assertEqual(payload["class"], "normal")
        self.assertEqual(mod._cpu_from_delta((100, 80), (200, 170)), 10)

    def test_openbox_fallback_polish_and_xcompmgr_preserved(self) -> None:
        autostart = (SKEL_CFG / "openbox" / "autostart").read_text(encoding="utf-8")
        self.assertIn("xcompmgr -n &", autostart)
        self.assertIn("polkit-gnome-authentication-agent-1", autostart)
        self.assertNotIn("hyprpolkitagent", autostart)
        self.assertIn("nautical-launch-ui --welcome-once", autostart)
        self.assertNotIn("dunst", autostart)
        self.assertIn("tint2", autostart)
        self.assertIn("nautical-managed: true", autostart)
        self.assertIn("xset", autostart)

        rc_text = (SKEL_CFG / "openbox" / "rc.xml").read_text(encoding="utf-8")
        self.assertIn("<name>Nautical-Twilight</name>", rc_text)
        for key in (
            'key="A-F4"',
            'key="C-A-t"',
            'key="A-Tab"',
            'key="A-S-Tab"',
            'key="C-A-Left"',
            'key="C-A-Right"',
            'key="W-Tab"',
            'key="W-comma"',
            'key="W-l"',
            'key="W-v"',
            'key="W-Return"',
            'key="W-e"',
            'key="W-Escape"',
            'key="W-a"',
            'key="W-S-h"',
            'key="W-S-r"',
            'key="W-S-o"',
            'key="W-S-w"',
        ):
            self.assertIn(key, rc_text)
        self.assertIn("<action name=\"Focus\"/>", rc_text)
        self.assertIn("<action name=\"Raise\"/>", rc_text)

        menu_text = (SKEL_CFG / "openbox" / "menu.xml").read_text(encoding="utf-8")
        for item in (
            "nautical-settings",
            "nautical-launch-ui",
            "nautical-handbook",
            "nautical-recovery",
            "nautical-host",
            "nautical-workbench",
            "thunar",
            "nautical-fallback-terminal",
            "nm-connection-editor",
            "i3lock",
            "nautical-power-menu",
            "Log Out",
        ):
            self.assertIn(item, menu_text)

        tint2_text = (SKEL_CFG / "tint2" / "tint2rc").read_text(encoding="utf-8")
        self.assertIn("disable_transparency = 1", tint2_text)
        self.assertIn("taskbar_mode = multi_desktop", tint2_text)
        self.assertIn("nautical-settings.desktop", tint2_text)
        self.assertIn("thunar.desktop", tint2_text)
        self.assertIn("nautical-fallback-terminal.desktop", tint2_text)
        self.assertIn("nm-connection-editor.desktop", tint2_text)
        self.assertIn("nautical-power-menu", tint2_text)
        self.assertIn("i3lock", tint2_text)

        self.assertTrue((OVERLAY / "usr" / "share" / "themes" / "Nautical-Light" / "openbox-3" / "themerc").is_file())
        self.assertTrue((OVERLAY / "usr" / "share" / "themes" / "Nautical-Twilight" / "openbox-3" / "themerc").is_file())
        self.assertTrue((BIN_DIR / "nautical-open-tool").is_file())

    def test_live_reloads_bounded_and_environment_isolated(self) -> None:
        theme_mod = load_python_module_from_path("nautical_theme_reload_fixture", BIN_DIR / "nautical-theme")
        theme_data = theme_mod.load_theme("twilight", THEMES_DIR, SKEL_CFG)
        sigusr1 = getattr(signal, "SIGUSR1", 10)
        sigusr2 = getattr(signal, "SIGUSR2", 12)

        with tempfile.TemporaryDirectory() as tmp:
            fake_wp = Path(tmp) / "wallpaper-twilight.png"
            fake_wp.write_bytes(b"png")

            # 1. X11 environment: swaync-client / hyprctl / waybar must NEVER be called
            x11_env = {"DISPLAY": ":0", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/bus"}
            run_calls: list[tuple[list[str], float | None]] = []
            signaled: list[tuple[str, int]] = []

            def fake_run(cmd, **kwargs):
                run_calls.append((list(cmd), kwargs.get("timeout")))
                return mock.Mock(returncode=0)

            with (
                mock.patch.dict(os.environ, x11_env, clear=True),
                mock.patch.object(theme_mod.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
                mock.patch.object(theme_mod.subprocess, "run", side_effect=fake_run),
                mock.patch.object(theme_mod, "_owned_pids_by_comm", side_effect=lambda name: [4242] if name in ("openbox", "tint2") else []),
                mock.patch.object(theme_mod, "_signal_owned", side_effect=lambda name, sig: signaled.append((name, sig)) or 1),
                mock.patch.object(theme_mod.signal, "SIGUSR1", sigusr1, create=True),
                mock.patch.object(theme_mod.signal, "SIGUSR2", sigusr2, create=True),
            ):
                theme_mod.run_live_reloads(theme_data, Path(tmp), fake_wp)

            cmds = [c[0] for c in run_calls]
            self.assertTrue(all(t is not None and t > 0 for _, t in run_calls), f"Unbounded subprocess call: {run_calls}")
            self.assertFalse(any("swaync-client" in c[0] for c in cmds), f"swaync-client ran on X11: {cmds}")
            self.assertFalse(any("hyprctl" in c[0] for c in cmds), f"hyprctl ran on X11: {cmds}")
            self.assertTrue(any("feh" in c[0] for c in cmds), f"feh missing on X11: {cmds}")
            self.assertTrue(any(c == ["openbox", "--reconfigure"] for c in cmds), f"openbox --reconfigure missing: {cmds}")
            self.assertIn(("tint2", sigusr1), signaled)
            self.assertNotIn(("waybar", sigusr2), signaled)

            # 2. Wayland/Hyprland environment: openbox / feh / tint2 must NOT run
            wl_env = {
                "HYPRLAND_INSTANCE_SIGNATURE": "test-sig",
                "WAYLAND_DISPLAY": "wayland-1",
                "DISPLAY": ":0",
                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/bus",
            }
            run_calls.clear()
            signaled.clear()

            with (
                mock.patch.dict(os.environ, wl_env, clear=True),
                mock.patch.object(theme_mod.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
                mock.patch.object(theme_mod.subprocess, "run", side_effect=fake_run),
                mock.patch.object(theme_mod, "_owned_pids_by_comm", side_effect=lambda name: [5151] if name == "swaync" else []),
                mock.patch.object(theme_mod, "_signal_owned", side_effect=lambda name, sig: signaled.append((name, sig)) or 1),
                mock.patch.object(theme_mod.signal, "SIGUSR1", sigusr1, create=True),
                mock.patch.object(theme_mod.signal, "SIGUSR2", sigusr2, create=True),
            ):
                theme_mod.run_live_reloads(theme_data, Path(tmp), fake_wp)

            cmds = [c[0] for c in run_calls]
            self.assertTrue(all(t is not None and t > 0 for _, t in run_calls))
            self.assertTrue(any(c == ["hyprctl", "reload"] for c in cmds))
            self.assertTrue(any(c == ["swaync-client", "-rs"] for c in cmds))
            self.assertFalse(any("openbox" in c[0] for c in cmds))
            self.assertFalse(any("feh" in c[0] for c in cmds))
            self.assertIn(("waybar", sigusr2), signaled)
            self.assertNotIn(("tint2", sigusr1), signaled)

    def test_openbox_rc_theme_switch_and_custom_theme_protection(self) -> None:
        theme_mod = load_python_module_from_path("nautical_theme_ob_rc", BIN_DIR / "nautical-theme")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config"
            ob_dir = cfg / "openbox"
            ob_dir.mkdir(parents=True, exist_ok=True)
            rc = ob_dir / "rc.xml"
            rc.write_text(
                "<openbox_config><theme><name>Nautical-Light</name></theme><keyboard><!-- user --></keyboard></openbox_config>\n",
                encoding="utf-8",
                newline="\n",
            )
            note = theme_mod.update_openbox_rc_theme(cfg, "twilight")
            self.assertIn("Nautical-Twilight", note or "")
            updated = rc.read_text(encoding="utf-8")
            self.assertIn("<name>Nautical-Twilight</name>", updated)
            self.assertIn("<!-- user -->", updated)

            # Custom user Openbox theme must NOT be overwritten
            rc.write_text(
                "<openbox_config><theme><name>Clearlooks</name></theme></openbox_config>\n",
                encoding="utf-8",
                newline="\n",
            )
            note2 = theme_mod.update_openbox_rc_theme(cfg, "light")
            self.assertIn("skipped (custom openbox theme)", note2 or "")
            self.assertIn("<name>Clearlooks</name>", rc.read_text(encoding="utf-8"))

    def test_theme_generation_smoke_both_variants_and_visual_toggles(self) -> None:
        theme_mod = load_python_module_from_path("nautical_theme_smoke", BIN_DIR / "nautical-theme")
        backend = load_python_module_from_path("nautical_settings_backend_smoke", LIB_DIR / "settings_backend.py")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            cache = root / "cache"
            state = root / "state"

            expected_files = (
                "hypr-theme.lua",
                "hyprlock-theme.conf",
                "hyprpaper.conf",
                "waybar-theme.css",
                "swaync-theme.css",
                "kitty-theme.conf",
                "fuzzel-theme.ini",
                "gtk-theme.css",
                "rofi-theme.rasi",
                "tint2rc",
                "xterm-theme.sh",
            )

            # 1. Light default (animations ON, transparency ON, reduced_motion OFF)
            theme_mod.apply_theme("light", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
            gen = cfg / "nautical" / "generated"
            for fname in expected_files:
                self.assertTrue((gen / fname).is_file(), f"Missing generated file: {fname}")

            light_lua = (gen / "hypr-theme.lua").read_text(encoding="utf-8")
            self.assertIn('name = "light"', light_lua)
            self.assertIn("blur_enabled = true", light_lua)
            self.assertIn("animations_enabled = true", light_lua)
            self.assertIn("reduced_motion = false", light_lua)
            self.assertIn("border_active = { colors = {", light_lua)
            self.assertIn("angle = 45 }", light_lua)
            self.assertIn("gtk-application-prefer-dark-theme=0", (cfg / "gtk-4.0" / "settings.ini").read_text(encoding="utf-8"))

            # 2. Twilight + reduced_motion ON + transparency OFF
            backend.save_visual_settings(
                backend.VisualSettings(animations=False, transparency=False, reduced_motion=True),
                config_dir=cfg,
            )
            theme_mod.apply_theme("twilight", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
            twilight_lua = (gen / "hypr-theme.lua").read_text(encoding="utf-8")
            twilight_wb = (gen / "waybar-theme.css").read_text(encoding="utf-8")
            self.assertIn('name = "twilight"', twilight_lua)
            self.assertIn("blur_enabled = false", twilight_lua)
            self.assertIn("active_opacity = 1.00", twilight_lua)
            self.assertIn("animations_enabled = false", twilight_lua)
            self.assertIn("reduced_motion = true", twilight_lua)
            self.assertIn("transition: none;", twilight_wb)
            self.assertIn("rgba(15, 23, 38, 1.00)", twilight_wb)
            self.assertIn("gtk-application-prefer-dark-theme=1", (cfg / "gtk-4.0" / "settings.ini").read_text(encoding="utf-8"))
            twilight_tint2 = (gen / "tint2rc").read_text(encoding="utf-8")
            self.assertIn("disable_transparency = 1", twilight_tint2)
            self.assertIn("background_color = #0F1726 100", twilight_tint2)
            twilight_xterm = (gen / "xterm-theme.sh").read_text(encoding="utf-8")
            self.assertIn('XTERM_BG="#080D16"', twilight_xterm)
            self.assertIn('XTERM_FG="#E6EEF8"', twilight_xterm)

            # 3. Blur strength presets & overrides.toml preservation
            for strength, expected_enabled, expected_size, expected_passes in (
                ("off", "false", 0, 0),
                ("subtle", "true", 4, 2),
                ("balanced", "true", 7, 3),
                ("frosted", "true", 11, 4),
            ):
                backend.save_visual_settings(
                    backend.VisualSettings(animations=True, transparency=True, reduced_motion=False, blur_strength=strength),
                    config_dir=cfg,
                )
                theme_mod.apply_theme("light", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
                lua_out = (gen / "hypr-theme.lua").read_text(encoding="utf-8")
                self.assertIn(f"blur_enabled = {expected_enabled}", lua_out)
                self.assertIn(f"blur_size = {expected_size}", lua_out)
                self.assertIn(f"blur_passes = {expected_passes}", lua_out)

            # Transparency OFF disables blur even if blur_strength is frosted (preserving saved blur_strength)
            backend.save_visual_settings(
                backend.VisualSettings(animations=True, transparency=False, reduced_motion=False, blur_strength="frosted"),
                config_dir=cfg,
            )
            theme_mod.apply_theme("light", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
            lua_no_trans = (gen / "hypr-theme.lua").read_text(encoding="utf-8")
            self.assertIn("blur_enabled = false", lua_no_trans)
            self.assertEqual(backend.load_visual_settings(cfg).blur_strength, "frosted")

            # Custom overrides.toml blur geometry is honored when blur_strength is default ("balanced")
            backend.save_visual_settings(
                backend.VisualSettings(animations=True, transparency=True, reduced_motion=False, blur_strength="balanced"),
                config_dir=cfg,
            )
            (cfg / "nautical" / "overrides.toml").write_text("[geometry]\nblur_size = 9\nblur_passes = 2\n", encoding="utf-8", newline="\n")
            theme_mod.apply_theme("light", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
            lua_override = (gen / "hypr-theme.lua").read_text(encoding="utf-8")
            self.assertIn("blur_size = 9", lua_override)
            self.assertIn("blur_passes = 2", lua_override)
            (cfg / "nautical" / "overrides.toml").unlink()

            # 4. User-modified generated file is never overwritten
            kitty = gen / "kitty-theme.conf"
            kitty.write_text("# user override\nforeground #abcdef\n", encoding="utf-8", newline="\n")
            report = theme_mod.apply_theme("light", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
            self.assertIn("# user override", kitty.read_text(encoding="utf-8"))
            self.assertTrue(any("skipped (user modified)" in line for line in report))

    def test_appearance_toml_and_theme_schedule_opt_in_and_behavior(self) -> None:
        from datetime import datetime

        appearance_toml = OVERLAY / "usr" / "share" / "nautical" / "appearance.toml"
        self.assertTrue(appearance_toml.is_file())
        with appearance_toml.open("rb") as fh:
            ap_data = tomllib.load(fh)
        self.assertEqual(ap_data["blur"]["default"], "balanced")
        self.assertEqual(ap_data["blur"]["order"], ["off", "subtle", "balanced", "frosted"])
        self.assertFalse(ap_data["schedule"]["default_enabled"])
        self.assertEqual(ap_data["schedule"]["default_light_time"], "07:00")
        self.assertEqual(ap_data["schedule"]["default_twilight_time"], "19:00")

        # Skel defaults: opt-in OFF, balanced blur
        with (SKEL_CFG / "nautical" / "desktop-settings.toml").open("rb") as fh:
            skel_settings = tomllib.load(fh)
        self.assertEqual(skel_settings["visual"]["blur_strength"], "balanced")
        self.assertIs(skel_settings["theme_schedule"]["enabled"], False)
        self.assertEqual(skel_settings["theme_schedule"]["light_time"], "07:00")
        self.assertEqual(skel_settings["theme_schedule"]["twilight_time"], "19:00")

        # Session init hooks schedule sync before apply; scheduler uses zero signaling and no /tmp fallback
        session_init = (BIN_DIR / "nautical-session-init").read_text(encoding="utf-8")
        self.assertIn("nautical-theme-schedule sync --no-reload", session_init)
        sched_script = (BIN_DIR / "nautical-theme-schedule").read_text(encoding="utf-8")
        self.assertNotIn("killall", sched_script)
        self.assertNotIn("pkill", sched_script)
        self.assertNotIn("os.kill", sched_script)
        self.assertNotIn("os.chmod(", sched_script)
        self.assertNotIn('TMPDIR', sched_script)
        self.assertNotIn('nautical-runtime-', sched_script)

        apcfg = load_python_module_from_path("nautical_apcfg_test", LIB_DIR / "appearance_config.py")
        sched_mod = load_python_module_from_path("nautical_theme_sched_test", BIN_DIR / "nautical-theme-schedule")
        theme_mod = load_python_module_from_path("nautical_theme_sched_apply", BIN_DIR / "nautical-theme")

        # Daytime schedule windows (07:00 light, 19:00 twilight)
        w_day = apcfg.compute_schedule_window(datetime(2026, 12, 15, 16, 0), "07:00", "19:00")
        self.assertEqual(w_day.desired_theme, "light")
        self.assertEqual(w_day.period_key, "2026-12-15T07:00")
        self.assertEqual(w_day.next_transition_iso, "2026-12-15T19:00")

        w_eve = apcfg.compute_schedule_window(datetime(2026, 12, 15, 19, 0), "07:00", "19:00")
        self.assertEqual(w_eve.desired_theme, "twilight")
        self.assertEqual(w_eve.period_key, "2026-12-15T19:00")
        self.assertEqual(w_eve.next_transition_iso, "2026-12-16T07:00")

        w_early = apcfg.compute_schedule_window(datetime(2026, 12, 16, 3, 30), "07:00", "19:00")
        self.assertEqual(w_early.desired_theme, "twilight")
        self.assertEqual(w_early.period_key, "2026-12-15T19:00")
        self.assertEqual(w_early.next_transition_iso, "2026-12-16T07:00")

        # Overnight / night-shift schedule (20:00 light, 08:00 twilight)
        w_night_light = apcfg.compute_schedule_window(datetime(2026, 12, 15, 22, 0), "20:00", "08:00")
        self.assertEqual(w_night_light.desired_theme, "light")
        w_night_dark = apcfg.compute_schedule_window(datetime(2026, 12, 16, 10, 0), "20:00", "08:00")
        self.assertEqual(w_night_dark.desired_theme, "twilight")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            state = root / "state"
            (cfg / "nautical").mkdir(parents=True)
            (cfg / "nautical" / "theme.toml").write_text('active = "light"\n', encoding="utf-8", newline="\n")

            # Disabled by default: never switches even at 21:00
            switched: list[str] = []
            res_off = sched_mod.evaluate_and_apply(
                now=datetime(2026, 12, 15, 21, 0),
                config_dir=cfg,
                state_dir=state,
                theme_applier=lambda t: switched.append(t) or True,
            )
            self.assertEqual(res_off["action"], "disabled")
            self.assertEqual(switched, [])

            # Opt in to schedule
            (cfg / "nautical" / "desktop-settings.toml").write_text(
                '[theme_schedule]\nenabled = true\nlight_time = "07:00"\ntwilight_time = "19:00"\n',
                encoding="utf-8",
                newline="\n",
            )

            # At 21:00, switches from light -> twilight
            def fake_switch(target: str) -> bool:
                switched.append(target)
                (cfg / "nautical" / "theme.toml").write_text(f'active = "{target}"\n', encoding="utf-8", newline="\n")
                return True

            res_sw = sched_mod.evaluate_and_apply(
                now=datetime(2026, 12, 15, 21, 0),
                config_dir=cfg,
                state_dir=state,
                theme_applier=fake_switch,
            )
            self.assertEqual(res_sw["action"], "switched")
            self.assertEqual(switched, ["twilight"])

            # Manual toggle (e.g. Super+T -> light at 21:15) is respected until 07:00
            (cfg / "nautical" / "theme.toml").write_text('active = "light"\n', encoding="utf-8", newline="\n")
            recorded = theme_mod.record_manual_override_if_scheduled(
                cfg, state, "light", now=datetime(2026, 12, 15, 21, 15)
            )
            self.assertTrue(recorded)
            switched.clear()
            res_ov = sched_mod.evaluate_and_apply(
                now=datetime(2026, 12, 15, 23, 0),
                config_dir=cfg,
                state_dir=state,
                theme_applier=fake_switch,
            )
            self.assertEqual(res_ov["action"], "overridden")
            self.assertTrue(res_ov["manual_override_active"])
            self.assertEqual(switched, [])

            # Simulated suspend across boundary: wake at 20:00 next evening -> override expired, switches to twilight
            res_wake = sched_mod.evaluate_and_apply(
                now=datetime(2026, 12, 16, 20, 0),
                config_dir=cfg,
                state_dir=state,
                theme_applier=fake_switch,
            )
            self.assertEqual(res_wake["action"], "switched")
            self.assertFalse(res_wake["manual_override_active"])
            self.assertEqual(switched, ["twilight"])

    def test_theme_schedule_runtime_security_and_lifecycle(self) -> None:
        sched_mod = load_python_module_from_path("nautical_theme_sched_life", BIN_DIR / "nautical-theme-schedule")

        # 1. Missing or relative XDG_RUNTIME_DIR is rejected (no /tmp fallback)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(sched_mod.runtime_schedule_dir())
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "relative/path"}, clear=True):
            self.assertIsNone(sched_mod.runtime_schedule_dir())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt_root = root / "runtime"
            rt_root.mkdir(mode=0o700)
            if os.name == "posix":
                rt_root.chmod(0o755)
                self.assertIsNone(sched_mod.runtime_schedule_dir(runtime_root=rt_root, create=True))
                rt_root.chmod(0o700)
            cfg = root / "config"
            (cfg / "nautical").mkdir(parents=True)
            (cfg / "nautical" / "desktop-settings.toml").write_text(
                '[theme_schedule]\nenabled = true\nlight_time = "07:00"\ntwilight_time = "19:00"\n',
                encoding="utf-8",
                newline="\n",
            )

            # 2. Owned private runtime dir succeeds; symlinked runtime files are refused
            rt_dir = sched_mod.runtime_schedule_dir(runtime_root=rt_root, create=True)
            self.assertIsNotNone(rt_dir)
            assert rt_dir is not None
            self.assertTrue(rt_dir.is_dir())

            # Simulate symlink target on control.json via lstat mock (portable on Windows too)
            fake_link_stat = mock.Mock(st_mode=0o120777, st_uid=getattr(os, "getuid", lambda: 0)())
            with mock.patch.object(sched_mod.os, "lstat", return_value=fake_link_stat):
                self.assertFalse(sched_mod._atomic_write_json(rt_dir, "control.json", {"enabled": True}))
                self.assertIsNone(sched_mod.runtime_schedule_dir(runtime_root=rt_root, create=False))

            # 3. No live graphical session -> ensure_worker_running never spawns a process
            with (
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg), "XDG_RUNTIME_DIR": str(rt_root)}, clear=True),
                mock.patch.object(sched_mod.subprocess, "Popen") as popen,
            ):
                self.assertTrue(sched_mod.ensure_worker_running(runtime_root=rt_root))
                popen.assert_not_called()

            # 4. Live session with bad XDG_RUNTIME_DIR fails cleanly instead of falling back to /tmp
            wl_env = {"XDG_CONFIG_HOME": str(cfg), "WAYLAND_DISPLAY": "wayland-1", "HYPRLAND_INSTANCE_SIGNATURE": "sig1"}
            with (
                mock.patch.dict(os.environ, wl_env, clear=True),
                mock.patch.object(sched_mod.subprocess, "Popen") as popen,
            ):
                self.assertFalse(sched_mod.ensure_worker_running())
                popen.assert_not_called()

            # 5. Single-instance: already-locked same session does not double-spawn
            wl_env_rt = dict(wl_env, XDG_RUNTIME_DIR=str(rt_root))
            sess1 = sched_mod.current_session_token(wl_env_rt)
            sched_mod._atomic_write_json(rt_dir, sched_mod.WORKER_META_NAME, {"pid": 12345, "session": sess1})
            sched_mod.write_control(rt_dir, enabled=True, session_token=sess1)
            with (
                mock.patch.dict(os.environ, wl_env_rt, clear=True),
                mock.patch.object(sched_mod, "is_worker_lock_held", return_value=True),
                mock.patch.object(sched_mod, "nudge_worker") as nudge,
                mock.patch.object(sched_mod.subprocess, "Popen") as popen,
            ):
                self.assertTrue(sched_mod.ensure_worker_running(runtime_root=rt_root))
                popen.assert_not_called()
                nudge.assert_called_once()

            # 6. Quick toggle off -> on: request_stop writes enabled=False, then ensure_worker_running
            #    re-enables and spawns a replacement worker even if old worker hasn't released lock yet
            with (
                mock.patch.dict(os.environ, wl_env_rt, clear=True),
                mock.patch.object(sched_mod, "nudge_worker"),
            ):
                sched_mod.request_stop(runtime_root=rt_root)
                self.assertFalse(sched_mod.read_control(rt_dir)["enabled"])
                self.assertFalse(
                    sched_mod.worker_should_continue(my_session=sess1, rt_dir=rt_dir, config_dir=cfg, check_display=False)
                )

            with (
                mock.patch.dict(os.environ, wl_env_rt, clear=True),
                mock.patch.object(sched_mod, "is_worker_lock_held", return_value=True),
                mock.patch.object(sched_mod, "nudge_worker"),
                mock.patch.object(sched_mod.subprocess, "Popen") as popen,
            ):
                self.assertTrue(sched_mod.ensure_worker_running(runtime_root=rt_root))
                popen.assert_called_once()

            # 7. Signout / relogin (new session token) or wrong session causes old worker to self-stop
            x11_env_rt = {"XDG_CONFIG_HOME": str(cfg), "XDG_RUNTIME_DIR": str(rt_root), "DISPLAY": ":0"}
            sess2 = sched_mod.current_session_token(x11_env_rt)
            self.assertNotEqual(sess1, sess2)
            sched_mod.write_control(rt_dir, enabled=True, session_token=sess2)
            self.assertFalse(
                sched_mod.worker_should_continue(my_session=sess1, rt_dir=rt_dir, config_dir=cfg, check_display=False)
            )
            self.assertTrue(
                sched_mod.worker_should_continue(my_session=sess2, rt_dir=rt_dir, config_dir=cfg, check_display=False)
            )
            with mock.patch.object(sched_mod, "is_session_display_alive", return_value=False):
                self.assertFalse(
                    sched_mod.worker_should_continue(my_session=sess2, rt_dir=rt_dir, config_dir=cfg, check_display=True)
                )

    def test_svg_xml_json_toml_braces_and_scripts(self) -> None:
        for path in list(OVERLAY.rglob("*.svg")) + list(OVERLAY.rglob("*.xml")):
            with self.subTest(xml=str(path.relative_to(ROOT))):
                ET.parse(path)

        for path in list(OVERLAY.rglob("*.json")) + list(OVERLAY.rglob("*.jsonc")):
            with self.subTest(json=str(path.relative_to(ROOT))):
                self.assertIsInstance(json.loads(path.read_text(encoding="utf-8")), dict)

        for path in OVERLAY.rglob("*.toml"):
            with self.subTest(toml=str(path.relative_to(ROOT))):
                with path.open("rb") as fh:
                    self.assertIsInstance(tomllib.load(fh), dict)

        for path in (
            list(OVERLAY.rglob("*.css"))
            + list(OVERLAY.rglob("*.rasi"))
            + list(OVERLAY.rglob("*.lua"))
            + list(OVERLAY.rglob("*.qml"))
            + list(OVERLAY.rglob("*.conf"))
        ):
            with self.subTest(braces=str(path.relative_to(ROOT))):
                self.assertTrue(check_balanced_braces(path.read_text(encoding="utf-8"), lua=path.suffix == ".lua"))

        for script in (
            BIN_DIR / "nautical-theme",
            BIN_DIR / "nautical-theme-schedule",
            BIN_DIR / "nautical-shortcuts",
            BIN_DIR / "nautical-settings",
            BIN_DIR / "nautical-clipboard-service",
            BIN_DIR / "nautical-bar-metrics",
            LIB_DIR / "appearance_config.py",
            LIB_DIR / "settings_backend.py",
            LIB_DIR / "settings_style.py",
        ):
            with self.subTest(py=script.name):
                with tempfile.TemporaryDirectory() as tmp:
                    py_compile.compile(str(script), cfile=str(Path(tmp) / f"{script.name}.pyc"), doraise=True)

        for sh_name in (
            "nautical-session-init",
            "nautical-launch-ui",
            "nautical-open-tool",
            "nautical-screenshot",
            "nautical-clipboard",
            "nautical-power-menu",
            "nautical-openbox-session",
            "nautical-fallback-terminal",
            "nautical-fallback-diagnostics",
        ):
            first = (BIN_DIR / sh_name).read_text(encoding="utf-8").splitlines()[0]
            self.assertEqual(first, "#!/usr/bin/env sh")

    def test_desktop_entries_valid(self) -> None:
        desktop_files = list((OVERLAY / "usr" / "share" / "applications").glob("*.desktop"))
        self.assertGreaterEqual(len(desktop_files), 5)
        for path in desktop_files:
            with self.subTest(file=path.name):
                parser = configparser.ConfigParser(interpolation=None)
                parser.read(path, encoding="utf-8")
                self.assertIn("Desktop Entry", parser)
                entry = parser["Desktop Entry"]
                self.assertEqual(entry.get("Type"), "Application")
                self.assertTrue(entry.get("Name"))
                self.assertTrue(entry.get("Exec"))

    def test_no_external_urls_or_analytics(self) -> None:
        url_re = re.compile(r"https?://", re.IGNORECASE)
        allowed = (
            "http://www.w3.org/2000/svg",
            "http://openbox.org/3.4/rc",
            "http://openbox.org/3.4/menu",
            "http://www.w3.org/2001/XInclude",
        )
        hits: list[str] = []
        for path in OVERLAY.rglob("*"):
            if (
                not path.is_file()
                or "__pycache__" in path.parts
                or path.suffix.lower() in self.BINARY_IMAGE_EXTS
            ):
                continue
            text = path.read_text(encoding="utf-8")
            for ns in allowed:
                text = text.replace(ns, "")
            if url_re.search(text):
                hits.append(str(path.relative_to(ROOT)))
        self.assertEqual(hits, [], f"Unexpected external URLs found: {hits}")

    def test_raster_wallpapers_and_credits_exist(self) -> None:
        wp_dir = OVERLAY / "usr" / "share" / "nautical" / "wallpapers"
        twilight_jpg = wp_dir / "nautical-twilight.jpg"
        light_png = wp_dir / "nautical-light.png"
        light_svg = wp_dir / "nautical-light.svg"
        self.assertTrue(twilight_jpg.is_file() and twilight_jpg.read_bytes()[:2] == b"\xff\xd8")
        self.assertTrue(light_png.is_file() and light_png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n")
        self.assertTrue(light_svg.is_file())

        credits_file = ROOT.parent / "CREDITS.md"
        self.assertTrue(credits_file.is_file())
        credits_text = credits_file.read_text(encoding="utf-8")
        self.assertIn(
            "NASA, ESA, Harald Ebeling (University of Hawaii at Manoa) & Jean-Paul Kneib (LAM)",
            credits_text,
        )
        self.assertIn("CC BY 4.0", credits_text)

        theme_mod = load_python_module_from_path("nautical_theme_raster_check", BIN_DIR / "nautical-theme")
        self.assertEqual(theme_mod.read_active_theme(SKEL_CFG), "twilight")
        skel_theme = tomllib.loads((SKEL_CFG / "nautical" / "theme.toml").read_text(encoding="utf-8"))
        self.assertEqual(skel_theme.get("active"), "twilight")
        self.assertNotIn("theme", skel_theme)

        fuzzel_ini = (SKEL_CFG / "fuzzel" / "fuzzel.ini").read_text(encoding="utf-8")
        self.assertIn("include=~/.config/nautical/generated/fuzzel-theme.ini", fuzzel_ini)
        self.assertLess(
            fuzzel_ini.index("include=~/.config/nautical/generated/fuzzel-theme.ini"),
            fuzzel_ini.index("[border]"),
            "Fuzzel include= must live inside [main] before [border]",
        )

        with tempfile.TemporaryDirectory() as tmp:
            tw = theme_mod.load_theme("twilight", THEMES_DIR, SKEL_CFG)
            lt = theme_mod.load_theme("light", THEMES_DIR, SKEL_CFG)
            self.assertEqual(
                theme_mod.resolve_wallpaper_path(tw, Path(tmp), "twilight").as_posix(),
                "/usr/share/nautical/wallpapers/nautical-twilight.jpg",
            )
            self.assertEqual(
                theme_mod.resolve_wallpaper_path(lt, Path(tmp), "light").as_posix(),
                "/usr/share/nautical/wallpapers/nautical-light.png",
            )


if __name__ == "__main__":
    unittest.main()
