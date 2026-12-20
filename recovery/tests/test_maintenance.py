"""Unit tests for read-only Nautical System Maintenance diagnostics using temp fixtures."""

from __future__ import annotations

from pathlib import Path
import json
import tempfile
import unittest

import _path  # noqa: F401
from nautical_recovery.maintenance import (
    GIB,
    MIB,
    get_full_update_recipe,
    has_recovery_entries,
    inspect_disk_headroom,
    inspect_kernels_and_boot,
    inspect_pacman_lock,
    inspect_snapper_availability,
    parse_pacman_log,
    run_maintenance_diagnostics,
    scan_etc_pacnew,
)
from nautical_recovery.models import CommandResult, MountEntry


class MaintenanceTests(unittest.TestCase):
    def test_parse_pacman_log_intentional_upgrade_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "pacman.log"
            log.write_text(
                "[2026-12-10T09:00:00+0000] [PACMAN] Running 'pacman -Syu'\n"
                "[2026-12-10T09:00:02+0000] [PACMAN] synchronizing package lists\n"
                "[2026-12-10T09:00:05+0000] [PACMAN] starting full system upgrade\n"
                "[2026-12-10T09:00:20+0000] [ALPM] upgraded linux (6.12.1 -> 6.12.4)\n"
                "[2026-12-10T09:00:22+0000] [ALPM] upgraded linux-lts (6.6.58 -> 6.6.60)\n"
                "[2026-12-10T09:00:23+0000] [ALPM] installed ripgrep (14.1.0)\n"
                "[2026-12-10T09:00:24+0000] [ALPM] removed old-pkg (1.0)\n"
                "[2026-12-10T09:00:25+0000] [ALPM] transaction completed\n",
                encoding="utf-8",
            )
            summary = parse_pacman_log(log)

        self.assertTrue(summary.log_readable)
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.last_full_upgrade_time, "2026-12-10T09:00:05+0000")
        self.assertEqual(summary.last_full_upgrade_command, "pacman -Syu")
        self.assertEqual(summary.upgraded_count, 2)
        self.assertEqual(summary.installed_count, 1)
        self.assertEqual(summary.removed_count, 1)

    def test_parse_pacman_log_missing_degrades_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            summary = parse_pacman_log(Path(tmp) / "nonexistent.log")
        self.assertFalse(summary.log_readable)
        self.assertEqual(summary.status, "info")

    def test_kernel_sha256_match_and_mismatch_detection(self) -> None:
        mounts = [
            MountEntry("/", "/dev/nvme0n1p3", "btrfs", "rw,subvol=/@"),
            MountEntry("/boot", "/dev/nvme0n1p2", "ext4", "rw,relatime"),
            MountEntry("/boot/efi", "/dev/nvme0n1p1", "vfat", "rw,umask=0077"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            boot = root / "boot"
            mods = root / "modules"
            boot.mkdir()
            (mods / "6.12.4-arch1-1").mkdir(parents=True)
            (mods / "6.6.60-1-lts").mkdir(parents=True)

            k_main = b"mainline-kernel-binary-content" * 32
            k_lts = b"lts-kernel-binary-content" * 32
            (boot / "vmlinuz-linux").write_bytes(k_main)
            (boot / "initramfs-linux.img").write_bytes(b"initrd-main" * 32)
            (boot / "vmlinuz-linux-lts").write_bytes(k_lts)
            (boot / "initramfs-linux-lts.img").write_bytes(b"initrd-lts" * 32)

            (mods / "6.12.4-arch1-1" / "pkgbase").write_text("linux\n", encoding="utf-8")
            (mods / "6.12.4-arch1-1" / "vmlinuz").write_bytes(k_main)
            (mods / "6.6.60-1-lts" / "pkgbase").write_text("linux-lts\n", encoding="utf-8")
            (mods / "6.6.60-1-lts" / "vmlinuz").write_bytes(k_lts)

            ok_res = inspect_kernels_and_boot(
                mounts=mounts,
                boot_dir=boot,
                modules_dir=mods,
                running_release="6.12.4-arch1-1",
            )
            self.assertEqual(ok_res.status, "ok")
            self.assertFalse(ok_res.reboot_recommended)
            self.assertTrue(all(m.sha256_matches for m in ok_res.matches))

            # A failed initramfs rebuild can leave a zero-byte LTS image in place.
            (boot / "initramfs-linux-lts.img").write_bytes(b"")
            incomplete = inspect_kernels_and_boot(mounts, boot, mods, "6.12.4-arch1-1")
            self.assertEqual(incomplete.status, "fail")
            self.assertFalse(incomplete.matches[1].initramfs_present)
            (boot / "initramfs-linux-lts.img").write_bytes(b"initrd-lts" * 32)

            # Simulate kernel update while running older kernel
            reboot_res = inspect_kernels_and_boot(
                mounts=mounts,
                boot_dir=boot,
                modules_dir=mods,
                running_release="6.11.9-arch1-1",
            )
            self.assertEqual(reboot_res.status, "warn")
            self.assertTrue(reboot_res.reboot_recommended)

            # Simulate stale /boot/vmlinuz-linux mismatch
            (boot / "vmlinuz-linux").write_bytes(b"stale-kernel-image" * 32)
            bad_res = inspect_kernels_and_boot(
                mounts=mounts,
                boot_dir=boot,
                modules_dir=mods,
                running_release="6.12.4-arch1-1",
            )
            self.assertEqual(bad_res.status, "fail")
            self.assertFalse(bad_res.matches[0].sha256_matches)

    def test_scan_etc_pacnew_and_pacman_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            etc = root / "etc"
            (etc / "pacman.d").mkdir(parents=True)
            (etc / "pacman.conf.pacnew").write_text("# new\n", encoding="utf-8")
            (etc / "pacman.d" / "mirrorlist.pacsave").write_text("# old\n", encoding="utf-8")

            report = scan_etc_pacnew(etc_dir=etc)
            self.assertEqual(report.status, "warn")
            self.assertEqual(len(report.pacnew_files), 1)
            self.assertEqual(len(report.pacsave_files), 1)

            lock_file = root / "db.lck"
            self.assertFalse(inspect_pacman_lock(lock_file).locked)
            lock_file.write_text("", encoding="utf-8")
            locked = inspect_pacman_lock(lock_file)
            self.assertTrue(locked.locked)
            self.assertEqual(locked.status, "warn")
            # Must never delete the lock file
            self.assertTrue(lock_file.exists())

    def test_snapper_availability_permission_degradation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hooks = Path(tmp) / "hooks"
            hooks.mkdir()
            (hooks / "05-snap-pac-pre.hook").write_text("[Trigger]\n", encoding="utf-8")

            avail = inspect_snapper_availability(
                runner=lambda argv: CommandResult(tuple(argv), 1, "", "No permissions."),
                which=lambda name: "/usr/bin/snapper" if name == "snapper" else None,
                snapper_root_conf=Path(tmp) / "missing-conf",
                alpm_hooks_dir=hooks,
            )
        self.assertTrue(avail.installed)
        self.assertTrue(avail.snap_pac_detected)
        self.assertFalse(avail.list_accessible)
        self.assertEqual(avail.status, "info")
        self.assertIn("permission", avail.reason.lower())

    def test_current_snapper_row_is_not_a_saved_snapshot(self) -> None:
        csv = "type,number,description\nsingle,0*,current\n"
        with tempfile.TemporaryDirectory() as tmp:
            result = inspect_snapper_availability(
                runner=lambda argv: CommandResult(tuple(argv), 0, csv, ""),
                which=lambda _: "/usr/bin/snapper",
                snapper_root_conf=Path(tmp) / "root",
                alpm_hooks_dir=Path(tmp) / "hooks",
            )
        self.assertTrue(result.list_accessible)
        self.assertEqual(result.snapshot_count, 0)
        self.assertEqual(result.status, "warn")
        self.assertIn("No saved", result.reason)

    def test_update_recipe_excludes_snapshot_and_rescue_boot(self) -> None:
        root = MountEntry("/", "/dev/vda3", "btrfs", "rw,noatime,subvol=/@")
        boot = MountEntry("/boot", "/dev/vda2", "ext4", "rw")
        self.assertIn("sudo pacman -Syu", get_full_update_recipe([root, boot])[2].commands)
        for mounts in (
            [MountEntry("/", "overlay", "overlay", "rw"), boot],
            [MountEntry("/", "/dev/vda3", "btrfs", "rw,subvol=/@nautical-rescue-5"), boot],
            [MountEntry("/", "/dev/vda3", "btrfs", "ro,subvol=/@"), boot],
            [root, MountEntry("/boot", "/dev/vda2", "ext4", "ro")],
            [root],
        ):
            with self.subTest(mounts=mounts):
                steps = get_full_update_recipe(mounts)
                self.assertEqual(len(steps), 1)
                self.assertIn("installed", steps[0].guidance)
                self.assertEqual(steps[0].commands, ())

    def test_distinguish_graphical_lts_from_text_and_snapshot_entries(self) -> None:
        normal = "linux /vmlinuz-linux root=UUID=1\ninitrd /initramfs-linux.img\n"
        lts = "linux /vmlinuz-linux-lts root=UUID=1\ninitrd /amd-ucode.img /initramfs-linux-lts.img\n"
        text = lts.replace("root=", "systemd.unit=multi-user.target nomodeset root=")
        self.assertTrue(has_recovery_entries(normal + lts + text))
        self.assertFalse(has_recovery_entries(normal + text))
        self.assertFalse(has_recovery_entries(normal + lts + "# multi-user.target\n"))
        self.assertFalse(has_recovery_entries(normal + lts.replace("root=", "nautical.snapshot=1 root=") + text))
        self.assertFalse(has_recovery_entries(normal + lts.replace("lts.img", "bad.img") + text))

    def test_full_maintenance_diagnostics_end_to_end(self) -> None:
        findmnt_payload = {
            "filesystems": [
                {
                    "target": "/",
                    "source": "/dev/nvme0n1p3[/@]",
                    "fstype": "btrfs",
                    "options": "rw,noatime,subvol=/@",
                    "children": [
                        {"target": "/boot", "source": "/dev/nvme0n1p2", "fstype": "ext4", "options": "rw"},
                        {"target": "/boot/efi", "source": "/dev/nvme0n1p1", "fstype": "vfat", "options": "rw,umask=0077"},
                    ],
                }
            ]
        }
        snapper_csv = (
            "type,number,pre-number,date,user,used-space,cleanup,description,userdata\n"
            "single,0,,,root,,,current,\n"
            "single,1*,,,root,16.00 KiB,number,Nautical initial installation,\n"
        )

        def fake_runner(argv):
            if argv[0] == "findmnt":
                return CommandResult(tuple(argv), 0, json.dumps(findmnt_payload), "")
            if argv[0] == "snapper":
                return CommandResult(tuple(argv), 0, snapper_csv, "")
            return CommandResult(tuple(argv), 1, "", "")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            boot = root / "boot"
            mods = root / "modules"
            etc = root / "etc"
            boot.mkdir()
            etc.mkdir()
            (boot / "grub").mkdir()
            (boot / "grub" / "grub.cfg").write_text(
                "linux /vmlinuz-linux root=UUID=1\ninitrd /initramfs-linux.img\n"
                "linux /vmlinuz-linux-lts root=UUID=1\ninitrd /initramfs-linux-lts.img\n"
                "menuentry 'Nautical Linux LTS - Text recovery' --id nautical-text-recovery {\n"
                "linux /vmlinuz-linux-lts systemd.unit=multi-user.target nomodeset\n"
                "initrd /initramfs-linux-lts.img\n}\n",
                encoding="utf-8",
            )
            (mods / "6.12.4-arch1-1").mkdir(parents=True)
            (mods / "6.6.60-1-lts").mkdir(parents=True)
            k1 = b"k1" * 512
            k2 = b"k2" * 512
            (boot / "vmlinuz-linux").write_bytes(k1)
            (boot / "initramfs-linux.img").write_bytes(b"i1" * 512)
            (boot / "vmlinuz-linux-lts").write_bytes(k2)
            (boot / "initramfs-linux-lts.img").write_bytes(b"i2" * 512)
            (mods / "6.12.4-arch1-1" / "pkgbase").write_text("linux\n", encoding="utf-8")
            (mods / "6.12.4-arch1-1" / "vmlinuz").write_bytes(k1)
            (mods / "6.6.60-1-lts" / "pkgbase").write_text("linux-lts\n", encoding="utf-8")
            (mods / "6.6.60-1-lts" / "vmlinuz").write_bytes(k2)

            report = run_maintenance_diagnostics(
                runner=fake_runner,
                which=lambda n: f"/usr/bin/{n}" if n in {"findmnt", "snapper"} else None,
                pacman_log_path=root / "pacman.log",
                boot_dir=boot,
                modules_dir=mods,
                etc_dir=etc,
                lock_path=root / "db.lck",
                grub_cfg_path=boot / "grub" / "grub.cfg",
                snapper_root_conf=root / "snapper-root",
                alpm_hooks_dir=root / "hooks",
                disk_paths=(("/", root, 1 * MIB), ("/boot", boot, 1 * MIB)),
                running_release="6.12.4-arch1-1",
            )

        self.assertEqual(report.kernels.status, "ok")
        self.assertEqual(report.snapper.status, "ok")
        self.assertEqual(report.snapper.snapshot_count, 1)
        self.assertFalse(report.pacman_lock.locked)
        self.assertIn("never runs pacman -Sy", report.sync_policy_note)
        self.assertTrue(all(c.status == "ok" for c in report.recovery_checks))
        recipe_text = " ".join(s.guidance + " " + " ".join(s.commands) for s in report.update_recipe)
        self.assertIn("pacman -Syu", recipe_text)
        self.assertIn("pacman -Q linux linux-lts nvidia-open nvidia-open-lts", recipe_text)
        self.assertNotIn("sudo pacdiff", recipe_text)
        self.assertIn("soft-reboot", recipe_text)

        # Disk headroom handles missing path cleanly
        missing_hd = inspect_disk_headroom((("/missing", Path("/nonexistent_nautical_mount_xyz"), 1 * GIB),))
        self.assertFalse(missing_hd[0].readable)


if __name__ == "__main__":
    unittest.main()
