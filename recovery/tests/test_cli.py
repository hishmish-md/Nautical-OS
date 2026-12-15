"""Tests for the Nautical Recovery CLI helper and GUI import safety."""

from __future__ import annotations

from pathlib import Path
import io
import json
import tempfile
import unittest

import _path  # noqa: F401
from nautical_recovery.cli import run_cli
from nautical_recovery.models import CommandResult


class CliTests(unittest.TestCase):
    def test_status_and_checklist_commands(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        rc = run_cli(
            ["status", "--json"],
            runner=lambda argv: CommandResult(tuple(argv), 1, "", ""),
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertIn("esp_covered_by_root_snapshot", payload)
        self.assertFalse(payload["esp_covered_by_root_snapshot"])

        out2 = io.StringIO()
        rc2 = run_cli(
            ["checklist"],
            runner=lambda argv: CommandResult(tuple(argv), 1, "", ""),
            stdout=out2,
            stderr=err,
        )
        self.assertEqual(rc2, 0)
        self.assertIn("linux-lts", out2.getvalue())

        out3 = io.StringIO()
        rc3 = run_cli(
            ["maintenance", "--json"],
            runner=lambda argv: CommandResult(tuple(argv), 1, "", ""),
            stdout=out3,
            stderr=err,
        )
        self.assertEqual(rc3, 0)
        m_payload = json.loads(out3.getvalue())
        self.assertIn("pacman_history", m_payload)
        self.assertIn("update_recipe", m_payload)
        self.assertIn("never runs pacman -Sy", m_payload["sync_policy_note"])

    def test_snapshot_create_cancel_vs_confirm(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        called = []

        def fake_runner(argv):
            called.append(argv)
            return CommandResult(tuple(argv), 0, "7\n", "")

        rc_cancel = run_cli(
            ["snapshots", "create", "--name", "pre-test"],
            runner=fake_runner,
            input_fn=lambda _: "n",
            stdout=out,
            stderr=err,
        )
        self.assertEqual(rc_cancel, 0)
        self.assertEqual(called, [])
        self.assertIn("Cancelled", out.getvalue())

    def test_restore_preview_and_apply_cli_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backup = root / "bkp"
            (backup / "empty_dir").mkdir(parents=True)
            (backup / "hypr.conf").write_text("monitor=,preferred,auto,1\n", encoding="utf-8")
            dest = root / "restored-cli"

            out_prev = io.StringIO()
            err_prev = io.StringIO()
            rc_prev = run_cli(
                [
                    "restore",
                    "preview",
                    "--backup",
                    str(backup),
                    "--select",
                    "hypr.conf",
                    "--select",
                    "empty_dir",
                    "--dest",
                    str(dest),
                ],
                stdout=out_prev,
                stderr=err_prev,
            )
            self.assertEqual(rc_prev, 0)
            self.assertFalse(dest.exists())
            self.assertIn("1 file(s), 1 folder(s)", out_prev.getvalue())
            self.assertIn("Preview complete", out_prev.getvalue())

            out_apply = io.StringIO()
            err_apply = io.StringIO()
            rc_apply = run_cli(
                [
                    "restore",
                    "apply",
                    "--backup",
                    str(backup),
                    "--select",
                    "hypr.conf",
                    "--select",
                    "empty_dir",
                    "--dest",
                    str(dest),
                ],
                stdout=out_apply,
                stderr=err_apply,
            )
            self.assertEqual(rc_apply, 0)
            self.assertTrue((dest / "empty_dir").is_dir())
            self.assertTrue((dest / "hypr.conf").is_file())
            self.assertIn("Restored 1 file(s) and 1 folder(s)", out_apply.getvalue())
            self.assertEqual(
                (dest / "hypr.conf").read_text(encoding="utf-8"),
                "monitor=,preferred,auto,1\n",
            )

    def test_gui_module_imports_cleanly_without_gtk(self) -> None:
        import nautical_recovery.gui as gui_mod

        self.assertTrue(hasattr(gui_mod, "launch_gui"))
        self.assertTrue(hasattr(gui_mod, "GtkUnavailableError"))


if __name__ == "__main__":
    unittest.main()
