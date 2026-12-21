"""Exercise menu routes with fake launchers and a private clipboard fixture."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

OVERLAY = Path(__file__).resolve().parents[1] / "overlay"
BIN = OVERLAY / "usr/bin"

# Exercise the real shell control flow, including on the Windows build host.
SHELL = Path("/bin/bash") if os.name == "posix" else Path(
    os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/bin/bash.exe"


@unittest.skipUnless(SHELL.is_file(), "Requires Bash for the shell fixtures")
class SessionStartTest(unittest.TestCase):
    def test_waybar_resamples_external_source_changes_without_toggling(self):
        config = OVERLAY / "etc/skel/.config/waybar/config.jsonc"
        voice = json.loads(config.read_text(encoding="utf-8"))["custom/voice"]
        # Simulate consecutive scheduler ticks. Only the fake default source
        # changes between readings, with no Waybar click or keyboard signal.
        mocks = r"""
            wpctl() {
                [ "$*" = 'get-volume @DEFAULT_AUDIO_SOURCE@' ] || exit 2
                [ "$LC_ALL" = C ] || exit 3
                case "$source" in
                    absent) return 1 ;;
                    muted) echo 'Volume: 0.50 [MUTED]' ;;
                    connected) echo 'Volume: 0.50' ;;
                esac
            }
            for source in absent connected muted connected absent; do
        """
        probe = mocks + voice["exec"] + "\n echo; done"
        result = subprocess.run(
            [SHELL, "--noprofile", "--norc", "-c", probe],
            env={**os.environ, "LC_ALL": "POSIX"}, capture_output=True, text=True,
            encoding="utf-8", check=True, timeout=5,
        )
        self.assertEqual([json.loads(line)["class"] for line in result.stdout.splitlines()],
                         ["unavailable", "ready", "muted", "ready", "unavailable"])

    def test_waybar_handles_missing_microphone_without_claiming_voice_is_ready(self):
        config = OVERLAY / "etc/skel/.config/waybar/config.jsonc"
        voice = json.loads(config.read_text(encoding="utf-8"))["custom/voice"]
        mocks = r"""
            wpctl() { [ "$MIC" != unavailable ] || return 1
                if [ "$1" = get-volume ]; then
                    if [ "$MIC" = muted ]; then echo 'Volume: 0.25 [MUTED]'; else echo 'Volume: 0.25'; fi
                fi
            }
            pkill() { echo refresh; }
            pavucontrol() { echo mixer; }
        """
        for state in ("unavailable", "muted", "ready"):
            with self.subTest(state=state):
                def execute(action):
                    return subprocess.run(
                        [SHELL, "--noprofile", "--norc", "-c", mocks + voice[action]],
                        env={**os.environ, "MIC": state}, capture_output=True, text=True,
                        encoding="utf-8", check=True, timeout=5,
                    ).stdout.strip()
                self.assertEqual(json.loads(execute("exec"))["class"], state)
                self.assertEqual(execute("on-click-right"), "mixer" if state == "unavailable" else "refresh")

    def test_wallpaper_failure_does_not_block_remaining_desktop_startup(self):
        init = (BIN / "nautical-session-init").read_text(encoding="utf-8")
        init = init.replace("/usr/bin/nautical-wallpaper", "/bin/sh ./wallpaper")
        # The fallback deliberately waits for the next Hyprland startup step.
        # A foreground exec deadlocks here until the fixture's bounded timeout.
        wallpaper = """
            for n in 1 2 3 4 5 6 7 8 9 10; do
                if [ -f continued ]; then echo ok > result; exit 0; fi
                sleep 0.1
            done
            echo blocked > result
        """
        for failure in ("import-environment", "restart", "none"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "wallpaper").write_text(wallpaper, newline="\n")
                (root / "init").write_text(init, newline="\n")
                test = r"""
                    export HOME="$PWD" XDG_CONFIG_HOME="$PWD/config" XDG_STATE_HOME="$PWD/state"
                    export HYPRLAND_INSTANCE_SIGNATURE=fixture WAYLAND_DISPLAY=fixture
                    systemctl() { echo "$2" >> calls; [ "$2" != "$FAIL" ]; }
                    nautical-theme() { :; }
                    nautical-theme-schedule() { :; }
                    ( . ./init ) || exit 1
                    : >continued
                    [ "$FAIL" != none ] || exit 0
                    for n in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
                        [ ! -s result ] || exit 0
                        sleep 0.1
                    done
                    exit 2
                """
                subprocess.run([SHELL, "--noprofile", "--norc", "-c", test], cwd=root, check=True, timeout=6,
                               env={**os.environ, "FAIL": failure}, capture_output=True)
                self.assertTrue((root / "continued").exists())
                expected = ["start", "import-environment"]
                if failure != "import-environment":
                    expected.append("restart")
                self.assertEqual((root / "calls").read_text().splitlines(), expected)
                if failure == "none":
                    self.assertFalse((root / "result").exists())
                else:
                    self.assertEqual((root / "result").read_text().strip(), "ok")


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
elif name == "hyprctl":
    if args == ["-j", "activewindow"]:
        print(os.environ["WINDOW"])
elif name == "slurp":
    print(os.environ.get("REGION", ""))
elif name == "grim":
    Path(args[-1]).write_text("sample")
    if os.environ.get("GRIM_FAIL"):
        sys.exit(1)
elif name not in ("nautical-settings", "notify-send"):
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
        for name in ("nautical-settings", "nautical-clipboard-service", "fuzzel", "rofi", "cliphist",
                     "wl-copy", "hyprctl", "grim", "slurp", "notify-send"):
            stub = self.home / name
            stub.write_text(f"#!{sys.executable}\n" + STUB, encoding="utf-8")
            stub.chmod(0o700)
        (self.home / "python3").symlink_to(sys.executable)
        (self.home / "db").touch()

    def launch(self, program, *args, **env):
        (self.home / "calls").write_text("")
        runner = sys.executable if program == "nautical-shortcuts" else "/bin/sh"
        script = BIN / program
        if program == "nautical-power-menu":
            # Model guest and bare metal independently of the test machine.
            code = script.read_text(encoding="utf-8").replace(
                "/run/systemd/sleep.conf.d/60-nautical-virtio.conf", str(self.home / "virtio.conf"))
            script = self.home / "power-menu"
            script.write_text(code, encoding="utf-8")
        result = subprocess.run(
            [runner, script, *args], cwd=self.home, env={**self.env, **env},
            check=True, timeout=10, capture_output=True, text=True,
        )
        self.assertEqual(result.stderr, "")
        return (self.home / "calls").read_text().splitlines(), result.stdout

    def test_screenshot_respects_capture_scope_and_preserves_previous_files(self):
        for binary in ("mkdir", "mktemp", "date", "rm"):
            (self.home / binary).symlink_to(shutil.which(binary))
        dest = self.home / "Pictures/Screenshots"
        for raw in ("{}", "not json", '{"at":[0,0],"size":[0,20]}'):
            with self.assertRaises(subprocess.CalledProcessError):
                self.launch("nautical-screenshot", "window", WINDOW=raw)
            self.assertNotIn("grim ", (self.home / "calls").read_text())
        self.assertFalse(dest.exists())
        calls, _ = self.launch("nautical-screenshot", "window",
                               WINDOW='{"at":[-30,20],"size":[320,240]}')
        self.assertTrue(any(c.startswith("grim -g -30,20 320x240 ") for c in calls))
        self.assertIn("wl-copy --type image/png", calls)
        calls, _ = self.launch("nautical-screenshot", "region", REGION="4,7 640x480")
        self.assertTrue(any(c.startswith("grim -g 4,7 640x480 ") for c in calls))
        calls, _ = self.launch("nautical-screenshot", "region")
        self.assertEqual(calls, ["slurp"])
        calls, _ = self.launch("nautical-screenshot", "screen")
        self.assertTrue(calls[0].startswith(f"grim {dest}/"))
        with self.assertRaises(subprocess.CalledProcessError):
            self.launch("nautical-screenshot", "screen", GRIM_FAIL="1")
        self.assertNotIn("wl-copy", (self.home / "calls").read_text())
        files = list(dest.glob("*.png"))
        self.assertEqual(len(files), 3)
        self.assertTrue(all(p.stat().st_mode & 0o077 == 0 for p in files))

    def test_logout_uses_hyprland_dispatcher(self):
        (self.home / "cat").symlink_to(shutil.which("cat"))
        calls, _ = self.launch("nautical-power-menu", PICK="3", HYPRLAND_INSTANCE_SIGNATURE="test")
        self.assertEqual(calls[-1], "hyprctl dispatch hl.dsp.exit()")
        self.assertIn("Suspend", (self.home / "menu").read_text())
        (self.home / "virtio.conf").touch()
        calls, _ = self.launch("nautical-power-menu", PICK="2", HYPRLAND_INSTANCE_SIGNATURE="test")
        self.assertEqual(calls[-1], "hyprctl dispatch hl.dsp.exit()")
        menu = (self.home / "menu").read_text()
        self.assertIn("Pause on host", menu)
        self.assertNotIn("Suspend", menu)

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
        self.assertIn("SUPER + Shift + S or Print", output)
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
