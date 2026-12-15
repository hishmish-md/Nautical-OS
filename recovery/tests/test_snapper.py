"""Tests for Snapper listing, polkit snapshot creation, and diff summaries."""

from __future__ import annotations

import unittest

import _path  # noqa: F401
from nautical_recovery.models import CommandResult
from nautical_recovery.snapper import (
    build_create_snapshot_command,
    create_root_snapshot,
    diff_snapshots,
    list_snapshots,
    parse_snapper_csv,
    parse_snapper_table,
    validate_snapshot_description,
)


class SnapperTests(unittest.TestCase):
    def test_parse_snapper_csv(self) -> None:
        csv_out = (
            "number,type,pre-number,date,user,cleanup,description,userdata\n"
            "0,single,,,root,,current,\n"
            "12,pre,,2026-12-10 14:22:01,root,number,pacman -Syu,\n"
            "13,post,12,2026-12-10 14:24:10,root,number,pacman -Syu,\n"
        )
        snaps = parse_snapper_csv(csv_out, config="root")
        self.assertEqual(len(snaps), 3)
        self.assertEqual(snaps[0].number, 0)
        self.assertEqual(snaps[2].pre_number, 12)
        self.assertEqual(snaps[2].description, "pacman -Syu")

    def test_parse_arch_type_first_csv_and_permission_degradation(self) -> None:
        arch_csv = (
            "type,number,pre-number,date,user,used-space,cleanup,description,userdata\n"
            "single,0,,,root,,,current,\n"
            'single,7*,,,root,128.00 KiB,number,"before update, mesa",\n'
        )
        snaps = parse_snapper_csv(arch_csv, config="root")
        self.assertEqual(len(snaps), 2)
        self.assertEqual(snaps[1].number, 7)
        self.assertEqual(snaps[1].description, "before update, mesa")

        snaps_perm, err_perm = list_snapshots(
            runner=lambda argv: CommandResult(tuple(argv), 1, "", "No permissions."),
            which=lambda name: "/usr/bin/snapper" if name == "snapper" else None,
        )
        self.assertEqual(snaps_perm, [])
        self.assertIsNotNone(err_perm)
        self.assertIn("Permission denied", err_perm)

        snaps_empty, err_empty = list_snapshots(
            runner=lambda argv: CommandResult(tuple(argv), 0, "", ""),
            which=lambda name: "/usr/bin/snapper" if name == "snapper" else None,
        )
        self.assertEqual(snaps_empty, [])
        self.assertIsNone(err_empty)

    def test_parse_snapper_table_fallback(self) -> None:
        table = (
            " # | Type   | Pre # | Date                     | User | Cleanup | Description | Userdata\n"
            "---+--------+-------+--------------------------+------+---------+-------------+---------\n"
            "0  | single |       |                          | root |         | current     |         \n"
            "5* | single |       | Thu 10 Dec 2026 09:00:00 | root | number  | pre-hypr    |         \n"
        )
        snaps = parse_snapper_table(table)
        self.assertEqual(len(snaps), 2)
        self.assertEqual(snaps[1].number, 5)
        self.assertEqual(snaps[1].description, "pre-hypr")

    def test_list_snapshots_graceful_when_snapper_missing(self) -> None:
        snaps, err = list_snapshots(which=lambda _: None)
        self.assertEqual(snaps, [])
        self.assertIsNotNone(err)
        self.assertIn("not installed", err)

    def test_validate_snapshot_description(self) -> None:
        self.assertEqual(validate_snapshot_description("  before-upgrade  "), "before-upgrade")
        with self.assertRaises(ValueError):
            validate_snapshot_description("   ")
        with self.assertRaises(ValueError):
            validate_snapshot_description("bad\nline")
        with self.assertRaises(ValueError):
            validate_snapshot_description("x" * 121)

    def test_create_snapshot_requires_explicit_pkexec(self) -> None:
        cmd = build_create_snapshot_command("before-mesa-update", config="root", cleanup="number")
        self.assertEqual(cmd[0], "pkexec")
        self.assertNotIn("sudo", cmd)
        self.assertIn("--description", cmd)
        self.assertIn("before-mesa-update", cmd)

        # Missing pkexec must refuse
        snap_num, res = create_root_snapshot(
            "test-snap",
            which=lambda name: "/usr/bin/snapper" if name == "snapper" else None,
        )
        self.assertIsNone(snap_num)
        self.assertFalse(res.ok)
        self.assertIn("pkexec", res.stderr)

        # Successful pkexec execution
        snap_num_ok, res_ok = create_root_snapshot(
            "test-snap",
            runner=lambda argv: CommandResult(tuple(argv), 0, "42\n", ""),
            which=lambda name: f"/usr/bin/{name}",
        )
        self.assertTrue(res_ok.ok)
        self.assertEqual(snap_num_ok, 42)

    def test_diff_snapshots_summary(self) -> None:
        status_out = (
            "+..... /etc/hypr/hyprland.conf\n"
            "c..... /etc/pacman.conf\n"
            "-..... /usr/share/old.txt\n"
            ".p.... /var/log/test.log\n"
        )
        summary = diff_snapshots(
            10,
            11,
            runner=lambda argv: CommandResult(tuple(argv), 0, status_out, ""),
            which=lambda name: f"/usr/bin/{name}",
        )
        self.assertIsNone(summary.error)
        self.assertEqual(summary.added, 1)
        self.assertEqual(summary.modified, 1)
        self.assertEqual(summary.removed, 1)
        self.assertEqual(summary.metadata_only, 1)
        self.assertEqual(summary.total_changes, 4)

    def test_diff_snapshots_rejects_same_number(self) -> None:
        summary = diff_snapshots(5, 5, which=lambda name: f"/usr/bin/{name}")
        self.assertIsNotNone(summary.error)


if __name__ == "__main__":
    unittest.main()
