"""Tests for read-only backup browsing and non-destructive restore to NEW paths."""

from __future__ import annotations

from pathlib import Path
from unittest import mock
import os
import stat
import tempfile
import unittest

import _path  # noqa: F401
from nautical_recovery.restore import (
    execute_restore,
    list_backup_entries,
    plan_restore,
)


def _try_symlink(src: Path, dst: Path) -> bool:
    try:
        os.symlink(src, dst)
        return True
    except (OSError, NotImplementedError):
        return False


class RestoreTests(unittest.TestCase):
    def test_read_only_list_and_non_destructive_restore_to_new_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "backup-2026"
            (backup / "Documents").mkdir(parents=True)
            (backup / "Documents" / "report.txt").write_text("nautical data", encoding="utf-8")
            (backup / "config.ini").write_text("[ui]\ntheme=twilight\n", encoding="utf-8")

            entries = list_backup_entries(backup)
            self.assertEqual([e.relative_path for e in entries], ["Documents", "config.ini"])
            self.assertTrue(entries[0].is_dir)
            self.assertFalse(entries[1].is_dir)

            dest = root / "restored-new"
            plan = plan_restore(
                backup_root=backup,
                selected_relative_paths=["Documents", "config.ini"],
                destination_dir=dest,
            )
            self.assertTrue(plan.is_safe)
            self.assertEqual(plan.file_count, 2)
            self.assertEqual(plan.dir_count, 1)
            # Preview must not write anything
            self.assertFalse(dest.exists())

            res = execute_restore(plan)
            self.assertTrue(res.ok)
            self.assertEqual(len(res.restored_files), 2)
            self.assertEqual(len(res.restored_dirs), 1)
            self.assertEqual(
                (dest / "Documents" / "report.txt").read_text(encoding="utf-8"),
                "nautical data",
            )
            self.assertEqual(
                (dest / "config.ini").read_text(encoding="utf-8"),
                "[ui]\ntheme=twilight\n",
            )

    def test_restores_empty_top_dir_and_mixed_rust_target_nested_empty_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "backup"
            (backup / "empty_top").mkdir(parents=True)
            (backup / "workbench" / "src").mkdir(parents=True)
            (backup / "workbench" / "target" / "debug" / ".fingerprint").mkdir(parents=True)
            (backup / "workbench" / "target" / "debug" / "incremental" / "empty_leaf").mkdir(parents=True)
            (backup / "workbench" / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
            bin_file = backup / "workbench" / "target" / "debug" / "workbench"
            bin_file.write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"payload" * 16)
            fixed_mtime_ns = 1_700_000_000_000_000_000
            os.utime(bin_file, ns=(fixed_mtime_ns, fixed_mtime_ns))
            if os.name == "posix":
                os.chmod(bin_file, 0o755)

            dest = root / "restored-rust"
            # Include duplicate nested selections to verify deduplication
            plan = plan_restore(
                backup_root=backup,
                selected_relative_paths=[
                    "empty_top",
                    "workbench",
                    "workbench/src/main.rs",
                    "workbench/target/debug/.fingerprint",
                ],
                destination_dir=dest,
            )
            self.assertTrue(plan.is_safe)
            self.assertEqual(plan.file_count, 2)
            # empty_top, workbench, src, target, debug, .fingerprint, incremental, empty_leaf = 8 dirs
            self.assertEqual(plan.dir_count, 8)
            self.assertEqual(len(plan.items), 10)

            res = execute_restore(plan)
            self.assertTrue(res.ok)
            self.assertEqual(len(res.restored_files), 2)
            self.assertEqual(len(res.restored_dirs), 8)
            self.assertTrue((dest / "empty_top").is_dir())
            self.assertTrue((dest / "workbench" / "target" / "debug" / ".fingerprint").is_dir())
            self.assertTrue((dest / "workbench" / "target" / "debug" / "incremental" / "empty_leaf").is_dir())

            restored_bin = dest / "workbench" / "target" / "debug" / "workbench"
            self.assertEqual(restored_bin.read_bytes(), bin_file.read_bytes())
            self.assertEqual(int(restored_bin.stat().st_mtime), int(fixed_mtime_ns // 1_000_000_000))
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(restored_bin.stat().st_mode), 0o755)

    def test_refuses_to_overwrite_existing_target_file_at_preview_and_execute(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "backup"
            backup.mkdir()
            (backup / "notes.txt").write_text("from backup", encoding="utf-8")

            dest = root / "existing_dest"
            dest.mkdir()
            (dest / "notes.txt").write_text("original live file", encoding="utf-8")

            plan = plan_restore(
                backup_root=backup,
                selected_relative_paths=["notes.txt"],
                destination_dir=dest,
            )
            self.assertFalse(plan.is_safe)
            self.assertTrue(any("already exists" in c for c in plan.conflicts))

            res = execute_restore(plan)
            self.assertFalse(res.ok)
            self.assertEqual((dest / "notes.txt").read_text(encoding="utf-8"), "original live file")

            # Now test post-preview race: target appears AFTER preview was safe
            dest2 = root / "race_dest"
            plan2 = plan_restore(
                backup_root=backup,
                selected_relative_paths=["notes.txt"],
                destination_dir=dest2,
            )
            self.assertTrue(plan2.is_safe)
            dest2.mkdir()
            (dest2 / "notes.txt").write_text("created after preview", encoding="utf-8")

            res2 = execute_restore(plan2)
            self.assertFalse(res2.ok)
            self.assertTrue(any("Refused to overwrite" in e for e in res2.errors))
            self.assertEqual((dest2 / "notes.txt").read_text(encoding="utf-8"), "created after preview")

    def test_source_removed_after_preview_reports_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "backup"
            backup.mkdir()
            f = backup / "ephemeral.txt"
            f.write_text("temp", encoding="utf-8")

            plan = plan_restore(backup, ["ephemeral.txt"], root / "out")
            self.assertTrue(plan.is_safe)
            f.unlink()

            res = execute_restore(plan)
            self.assertFalse(res.ok)
            self.assertEqual(len(res.restored_files), 0)
            self.assertTrue(res.errors)

    def test_unsupported_symlink_and_special_file_reported_transparently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "backup"
            (backup / "mix").mkdir(parents=True)
            (backup / "mix" / "real.txt").write_text("ok", encoding="utf-8")
            fake_link = backup / "mix" / "link_entry"
            fake_fifo = backup / "mix" / "pipe_entry"
            fake_link.write_text("placeholder", encoding="utf-8")
            fake_fifo.write_text("placeholder", encoding="utf-8")

            real_lstat = os.lstat

            class _FakeEntry:
                def __init__(self, real_entry):
                    self._e = real_entry
                    self.name = real_entry.name
                    self.path = real_entry.path

                def stat(self, *, follow_symlinks=True):
                    st = self._e.stat(follow_symlinks=follow_symlinks)
                    if self.name == "link_entry":
                        return mock.MagicMock(st_mode=stat.S_IFLNK | 0o777, st_size=0)
                    if self.name == "pipe_entry":
                        return mock.MagicMock(st_mode=stat.S_IFIFO | 0o600, st_size=0)
                    return st

            real_scandir = os.scandir

            def patched_scandir(path):
                cm = real_scandir(path)

                class _Wrap:
                    def __enter__(self_inner):
                        return [_FakeEntry(e) for e in cm.__enter__()]

                    def __exit__(self_inner, *args):
                        return cm.__exit__(*args)

                return _Wrap()

            with mock.patch("nautical_recovery.restore.os.scandir", side_effect=patched_scandir):
                plan = plan_restore(backup, ["mix"], root / "out")

            self.assertTrue(plan.is_safe)
            self.assertEqual(plan.file_count, 1)
            self.assertEqual(plan.dir_count, 1)
            self.assertEqual(len(plan.unsupported), 2)
            self.assertTrue(any("symlink" in u.lower() for u in plan.unsupported))
            self.assertTrue(any("fifo" in u.lower() for u in plan.unsupported))

            # Verify parent symlink rejection when OS allows creating symlinks
            sym_parent = root / "sym_backup"
            if _try_symlink(backup, sym_parent):
                with self.assertRaises(ValueError):
                    plan_restore(sym_parent, ["mix"], root / "out2")

            _ = real_lstat  # keep linter happy

    def test_rejects_path_traversal_and_dest_inside_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "backup"
            backup.mkdir()
            (backup / "a.txt").write_text("ok", encoding="utf-8")

            with self.assertRaises(ValueError):
                list_backup_entries(backup, subpath="../")

            with self.assertRaises(ValueError):
                plan_restore(backup, ["../secret.txt"], root / "out")

            with self.assertRaises(ValueError):
                plan_restore(backup, ["a.txt"], backup / "subdir")


if __name__ == "__main__":
    unittest.main()
