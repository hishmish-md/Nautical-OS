"""Regression checks for the offline shared ESP audit. All files are temporary."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

TESTS = str(Path(__file__).resolve().parent)
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)
import test_recovery as fixture
import alongside_efi as efi


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux descriptor-relative file checks")
class SharedRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tree = fixture.AuditTests()
        self.tree.setUp()
        self.addCleanup(self.tree.doCleanups)
        self.tree.prepare()
        self.root = self.tree.root
        self.fstab = self.root / "etc/fstab"
        self.menu = self.root / "boot/grub/grub.cfg"
        self.script = self.root / "etc/grub.d/10_windows_nautical"
        self.esp = self.root / "boot/efi/EFI"
        self.fallback = self.esp / "BOOT/BOOTX64.EFI"
        self.manager = self.esp / "Microsoft/Boot/bootmgfw.efi"
        self.bcd = self.manager.with_name("BCD")

    def shared(self):
        self.fstab.write_text("".join(line for line in self.fstab.read_text().splitlines(True)
                                      if " /boot/efi " not in line))
        efi.configure_menu(self.root, {"uuid": "1234-ABCD"})
        entry = self.script.read_text().split("<<'END_WINDOWS'\n")[1].split("\nEND_WINDOWS")[0]
        self.menu.write_text(self.menu.read_text() + "\n" + entry + "\n")
        self.manager.parent.mkdir(parents=True)
        self.manager.write_bytes(fixture.pe_binary() + b"Windows")
        self.bcd.write_bytes(b"SECRET")
        self.fallback.write_bytes(fixture.pe_binary() + b"OEM")

    def failures(self):
        return {item["id"] for item in self.tree.inspect()["checks"] if item["status"] == "fail"}

    def test_shared_fallback_preserved_or_absent(self):
        self.shared()
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.esp.rglob("*") if p.is_file()}
        self.assertEqual(self.tree.inspect()["result"], "pass")
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.esp.rglob("*")
                                  if p.is_file()})
        self.fallback.unlink()
        self.assertEqual(self.tree.inspect()["result"], "pass")

    def test_dedicated_fallback_still_must_match(self):
        self.assertEqual(self.tree.inspect()["result"], "pass")
        self.fallback.write_bytes(fixture.pe_binary() + b"OEM")
        self.assertIn("boot.uefi", self.failures())
        self.fallback.unlink()
        self.assertIn("boot.uefi", self.failures())

    def test_shared_requires_restricted_mount_and_valid_fat_uuid(self):
        self.shared()
        original = self.fstab.read_text()
        for old, new in ((" ro,", " rw,"), (" ro,", " ro,rw,"), ("nosuid,", ""),
                         ("nodev,", "dev,"), ("noexec,", "exec,"), ("umask=0077", "umask=0000"),
                         ("vfat", "ext4"), ("1234-ABCD", "1234"), ("1234-ABCD", "0000-0000")):
            with self.subTest(old=old, new=new):
                self.fstab.write_text(original.replace(old, new))
                self.assertIn("boot.uefi", self.failures())
        self.fstab.write_text(original + original.splitlines()[-1] + "\n")
        self.assertTrue({"storage.boot", "boot.uefi"} <= self.failures())

    def test_shared_requires_both_os_loaders_and_nonempty_bcd(self):
        self.shared()
        vendor = self.esp / "Nautical/grubx64.efi"
        for path in (vendor, self.manager, self.bcd):
            original = path.read_bytes()
            with self.subTest(path=path.name):
                path.unlink()
                self.assertIn("boot.uefi", self.failures())
                path.write_bytes(b"")
                self.assertIn("boot.uefi", self.failures())
                path.write_bytes(original)
        for path in (self.manager, self.fallback):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(vendor.read_bytes())
                self.assertIn("boot.uefi", self.failures())
                path.write_bytes(b"invalid")
                self.assertIn("boot.uefi", self.failures())
                path.write_bytes(original)

    def test_shared_rejects_symlinks_and_hardlinks(self):
        self.shared()
        outside = self.root.parent / "outside"
        for path in (self.manager, self.bcd, self.fallback, self.script):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                outside.write_bytes(original)
                path.unlink()
                expected = "boot.windows" if path == self.script else "boot.uefi"
                path.symlink_to(outside)
                self.assertIn(expected, self.failures())
                path.unlink()
                path.hardlink_to(outside)
                self.assertIn(expected, self.failures())
                path.unlink()
                path.write_bytes(original)
                outside.unlink()

    def test_shared_checks_generated_menu_and_source_in_context(self):
        self.shared()
        for path in (self.menu, self.script):
            original = path.read_text()
            changes = (("1234-ABCD", "ABCD-1234"),
                       ("chainloader ($win)", "# chainloader ($win)"),
                       ("bootmgfw.efi", "unexpected.efi"),
                       ("--id nautical-windows", "--id other"),
                       ("menuentry 'Windows", "# menuentry 'Windows"))
            for old, new in changes:
                with self.subTest(path=path.name, old=old):
                    self.assertIn(old, original)
                    path.write_text(original.replace(old, new))
                    self.assertIn("boot.windows", self.failures())
            path.write_text(original + "\n" + original)
            self.assertIn("boot.windows", self.failures())
            path.unlink()
            self.assertIn("boot.windows", self.failures())
            path.write_text(original)

    def test_shared_cannot_silently_hide_windows(self):
        self.shared()
        defaults = self.root / "etc/default/grub"
        original = defaults.read_text()
        for override in ("GRUB_TIMEOUT_STYLE=hidden", "GRUB_TIMEOUT=0", "GRUB_TIMEOUT=bad"):
            with self.subTest(override=override):
                defaults.write_text(original + "\n" + override + "\n")
                self.assertIn("boot.windows", self.failures())

    def test_shared_checks_do_not_execute_target_or_open_for_writing(self):
        self.shared()
        real_open = os.open
        seen = []

        def readonly(path, flags, *args, **kwargs):
            self.assertFalse(flags & (os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_RDWR | os.O_APPEND))
            seen.append(path)
            return real_open(path, flags, *args, **kwargs)

        with patch.object(os, "open", side_effect=readonly), \
                patch("subprocess.Popen", side_effect=AssertionError("Must not run offline scripts")):
            report = self.tree.inspect()
        self.assertEqual(report["result"], "pass")
        self.assertIn("bootmgfw.efi", seen)
        self.assertNotIn("1234-ABCD", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
