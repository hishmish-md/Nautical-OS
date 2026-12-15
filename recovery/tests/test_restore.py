"""Tests for read-only backup browsing and non-destructive restore to NEW paths."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import _path  # noqa: F401
from nautical_recovery.restore import (
    execute_restore,
    list_backup_entries,
    plan_restore,
)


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
            self.assertEqual(len(plan.items), 2)
            # Preview must not write anything
            self.assertFalse(dest.exists())

            res = execute_restore(plan)
            self.assertTrue(res.ok)
            self.assertEqual(len(res.restored_paths), 2)
            self.assertEqual(
                (dest / "Documents" / "report.txt").read_text(encoding="utf-8"),
                "nautical data",
            )
            self.assertEqual(
                (dest / "config.ini").read_text(encoding="utf-8"),
                "[ui]\ntheme=twilight\n",
            )

    def test_refuses_to_overwrite_existing_target_file(self) -> None:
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
            # Original file MUST remain untouched
            self.assertEqual((dest / "notes.txt").read_text(encoding="utf-8"), "original live file")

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
