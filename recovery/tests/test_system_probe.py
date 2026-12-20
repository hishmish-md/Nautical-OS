"""Tests for read-only Arch Linux Btrfs, ESP, Snapper, and GRUB/LTS system probing."""

from __future__ import annotations

from pathlib import Path
import json
import tempfile
import unittest

import _path  # noqa: F401
from nautical_recovery.models import CommandResult
from nautical_recovery.system_probe import (
    detect_kernels,
    parse_findmnt_json,
    parse_proc_mounts,
    parse_snapper_configs,
    probe_system,
)


class SystemProbeTests(unittest.TestCase):
    def test_arch_btrfs_at_athome_and_boot_on_esp(self) -> None:
        findmnt_payload = {
            "filesystems": [
                {
                    "target": "/",
                    "source": "/dev/nvme0n1p2[/@]",
                    "fstype": "btrfs",
                    "options": "rw,noatime,compress=zstd:3,subvol=/@",
                    "children": [
                        {
                            "target": "/home",
                            "source": "/dev/nvme0n1p2[/@home]",
                            "fstype": "btrfs",
                            "options": "rw,noatime,compress=zstd:3,subvol=/@home",
                        },
                        {
                            "target": "/boot",
                            "source": "/dev/nvme0n1p1",
                            "fstype": "vfat",
                            "options": "rw,relatime,fmask=0022,dmask=0022",
                        },
                    ],
                }
            ]
        }

        def fake_runner(argv):
            if argv[0] == "findmnt":
                return CommandResult(tuple(argv), 0, json.dumps(findmnt_payload), "")
            if argv[0] == "snapper":
                return CommandResult(tuple(argv), 0, "Config | Subvolume\n-------+----------\nroot   | /\n", "")
            return CommandResult(tuple(argv), 1, "", "unexpected")

        def fake_which(name: str):
            return f"/usr/bin/{name}" if name in {"findmnt", "snapper", "rsync", "pkexec", "grub-mkconfig"} else None

        with tempfile.TemporaryDirectory() as tmp:
            boot_dir = Path(tmp) / "boot"
            boot_dir.mkdir()
            (boot_dir / "vmlinuz-linux").write_text("kernel", encoding="utf-8")
            (boot_dir / "vmlinuz-linux-lts").write_text("kernel-lts", encoding="utf-8")

            status = probe_system(
                runner=fake_runner,
                which=fake_which,
                boot_dir=boot_dir,
                running_release="6.12.4-arch1-1",
            )

        self.assertEqual(status.root_fstype, "btrfs")
        self.assertEqual(status.root_subvol, "/@")
        self.assertEqual(status.home_subvol, "/@home")
        self.assertTrue(status.boot_on_esp)
        self.assertFalse(status.esp_covered_by_root_snapshot)
        self.assertTrue(status.snapper_root_ready)
        self.assertEqual(status.snapper_configs, ("root",))
        self.assertTrue(status.kernel_info.has_lts_kernel)
        self.assertEqual(status.kernel_info.installed_kernels, ("linux", "linux-lts"))
        self.assertTrue(any("DO NOT cover /boot" in w for w in status.warnings))

    def test_graceful_degradation_when_snapper_absent_and_ext4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mounts_file = Path(tmp) / "mounts"
            mounts_file.write_text(
                "/dev/sda2 / ext4 rw,relatime 0 0\n"
                "/dev/sda1 /efi vfat rw,relatime 0 0\n",
                encoding="utf-8",
            )
            boot_dir = Path(tmp) / "boot"
            boot_dir.mkdir()
            (boot_dir / "vmlinuz-linux").write_text("kernel", encoding="utf-8")

            def fake_which(name: str):
                return "/usr/bin/rsync" if name == "rsync" else None

            status = probe_system(
                runner=lambda argv: CommandResult(tuple(argv), 127, "", "not found"),
                which=fake_which,
                proc_mounts_path=mounts_file,
                boot_dir=boot_dir,
                running_release="6.12.4-arch1-1",
            )

        self.assertEqual(status.root_fstype, "ext4")
        self.assertFalse(status.snapper_installed)
        self.assertFalse(status.snapper_root_ready)
        self.assertFalse(status.boot_on_esp)
        self.assertIsNotNone(status.esp_mount)
        self.assertEqual(status.esp_mount.target, "/efi")
        self.assertFalse(status.esp_covered_by_root_snapshot)
        self.assertFalse(status.kernel_info.has_lts_kernel)
        self.assertTrue(any("not Btrfs" in w for w in status.warnings))
        self.assertTrue(any("Snapper is not installed" in w for w in status.warnings))
        self.assertTrue(any("linux-lts" in w for w in status.warnings))

    def test_parsers_handle_malformed_or_empty_input(self) -> None:
        self.assertEqual(parse_findmnt_json(""), [])
        self.assertEqual(parse_findmnt_json("{bad json"), [])
        self.assertEqual(parse_proc_mounts("# comment\n\nshort line\n"), [])
        self.assertEqual(parse_snapper_configs("Config | Subvolume\n---+---\nroot | /\nhome | /home\n"), ("root", "home"))

    def test_guest_snapshot_session_and_utf8_snapper_table(self) -> None:
        table = "Config │ Subvolume\n───────┼──────────\nroot │ /\nhome │ /home\n"
        self.assertEqual(parse_snapper_configs(table), ("root", "home"))
        self.assertEqual(parse_snapper_configs("Config,Subvolume\nroot,/\n"), ("root",))
        data = json.dumps({"filesystems": [{
            "target": "/", "source": "overlay", "fstype": "overlay",
            "options": "rw,lowerdir=/sysroot,upperdir=/run/systemd/overlay-sysroot/upper",
        }]})
        status = probe_system(
            runner=lambda argv: CommandResult(tuple(argv), 0, data if argv[0] == "findmnt" else table, ""),
            which=lambda name: "/usr/bin/" + name,
        )
        self.assertEqual(status.snapper_configs, ("root", "home"))
        self.assertFalse(status.snapper_root_ready)
        self.assertTrue(any("Temporary recovery session" in text for text in status.warnings))

    def test_detect_kernels_missing_boot_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            info = detect_kernels(
                boot_dir=Path(tmp) / "missing-boot",
                grub_cfg_paths=(),
                which=lambda _: None,
                running_release="6.6.60-1-lts",
            )
        self.assertEqual(info.installed_kernels, ())
        self.assertFalse(info.has_lts_kernel)
        self.assertEqual(info.running_release, "6.6.60-1-lts")


if __name__ == "__main__":
    unittest.main()
