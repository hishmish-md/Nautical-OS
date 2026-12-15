"""Tests for safe, non-destructive local rsync backup planning and execution."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tempfile
import unittest

import _path  # noqa: F401
from nautical_recovery.backup import (
    assert_safe_rsync_argv,
    execute_rsync_backup,
    plan_rsync_backup,
)
from nautical_recovery.models import CommandResult


class BackupTests(unittest.TestCase):
    def test_plan_dry_run_is_non_destructive_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "home_docs"
            dst = root / "external_drive"
            src.mkdir()
            dst.mkdir()
            (src / "notes.md").write_text("hello arch", encoding="utf-8")

            plan = plan_rsync_backup(
                sources=[src],
                destination_root=dst,
                dry_run=True,
                now=datetime(2026, 12, 15, 13, 30, 0),
            )

            self.assertEqual(plan.backup_name, "nautical-backup-20261215-133000")
            self.assertIn("--ignore-existing", plan.argv)
            self.assertIn("--dry-run", plan.argv)
            for flag in plan.argv:
                self.assertFalse(flag.startswith("--delete"))
                self.assertNotEqual(flag, "--remove-source-files")

            sample_stdout = (
                ">f+++++++++ home_docs/notes.md\n"
                "Number of files: 2\n"
                "Total file size: 10 bytes\n"
            )
            res = execute_rsync_backup(
                plan,
                runner=lambda argv: CommandResult(tuple(argv), 0, sample_stdout, ""),
                which=lambda name: "/usr/bin/rsync" if name == "rsync" else None,
            )
            self.assertTrue(res.ok)
            self.assertEqual(res.files_listed, ("home_docs/notes.md",))
            # Dry-run MUST NOT create backup_dir
            self.assertFalse(plan.backup_dir.exists())

    def test_execute_real_run_creates_target_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            dst = root / "external"
            src.mkdir()
            dst.mkdir()

            plan = plan_rsync_backup(
                sources=[src],
                destination_root=dst,
                backup_name="manual-save-01",
                dry_run=False,
            )
            self.assertNotIn("--dry-run", plan.argv)
            self.assertIn("--ignore-existing", plan.argv)

            res = execute_rsync_backup(
                plan,
                runner=lambda argv: CommandResult(tuple(argv), 0, "", ""),
                which=lambda name: "/usr/bin/rsync" if name == "rsync" else None,
            )
            self.assertTrue(res.ok)
            self.assertTrue(plan.backup_dir.is_dir())

    def test_blocks_destination_inside_source_and_bad_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "home"
            nested = src / "backup_inside"
            nested.mkdir(parents=True)

            with self.assertRaises(ValueError):
                plan_rsync_backup(sources=[src], destination_root=nested)

            dst = root / "external"
            dst.mkdir()
            with self.assertRaises(ValueError):
                plan_rsync_backup(sources=[src], destination_root=dst, backup_name="../escape")

    def test_assert_safe_rsync_argv_blocks_destructive_flags(self) -> None:
        with self.assertRaises(ValueError):
            assert_safe_rsync_argv(["rsync", "-a", "--delete", "--ignore-existing", "a", "b"])
        with self.assertRaises(ValueError):
            assert_safe_rsync_argv(["rsync", "-a", "a", "b"])
        with self.assertRaises(ValueError):
            assert_safe_rsync_argv(["rsync", "-a", "--ignore-existing", "--remove-source-files", "a", "b"])


if __name__ == "__main__":
    unittest.main()
