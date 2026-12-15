"""Synthetic unit tests for tools/launcher/launcher.py.

Runs with no visible UI, no Tk root, and no external launch actions.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

import launcher


def _build_synthetic_release(base: Path, *, include_optional: bool = True) -> tuple[Path, Path]:
    release = base / "Nautical Release"
    workspace = release / "Details" / "Workspace"
    workspace.mkdir(parents=True)

    script = workspace / "Launcher.py"
    script.write_text("# synthetic launcher\n", encoding="utf-8")

    files = [
        release / "Try Nautical.cmd",
        release / "Open Installer.cmd",
        release / "Start Here.html",
    ]
    if include_optional:
        files.extend(
            [
                workspace / "Practice Nautical.cmd",
                workspace / "GPU Console.cmd",
                release / "Nautical Tour.html",
                release / "Verify Release.cmd",
            ]
        )
    for item in files:
        item.write_text("synthetic\n", encoding="utf-8")
    return release, script


class _FakeStat:
    def __init__(
        self,
        *,
        mode: int,
        nlink: int = 1,
        reparse_tag: int = 0,
        file_attributes: int = 0,
    ) -> None:
        self.st_mode = mode
        self.st_nlink = nlink
        self.st_reparse_tag = reparse_tag
        self.st_file_attributes = file_attributes


class _FakeCanvas:
    def __init__(self) -> None:
        self.ops: list[tuple[str, tuple, dict]] = []

    def delete(self, *args, **kwargs) -> None:
        self.ops.append(("delete", args, kwargs))

    def create_rectangle(self, *args, **kwargs) -> None:
        self.ops.append(("rectangle", args, kwargs))

    def create_line(self, *args, **kwargs) -> None:
        self.ops.append(("line", args, kwargs))

    def create_oval(self, *args, **kwargs) -> None:
        self.ops.append(("oval", args, kwargs))

    def create_polygon(self, *args, **kwargs) -> None:
        self.ops.append(("polygon", args, kwargs))

    def create_arc(self, *args, **kwargs) -> None:
        self.ops.append(("arc", args, kwargs))

    def create_text(self, *args, **kwargs) -> None:
        self.ops.append(("text", args, kwargs))


class PlatformAndArgsTests(unittest.TestCase):
    def test_rejects_non_windows(self) -> None:
        with self.assertRaises(launcher.LauncherError) as ctx:
            launcher.require_windows(platform_name="linux", os_name="posix")
        self.assertNotIn(":", str(ctx.exception))
        self.assertNotIn(";", str(ctx.exception))

    def test_rejects_extra_cli_args(self) -> None:
        with self.assertRaises(launcher.LauncherError):
            launcher.check_no_extra_args(["--folder", "C:/Temp"])
        self.assertEqual(launcher.main(["unexpected"]), 2)

    def test_main_refuses_non_windows_before_ui(self) -> None:
        with mock.patch.object(launcher.sys, "platform", "linux"):
            self.assertEqual(launcher.main([]), 1)


class PlacementAndAllowlistTests(unittest.TestCase):
    def test_resolves_valid_fixed_placement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            found = launcher.resolve_release_root(
                script,
                platform_name="win32",
                os_name=os.name,
            )
            self.assertEqual(found, release.absolute())

    def test_rejects_wrong_placement_and_unc_and_parent_refs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wrong_dir = base / "Nautical Release" / "Details" / "Launcher.py"
            wrong_dir.parent.mkdir(parents=True)
            wrong_dir.write_text("# wrong\n", encoding="utf-8")
            with self.assertRaises(launcher.LauncherError):
                launcher.resolve_release_root(wrong_dir, platform_name="win32", os_name=os.name)

            wrong_name = base / "Nautical Release" / "Details" / "Workspace" / "Other.py"
            wrong_name.parent.mkdir(parents=True, exist_ok=True)
            wrong_name.write_text("# wrong\n", encoding="utf-8")
            with self.assertRaises(launcher.LauncherError):
                launcher.resolve_release_root(wrong_name, platform_name="win32", os_name=os.name)

            with self.assertRaises(launcher.LauncherError):
                launcher.resolve_release_root(
                    Path(r"\\server\share\Release\Details\Workspace\Launcher.py"),
                    platform_name="win32",
                    os_name="nt",
                )

            with self.assertRaises(launcher.LauncherError):
                launcher.resolve_release_root(
                    base / "Nautical Release" / "Details" / ".." / "Details" / "Workspace" / "Launcher.py",
                    platform_name="win32",
                    os_name=os.name,
                )

    def test_launches_each_allowlisted_destination_with_single_arg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)

            expected = {
                "try_desktop": root / "Try Nautical.cmd",
                "installer": root / "Open Installer.cmd",
                "practice": root / "Details" / "Workspace" / "Practice Nautical.cmd",
                "gpu_console": root / "Details" / "Workspace" / "GPU Console.cmd",
                "guide": root / "Start Here.html",
                "tour": root / "Nautical Tour.html",
                "verify": root / "Verify Release.cmd",
                "folder": root,
            }
            self.assertEqual(set(launcher.ACTIONS_BY_KEY.keys()), set(expected.keys()))

            for key, expected_path in expected.items():
                calls: list[tuple[tuple, dict]] = []

                def fake_start(*args, **kwargs) -> None:
                    calls.append((args, kwargs))

                launched = launcher.launch_action(
                    root,
                    key,
                    starter=fake_start,
                    platform_name="win32",
                    os_name=os.name,
                )
                self.assertEqual(launched, expected_path)
                self.assertEqual(calls, [((os.fspath(expected_path),), {})])

    def test_installer_needs_the_preview_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, _ = _build_synthetic_release(Path(tmp))
            preview = root / "Try Nautical.cmd"
            for remove in (False, True):
                if remove:
                    preview.unlink()
                else:
                    preview.write_bytes(b"")
                options = dict(platform_name="win32", os_name=os.name)
                statuses = launcher.inspect_release_actions(root, **options)
                self.assertFalse(statuses["try_desktop"][0])
                self.assertFalse(statuses["installer"][0])
                self.assertTrue(statuses["guide"][0])
                with self.assertRaises(launcher.LauncherError):
                    launcher.launch_action(root, "installer", starter=self.fail, **options)

    def test_rejects_unknown_action_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)
            with self.assertRaises(launcher.LauncherError):
                launcher.launch_action(
                    root,
                    "VM login.txt",
                    starter=lambda _p: None,
                    platform_name="win32",
                    os_name=os.name,
                )

    def test_inspect_marks_missing_optional_targets_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp), include_optional=False)
            before = sorted(p.relative_to(release).as_posix() for p in release.rglob("*"))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)
            statuses = launcher.inspect_release_actions(root, platform_name="win32", os_name=os.name)
            after = sorted(p.relative_to(release).as_posix() for p in release.rglob("*"))

            self.assertEqual(before, after)
            self.assertTrue(statuses["try_desktop"][0])
            self.assertTrue(statuses["installer"][0])
            self.assertTrue(statuses["guide"][0])
            self.assertTrue(statuses["folder"][0])
            self.assertFalse(statuses["practice"][0])
            self.assertFalse(statuses["gpu_console"][0])
            self.assertFalse(statuses["tour"][0])
            self.assertFalse(statuses["verify"][0])

    def test_launch_handles_os_error_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)

            def failing_start(_path: str) -> None:
                raise OSError("simulated failure")

            with self.assertRaises(launcher.LauncherError) as ctx:
                launcher.launch_action(
                    root,
                    "try_desktop",
                    starter=failing_start,
                    platform_name="win32",
                    os_name=os.name,
                )
            self.assertNotIn(":", str(ctx.exception))
            self.assertNotIn(";", str(ctx.exception))


class ReparseAndNodeValidationTests(unittest.TestCase):
    def test_rejects_reparse_point_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)
            target = root / "Try Nautical.cmd"
            real_lstat = Path.lstat

            def fake_lstat(self_path: Path):
                if self_path == target:
                    return _FakeStat(mode=stat.S_IFREG | 0o644, reparse_tag=0xA000000C)
                return real_lstat(self_path)

            with mock.patch.object(Path, "lstat", fake_lstat):
                with self.assertRaises(launcher.LauncherError):
                    launcher.resolve_action_target(root, "try_desktop", platform_name="win32", os_name=os.name)

    def test_rejects_reparse_point_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)
            workspace = root / "Details" / "Workspace"
            real_lstat = Path.lstat

            def fake_lstat(self_path: Path):
                if self_path == workspace:
                    return _FakeStat(mode=stat.S_IFDIR | 0o755, file_attributes=0x400)
                return real_lstat(self_path)

            with mock.patch.object(Path, "lstat", fake_lstat):
                with self.assertRaises(launcher.LauncherError):
                    launcher.resolve_action_target(root, "practice", platform_name="win32", os_name=os.name)

    def test_rejects_directory_where_regular_file_expected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)
            target = root / "Try Nautical.cmd"
            target.unlink()
            target.mkdir()
            with self.assertRaises(launcher.LauncherError):
                launcher.resolve_action_target(root, "try_desktop", platform_name="win32", os_name=os.name)

    def test_rejects_hardlinked_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            release, script = _build_synthetic_release(Path(tmp))
            root = launcher.resolve_release_root(script, platform_name="win32", os_name=os.name)
            target = root / "Try Nautical.cmd"
            real_lstat = Path.lstat

            def fake_lstat(self_path: Path):
                if self_path == target:
                    return _FakeStat(mode=stat.S_IFREG | 0o644, nlink=2)
                return real_lstat(self_path)

            with mock.patch.object(Path, "lstat", fake_lstat):
                with self.assertRaises(launcher.LauncherError):
                    launcher.resolve_action_target(root, "try_desktop", platform_name="win32", os_name=os.name)


class CopyAndStaticAuditTests(unittest.TestCase):
    def test_no_colons_or_semicolons_in_user_copy(self) -> None:
        texts = [
            launcher.WINDOW_TITLE,
            launcher.HEADER_TITLE,
            launcher.HEADER_SUBTITLE,
            launcher.OTHER_MODES_HEADING,
            launcher.READY_STATUS,
            launcher.MISSING_CORE_WARNING,
            *launcher.GUIDANCE_LINES,
        ]
        for spec in launcher.ALL_ACTIONS:
            texts.extend([spec.label, spec.button_text, spec.tag, spec.summary])

        for item in texts:
            self.assertNotIn(":", item, f"Colon found in copy: {item!r}")
            self.assertNotIn(";", item, f"Semicolon found in copy: {item!r}")

    def test_static_security_invariants(self) -> None:
        source_path = Path(launcher.__file__)
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source)

        forbidden_imports = {"subprocess", "socket", "urllib", "http", "webbrowser", "shutil"}
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])

        self.assertTrue(imported.isdisjoint(forbidden_imports), f"Forbidden imports: {imported & forbidden_imports}")
        self.assertNotIn("VM login.txt", source)

    def test_header_drawing_uses_canvas_primitives_without_tk(self) -> None:
        wide = _FakeCanvas()
        launcher._draw_header(wide, 760, 96)
        kinds_wide = {op[0] for op in wide.ops}
        self.assertTrue({"rectangle", "line", "oval", "polygon", "arc", "text"} <= kinds_wide)

        narrow = _FakeCanvas()
        launcher._draw_header(narrow, 500, 96)
        kinds_narrow = {op[0] for op in narrow.ops}
        self.assertNotIn("arc", kinds_narrow)
        self.assertIn("polygon", kinds_narrow)

    def test_blend_hex_bounds(self) -> None:
        self.assertEqual(launcher._blend_hex((11, 30, 57), (33, 81, 138), 0.0), "#0b1e39")
        self.assertEqual(launcher._blend_hex((11, 30, 57), (33, 81, 138), 1.0), "#21518a")


if __name__ == "__main__":
    unittest.main()
