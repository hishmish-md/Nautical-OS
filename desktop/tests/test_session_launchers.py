"""Exercise menu routes with fake launchers and a private clipboard fixture."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

OVERLAY = Path(__file__).resolve().parents[1] / "overlay"
BIN = OVERLAY / "usr/bin"

# Each helper runs inside a PATH containing only these scripts and Python.
# Never invoke a system clipboard client, graphical application or display.
STUB = r'''
import json
import os
import sys
from pathlib import Path

name = Path(sys.argv[0]).name
args = sys.argv[1:]
with Path("calls").open("a") as fh:
    print(name, *args, file=fh)
if name == "nautical-clipboard-service":
    if args == ["status"]:
        print(os.environ.get("STATUS", '{"enabled":true}'))
    elif args == ["db-path"]:
        print(Path("db").absolute())
    else:
        sys.exit(4)
elif name == "fuzzel" or name == "rofi":
    rows = sys.stdin.read().splitlines()
    Path("menu").write_text("\n".join(rows))
    pick = int(os.environ.get("PICK", "0"))
    if pick < 0:
        sys.exit(1)
    print(rows[pick])
elif name == "cliphist":
    assert args[:2] == ["-db-path", str(Path("db").absolute())]
    if args[2] == "list":
        print("5\tClear Nautical Clipboard History")
        print("6\tManage or clear clipboard history")
    elif args[2] == "decode":
        print(sys.stdin.read().strip().split("\t", 1)[1])
    else:
        sys.exit(7)
elif name == "wl-copy":
    Path("output").write_text(sys.stdin.read().strip())
elif name != "nautical-settings":
    sys.exit(9)
'''


@unittest.skipUnless(os.name == "posix", "Uses POSIX shell and executable fixtures")
class SessionLauncherTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {
            "HOME": tmp.name, "PATH": tmp.name, "PYTHONDONTWRITEBYTECODE": "1",
            "XDG_SESSION_TYPE": "wayland", "DISPLAY": ":fixture", "WAYLAND_DISPLAY": "test",
        }
        for name in ("nautical-settings", "nautical-clipboard-service", "fuzzel", "rofi", "cliphist", "wl-copy"):
            stub = self.home / name
            stub.write_text(f"#!{sys.executable}\n" + STUB, encoding="utf-8")
            stub.chmod(0o700)
        (self.home / "python3").symlink_to(sys.executable)
        (self.home / "db").touch()

    def launch(self, program, *args, **env):
        (self.home / "calls").write_text("")
        runner = "/bin/sh" if program == "nautical-clipboard" else sys.executable
        result = subprocess.run(
            [runner, BIN / program, *args], cwd=self.home, env={**self.env, **env},
            check=True, timeout=10, capture_output=True, text=True,
        )
        self.assertEqual(result.stderr, "")
        return (self.home / "calls").read_text().splitlines(), result.stdout

    def test_x11_routes_to_settings_without_reading_the_clipboard(self):
        for wayland_display in ("", "stale-socket"):
            x11 = dict(XDG_SESSION_TYPE="x11", WAYLAND_DISPLAY=wayland_display)
            calls, _ = self.launch("nautical-clipboard", **x11)
            self.assertEqual(calls, ["nautical-settings --page privacy"])
            calls, _ = self.launch("nautical-shortcuts", **x11)
            self.assertEqual(calls, ["nautical-settings --page hotkeys"])

    def test_explicit_shortcut_file_and_print_still_work(self):
        path = OVERLAY / "usr/share/nautical/shortcuts.toml"
        calls, output = self.launch("nautical-shortcuts", "--print", "--file", path,
                                    XDG_SESSION_TYPE="x11", WAYLAND_DISPLAY="")
        self.assertEqual(calls, [])
        self.assertIn("SUPER + 1..9", output)
        self.assertNotIn("Ctrl+Alt+T", output)
        calls, _ = self.launch("nautical-shortcuts", "--file", path)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("fuzzel --dmenu"))
        self.assertIn("SUPER + Return", (self.home / "menu").read_text())
        calls, _ = self.launch("nautical-shortcuts", "--file", path, XDG_SESSION_TYPE="x11")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("rofi -dmenu"))

    def test_disabled_or_invalid_history_never_requests_db_path(self):
        for status in ('{"enabled":false}', '{"enabled":"false"}', "invalid"):
            calls, _ = self.launch("nautical-clipboard", STATUS=status)
            self.assertEqual(calls[0], "nautical-clipboard-service status")
            self.assertEqual(calls[-1], "nautical-settings --page privacy")
            self.assertNotIn("nautical-clipboard-service db-path", calls)
        calls, _ = self.launch("nautical-clipboard", STATUS='{"enabled":false}', PICK="1")
        self.assertFalse(any("settings" in line for line in calls))

    def test_history_actions_are_not_triggered_by_copied_text(self):
        for index, value in enumerate(("Clear Nautical Clipboard History", "Manage or clear clipboard history"), 1):
            calls, _ = self.launch("nautical-clipboard", PICK=str(index))
            self.assertEqual((self.home / "output").read_text(), value)
            self.assertNotIn("nautical-clipboard-service clear", calls)
            self.assertNotIn("nautical-settings --page privacy", calls)

    def test_manage_requires_settings_and_cancel_does_nothing(self):
        calls, _ = self.launch("nautical-clipboard")
        self.assertEqual(calls[-1], "nautical-settings --page privacy")
        self.assertNotIn("nautical-clipboard-service clear", calls)
        calls, _ = self.launch("nautical-clipboard", PICK="-1")
        self.assertNotIn("nautical-settings --page privacy", calls)
        self.assertFalse((self.home / "output").exists())


if __name__ == "__main__":
    unittest.main()
