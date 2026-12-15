"""Portable offline validation suite for the Nautical OS Hyprland 0.57.2+ desktop layer."""

from __future__ import annotations

import configparser
import importlib.machinery
import importlib.util
import json
import os
import py_compile
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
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


def check_balanced_braces(text: str) -> bool:
    depth = 0
    in_string = False
    quote_char = ""
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote_char:
                in_string = False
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

    def test_all_files_use_unix_lf_line_endings(self) -> None:
        offenders: list[str] = []
        for path in ROOT.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            data = path.read_bytes()
            if b"\r\n" in data or b"\r" in data:
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"Non-LF line endings found in: {offenders}")

    def test_packages_txt_format_and_dependencies(self) -> None:
        lines = (ROOT / "packages.txt").read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(lines), 50)
        seen: set[str] = set()
        pkg_re = re.compile(r"^[a-z0-9][a-z0-9@._+-]*$")
        for line in lines:
            self.assertRegex(line, pkg_re, f"Invalid Arch package name line: {line!r}")
            self.assertNotIn(line, seen, f"Duplicate package in packages.txt: {line}")
            seen.add(line)

        self.assertNotIn("weston", seen, "weston is not needed with X11 SDDM")
        for required in (
            "hyprland",
            "hyprpaper",
            "hyprlock",
            "hypridle",
            "hyprpolkitagent",
            "waybar",
            "fuzzel",
            "kitty",
            "thunar",
            "swaync",
            "sddm",
            "qt6-declarative",
            "qt6-svg",
            "qt6-5compat",
            "python-gobject",
            "gtk4",
            "nwg-displays",
            "pavucontrol",
            "network-manager-applet",
            "blueman",
            "system-config-printer",
            "pipewire",
            "wireplumber",
            "xdg-desktop-portal-hyprland",
            "xdg-utils",
            "firefox",
            "openbox",
            "tint2",
            "dunst",
            "arandr",
            "i3lock",
            "feh",
            "rofi",
            "xorg-server",
            "xterm",
        ):
            self.assertIn(required, seen)

    def test_installer_locale_and_keyboard_integration(self) -> None:
        lua_text = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        env_text = (SKEL_CFG / "environment.d" / "10-nautical.conf").read_text(encoding="utf-8")
        ob_sess = (BIN_DIR / "nautical-openbox-session").read_text(encoding="utf-8")

        # No fixed LANG or LC_ALL overriding installer locale choices
        self.assertNotIn('hl.env("LANG"', lua_text)
        self.assertNotIn("LANG=", env_text)
        self.assertNotIn("LC_ALL=", env_text)
        self.assertNotIn("export LANG=", ob_sess)

        # Keyboard layout loaded via pcall(dofile, "/etc/nautical/keyboard.lua")
        self.assertIn('pcall(dofile, "/etc/nautical/keyboard.lua")', lua_text)
        self.assertIn('keyboard = { layout = "us", variant = "" }', lua_text)
        self.assertIn('kb_layout = keyboard.layout or "us"', lua_text)
        self.assertIn('kb_variant = keyboard.variant or ""', lua_text)

    def test_welcome_once_in_hyprland_and_openbox(self) -> None:
        lua_text = (SKEL_CFG / "hypr" / "hyprland.lua").read_text(encoding="utf-8")
        ob_auto = (SKEL_CFG / "openbox" / "autostart").read_text(encoding="utf-8")
        self.assertIn("nautical-launch-ui --welcome-once", lua_text)
        self.assertIn("nautical-launch-ui --welcome-once", ob_auto)

    def test_hyprland_057_native_lua_config(self) -> None:
        lua_cfg = SKEL_CFG / "hypr" / "hyprland.lua"
        self.assertTrue(lua_cfg.is_file(), "hyprland.lua must exist")
        self.assertFalse((SKEL_CFG / "hypr" / "hyprland.conf").exists())
        self.assertFalse((SKEL_CFG / "hypr" / "conf.d").exists())

        text = lua_cfg.read_text(encoding="utf-8")
        for token in (
            "hl.env(",
            "hl.monitor(",
            "hl.config(",
            "hl.curve(",
            "hl.animation(",
            "hl.layer_rule(",
            "hl.window_rule(",
            "hl.bind(",
            "hl.dsp.",
            'hl.on("hyprland.start"',
            "pcall(dofile",
            'hl.dsp.exec_cmd("nautical-settings")',
        ):
            self.assertIn(token, text, f"Missing Hyprland 0.57.2 Lua API call: {token}")

        self.assertNotIn("windowrulev2", text)
        self.assertNotIn("layerrule =", text)
        self.assertNotIn("class:", text)

        # GTK App IDs
        self.assertIn("org\\\\.nautical\\\\.Sidebar", text)
        self.assertIn("408 90%", text)
        self.assertIn("(monitor_w - window_w) - 12", text)
        self.assertIn("org\\\\.nautical\\\\.Float", text)
        self.assertIn("610 460", text)
        self.assertIn("org\\\\.nautical\\\\.Settings", text)
        self.assertIn("org.nautical.Assistant", text)
        self.assertTrue(check_balanced_braces(text))

    def test_hyprpaper_and_hyprlock_current_syntax(self) -> None:
        hyprpaper_gen = (SKEL_CFG / "nautical" / "generated" / "hyprpaper.conf").read_text(encoding="utf-8")
        self.assertIn("wallpaper {", hyprpaper_gen)
        self.assertIn("fit_mode = cover", hyprpaper_gen)
        self.assertNotIn("preload =", hyprpaper_gen)

        hyprlock_cfg = (SKEL_CFG / "hypr" / "hyprlock.conf").read_text(encoding="utf-8")
        self.assertNotRegex(hyprlock_cfg, r"(?m)^\s*grace\s*=")
        self.assertLess(hyprlock_cfg.index("$nautical_lock_bg ="), hyprlock_cfg.index("source ="))

        hypridle_cfg = (SKEL_CFG / "hypr" / "hypridle.conf").read_text(encoding="utf-8")
        self.assertIn("hyprlock --grace", hypridle_cfg)

    def test_sddm_x11_greeter_openbox_and_defaults(self) -> None:
        sddm_conf = (OVERLAY / "etc" / "sddm.conf.d" / "10-nautical.conf").read_text(encoding="utf-8")
        self.assertIn("DisplayServer=x11", sddm_conf)
        self.assertNotIn("weston", sddm_conf.lower())

        qml = (OVERLAY / "usr" / "share" / "sddm" / "themes" / "nautical" / "Main.qml").read_text(encoding="utf-8")
        self.assertIn("import Qt5Compat.GraphicalEffects", qml)
        self.assertIn("Keys.onReturnPressed", qml)
        self.assertTrue(check_balanced_braces(qml))

        mimeapps = (SKEL_CFG / "mimeapps.list").read_text(encoding="utf-8")
        self.assertIn("inode/directory=thunar.desktop", mimeapps)
        self.assertIn("x-scheme-handler/https=firefox.desktop", mimeapps)

        for path in (
            OVERLAY / "usr" / "share" / "xsessions" / "nautical-openbox.desktop",
            BIN_DIR / "nautical-openbox-session",
            BIN_DIR / "nautical-fallback-terminal",
            BIN_DIR / "nautical-fallback-diagnostics",
            BIN_DIR / "nautical-settings",
            LIB_DIR / "settings_backend.py",
            SKEL_CFG / "openbox" / "rc.xml",
            SKEL_CFG / "openbox" / "menu.xml",
            SKEL_CFG / "openbox" / "autostart",
            SKEL_CFG / "dunst" / "dunstrc",
            SKEL_CFG / "tint2" / "tint2rc",
            OVERLAY / "usr" / "share" / "themes" / "Nautical-Light" / "openbox-3" / "themerc",
            OVERLAY / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "nautical-settings.svg",
        ):
            self.assertTrue(path.is_file(), f"Missing required file: {path}")

    def test_settings_backend_visual_toggles_and_preservation(self) -> None:
        backend = load_python_module_from_path("nautical_settings_backend", LIB_DIR / "settings_backend.py")
        theme_mod = load_python_module_from_path("nautical_theme_mod", BIN_DIR / "nautical-theme")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            cache = root / "cache"
            state = root / "state"

            # Pre-existing unrelated user section in desktop-settings.toml must be preserved
            settings_path = backend.desktop_settings_path(cfg)
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(
                "# User custom note\n[user_custom]\nfoo = \"bar\"\n",
                encoding="utf-8",
                newline="\n",
            )

            backend.save_visual_settings(
                backend.VisualSettings(animations=False, transparency=False, reduced_motion=True),
                config_dir=cfg,
            )
            saved_text = settings_path.read_text(encoding="utf-8")
            self.assertIn("[user_custom]", saved_text)
            self.assertIn('foo = "bar"', saved_text)

            loaded = backend.load_visual_settings(cfg)
            self.assertFalse(loaded.animations)
            self.assertFalse(loaded.transparency)
            self.assertTrue(loaded.reduced_motion)

            # Generate theme files and verify Hyprland Lua + Waybar CSS respect toggles
            theme_mod.apply_theme(
                "twilight",
                themes_dir=THEMES_DIR,
                config_dir=cfg,
                cache_dir=cache,
                state_dir=state,
                reload_live=False,
            )
            hypr_lua = (cfg / "nautical" / "generated" / "hypr-theme.lua").read_text(encoding="utf-8")
            waybar_css = (cfg / "nautical" / "generated" / "waybar-theme.css").read_text(encoding="utf-8")
            kitty_conf = (cfg / "nautical" / "generated" / "kitty-theme.conf").read_text(encoding="utf-8")

            self.assertIn("blur_enabled = false", hypr_lua)
            self.assertIn("active_opacity = 1.00", hypr_lua)
            self.assertIn("animations_enabled = false", hypr_lua)
            self.assertIn("reduced_motion = true", hypr_lua)
            self.assertIn("transition: none;", waybar_css)
            self.assertIn("rgba(14, 31, 58, 1.00)", waybar_css)
            self.assertIn("background_opacity 1.00", kitty_conf)

            # Tool discovery works cleanly offline with an empty PATH
            tools = backend.discover_tools(session_type="wayland", search_path=str(root / "empty-bin"))
            keys = {t.key for t in tools}
            self.assertEqual(
                keys,
                {"displays", "audio", "network", "bluetooth", "printers", "assistant", "recovery", "handbook", "diagnostics"},
            )

    def test_svg_and_xml_files_parse_cleanly(self) -> None:
        xml_files = list(OVERLAY.rglob("*.svg")) + list(OVERLAY.rglob("*.xml"))
        self.assertGreaterEqual(len(xml_files), 10)
        for path in xml_files:
            with self.subTest(file=str(path.relative_to(ROOT))):
                tree = ET.parse(path)
                root = tree.getroot()
                self.assertIsNotNone(root.tag)
                if path.suffix == ".svg":
                    self.assertTrue(root.tag.endswith("svg"))
                    self.assertIn("viewBox", root.attrib)

    def test_json_and_jsonc_configs_valid(self) -> None:
        json_files = list(OVERLAY.rglob("*.json")) + list(OVERLAY.rglob("*.jsonc"))
        self.assertGreaterEqual(len(json_files), 2)
        for path in json_files:
            with self.subTest(file=str(path.relative_to(ROOT))):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsInstance(data, dict)

    def test_toml_files_valid_and_theme_parity(self) -> None:
        toml_files = list(OVERLAY.rglob("*.toml"))
        self.assertGreaterEqual(len(toml_files), 5)
        for path in toml_files:
            with self.subTest(file=str(path.relative_to(ROOT))):
                with path.open("rb") as fh:
                    parsed = tomllib.load(fh)
                self.assertIsInstance(parsed, dict)

        with (THEMES_DIR / "light.toml").open("rb") as fh:
            light = tomllib.load(fh)
        with (THEMES_DIR / "twilight.toml").open("rb") as fh:
            twilight = tomllib.load(fh)
        for section in ("meta", "typography", "geometry", "colors", "glass", "terminal"):
            self.assertEqual(set(light[section].keys()), set(twilight[section].keys()), f"Key mismatch in [{section}]")

    def test_css_rasi_lua_qml_conf_braces_balanced(self) -> None:
        targets = (
            list(OVERLAY.rglob("*.css"))
            + list(OVERLAY.rglob("*.rasi"))
            + list(OVERLAY.rglob("*.lua"))
            + list(OVERLAY.rglob("*.qml"))
            + list(OVERLAY.rglob("*.conf"))
        )
        self.assertGreaterEqual(len(targets), 12)
        for path in targets:
            with self.subTest(file=str(path.relative_to(ROOT))):
                text = path.read_text(encoding="utf-8")
                self.assertTrue(check_balanced_braces(text), f"Unbalanced braces in {path}")

    def test_desktop_entries_valid(self) -> None:
        desktop_files = list((OVERLAY / "usr" / "share" / "applications").glob("*.desktop"))
        self.assertGreaterEqual(len(desktop_files), 7)
        for path in desktop_files:
            with self.subTest(file=path.name):
                parser = configparser.ConfigParser(interpolation=None)
                parser.read(path, encoding="utf-8")
                self.assertIn("Desktop Entry", parser)
                entry = parser["Desktop Entry"]
                self.assertEqual(entry.get("Type"), "Application")
                self.assertTrue(entry.get("Name"))
                self.assertTrue(entry.get("Exec"))

        settings_parser = configparser.ConfigParser(interpolation=None)
        settings_parser.read(
            OVERLAY / "usr" / "share" / "applications" / "nautical-settings.desktop",
            encoding="utf-8",
        )
        self.assertEqual(settings_parser["Desktop Entry"].get("Exec"), "/usr/bin/nautical-settings")
        self.assertEqual(settings_parser["Desktop Entry"].get("Icon"), "nautical-settings")

    def test_python_scripts_compile(self) -> None:
        for script in (
            BIN_DIR / "nautical-theme",
            BIN_DIR / "nautical-shortcuts",
            BIN_DIR / "nautical-settings",
            LIB_DIR / "settings_backend.py",
        ):
            with self.subTest(script=script.name):
                with tempfile.TemporaryDirectory() as tmp:
                    cfile = Path(tmp) / f"{script.name}.pyc"
                    py_compile.compile(str(script), cfile=str(cfile), doraise=True)

    def test_shell_scripts_have_posix_shebang(self) -> None:
        for script_name in (
            "nautical-session-init",
            "nautical-launch-ui",
            "nautical-screenshot",
            "nautical-clipboard",
            "nautical-power-menu",
            "nautical-openbox-session",
            "nautical-fallback-terminal",
            "nautical-fallback-diagnostics",
        ):
            script = BIN_DIR / script_name
            with self.subTest(script=script_name):
                first_line = script.read_text(encoding="utf-8").splitlines()[0]
                self.assertEqual(first_line, "#!/usr/bin/env sh")

    def test_nautical_theme_cli_and_user_protection(self) -> None:
        mod = load_python_module_from_path("nautical_theme_mod_cli", BIN_DIR / "nautical-theme")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config"
            cache = root / "cache"
            state = root / "state"

            mod.apply_theme("light", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
            kitty_conf = cfg / "nautical" / "generated" / "kitty-theme.conf"
            custom_kitty = "# user custom kitty colors\nforeground #123456\n"
            kitty_conf.write_text(custom_kitty, encoding="utf-8", newline="\n")

            report = mod.apply_theme("twilight", themes_dir=THEMES_DIR, config_dir=cfg, cache_dir=cache, state_dir=state, reload_live=False)
            self.assertEqual(kitty_conf.read_text(encoding="utf-8"), custom_kitty)
            self.assertTrue(any("skipped (user modified)" in line for line in report))

        shortcuts_toml = OVERLAY / "usr" / "share" / "nautical" / "shortcuts.toml"
        proc = subprocess.run(
            [sys.executable, "-B", str(BIN_DIR / "nautical-shortcuts"), "--file", str(shortcuts_toml), "--print"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("nautical-settings", proc.stdout)

    def test_no_external_urls_or_analytics(self) -> None:
        url_re = re.compile(r"https?://", re.IGNORECASE)
        allowed_namespaces = (
            "http://www.w3.org/2000/svg",
            "http://openbox.org/3.4/rc",
            "http://openbox.org/3.4/menu",
            "http://www.w3.org/2001/XInclude",
        )
        hits: list[str] = []
        for path in OVERLAY.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for ns in allowed_namespaces:
                text = text.replace(ns, "")
            if url_re.search(text):
                hits.append(str(path.relative_to(ROOT)))
        self.assertEqual(hits, [], f"Unexpected external URLs found in overlay: {hits}")


if __name__ == "__main__":
    unittest.main()
