"""Windows coexistence regression tests. Only synthetic files, never a block device."""
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "overlay/usr/lib/nautical-installer"))
sys.path.insert(0, str(HERE))

import alongside
import alongside_efi as efi
import alongside_gpt as gpt
import disk_guard
import windows_fixture as win
from disk_guard import GIB, InstallError


@unittest.skipUnless(hasattr(os, "memfd_create"), "Requires anonymous Linux memory files")
class SyntheticGPT(unittest.TestCase):
    def fixture(self, gap=48):
        fd = os.memfd_create("windows-coexistence-test")
        self.addCleanup(os.close, fd)
        layout = tuple((kind, start, end - (gap * GIB // win.SECTOR if kind == gpt.DATA else 0),
                        flags, name) for kind, start, end, flags, name in win.LAYOUT)
        with patch.object(win, "LAYOUT", layout):
            for sector, data in win.extents():
                os.pwrite(fd, data, sector * win.SECTOR)
        return fd, gpt.read_gpt(fd, win.SECTORS * win.SECTOR, win.SECTOR)

    def test_free_space_inside_windows_and_small_gaps_are_not_usable(self):
        for gap in (0, gpt.MIN_GIB - 1):
            with self.subTest(gap=gap):
                _, table = self.fixture(gap)
                with self.assertRaises(InstallError):
                    gpt.available(table)

    def test_exact_boundaries_and_size_validation(self):
        _, table = self.fixture()
        windows, recovery = table.parts[2:]
        self.assertEqual(gpt.available(table), (windows.start + windows.size, 48))
        boot, root = gpt.plan(table, 48)
        self.assertEqual([boot["number"], root["number"]], [5, 6])
        self.assertEqual(boot["start"], windows.start + windows.size)
        self.assertEqual(boot["size"] * win.SECTOR, 2 * GIB)
        self.assertEqual(root["start"], boot["start"] + boot["size"])
        self.assertEqual(root["start"] + root["size"], recovery.start)
        for value in (0, 34, 49, True, 48.0, "48"):
            with self.subTest(size=value), self.assertRaises(InstallError):
                gpt.plan(table, value)

    @unittest.skipUnless(shutil.which("sfdisk"), "Requires util-linux sfdisk")
    def test_append_preserves_all_original_entries_and_partition_markers(self):
        fd, before = self.fixture()
        plan = gpt.plan(before, 48)
        markers = {}
        for part in before.parts:
            for sector in (part.start, part.start + part.size - 1):
                offset = sector * before.sector + 128
                markers[offset] = os.urandom(32)
                os.pwrite(fd, markers[offset], offset)
        rehearsal = gpt.rehearse(before, plan)
        self.assertEqual(gpt.read_gpt(fd, before.size, before.sector), before)
        actual = gpt.append(fd, before, plan)
        self.assertEqual(rehearsal, actual)
        self.assertEqual(actual.parts[:4], before.parts)
        self.assertEqual(actual.parts[3].kind, gpt.WINRE)
        for offset, raw in markers.items():
            self.assertEqual(os.pread(fd, len(raw), offset), raw)
        with self.assertRaises(InstallError):
            gpt.append(fd, before, plan)

    def test_protective_mbr_and_both_gpt_copies_checked(self):
        for offset in (462, 512 + 16, 1024, (win.SECTORS - 33) * 512, (win.SECTORS - 1) * 512):
            fd, before = self.fixture()
            os.pwrite(fd, bytes([os.pread(fd, 1, offset)[0] ^ 1]), offset)
            with self.subTest(offset=offset), self.assertRaises(InstallError):
                gpt.read_gpt(fd, before.size, before.sector)

    def test_ambiguous_or_unsupported_layout_rejected(self):
        _, before = self.fixture()
        esp, msr, data, recovery = before.parts
        for parts in ((esp, msr, data, replace(recovery, kind=gpt.ESP)),
                      (esp, msr, data, replace(recovery, kind=gpt.LINUX)),
                      (esp, msr, replace(data, number=4)),
                      (esp, replace(msr, kind=gpt.DATA), data, recovery)):
            with self.subTest(kinds=[p.kind for p in parts]), self.assertRaises(InstallError):
                gpt.available(replace(before, parts=parts))

    def test_modified_plan_refused_before_partition_editor(self):
        fd, before = self.fixture()
        boot, root = gpt.plan(before, 40)
        for change in (dict(guid=before.parts[2].guid), dict(guid=root["guid"]), dict(number=1),
                       dict(start=before.parts[2].start), dict(size=boot["size"]+1),
                       dict(name="Windows")):
            with self.subTest(change=change), patch.object(gpt.subprocess, "run") as run:
                with self.assertRaises(InstallError):
                    gpt.append(fd, before, [dict(boot, **change), root])
                run.assert_not_called()

    @unittest.skipUnless(shutil.which("blkid"), "Requires util-linux blkid")
    def test_free_area_must_not_contain_an_existing_filesystem(self):
        fd, before = self.fixture()
        additions = gpt.plan(before, 40)
        alongside.check_unused(fd, before.sector, additions)
        offset = additions[1]["start"] * before.sector
        # ext superblock magic, revision, and a plausible block count.
        os.pwrite(fd, b"\x53\xef", offset + 1024 + 56)
        os.pwrite(fd, struct.pack("<I", 1), offset + 1024 + 76)
        os.pwrite(fd, struct.pack("<I", 1024), offset + 1024 + 4)
        with self.assertRaises(InstallError):
            alongside.check_unused(fd, before.sector, additions)


class DiskSafety(unittest.TestCase):
    def test_windows_signatures_block_erase(self):
        for kind in (gpt.MSR, gpt.DATA, gpt.WINRE, "0x07", "0x27", "0x42", ""):
            self.assertTrue(disk_guard.windows_protected({"children": [{"parttype": kind.upper()}]}))
        for name in ("NTFS", "BitLocker", "ReFS"):
            self.assertTrue(disk_guard.windows_protected({"fstype": name}))
        self.assertFalse(disk_guard.windows_protected({"children": [{"parttype": gpt.LINUX}]}))

    def test_erase_guard_cannot_confirm_windows_or_any_disk_in_alongside_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            node = "/dev/nvme0n1"
            record = dict(node=node, fingerprint="identical", windows_protected=True)
            (folder / "verified.json").write_text('{"profile":"none"}')
            (folder / "disks.json").write_text(json.dumps([record]))
            with patch.object(disk_guard, "session", return_value=folder), \
                    patch.object(disk_guard, "identity", return_value=record), \
                    patch.object(disk_guard, "check_firmware"), \
                    patch.object(disk_guard, "ALONGSIDE_ONLY", folder / "flag"):
                for marker in (None, "alongside.json", "flag"):
                    if marker:
                        record["windows_protected"] = False
                        (folder / marker).touch()
                    for action in ("scan", "confirm"):
                        with self.subTest(marker=marker, action=action), self.assertRaises(InstallError):
                            disk_guard.authorize(action, node)
                    self.assertFalse((folder / "confirmed.json").exists())
                    if marker:
                        (folder / marker).unlink()

    def test_replacement_or_wrong_partition_aborts_before_format(self):
        disk = {"node": "/dev/nvme0n1", "diskseq": 57}
        part = gpt.Part(3, 0, 1, gpt.DATA, "windows", b"")
        state = {"review": {"disk": disk}, "additions": [{"guid": "new"}]}
        for seq, kind, guid in ((58, gpt.LINUX, "new"), (57, gpt.DATA, "new"), (57, gpt.LINUX, "old")):
            with patch.object(alongside, "settle"), patch.object(alongside, "identity", return_value={"diskseq": seq}), \
                    patch.object(alongside, "verify_new", return_value=[replace(part, kind=kind, guid=guid)]), \
                    patch.object(alongside.subprocess, "run") as run:
                with self.assertRaises(InstallError):
                    alongside.create_filesystems(state)
                run.assert_not_called()

    @unittest.skipUnless(hasattr(os, "memfd_create") and all(shutil.which(p) for p in
                         ("mkfs.ext4", "mkfs.btrfs", "blkid")), "Requires Linux filesystem tools")
    def test_format_and_select_only_new_regular_file_standins(self):
        disk = {"node": "fixture", "diskseq": 57}
        parts = [gpt.Part(n, 0, 1, gpt.LINUX, str(n), b"") for n in (5, 6)]
        state = {"review": {"disk": disk}, "additions": [{"guid": p.guid} for p in parts]}
        with tempfile.TemporaryDirectory() as tmp:
            images = {}
            for part in parts:
                image = Path(tmp) / f"new-{part.number}.img"
                with image.open("xb") as stream:
                    stream.truncate(256 * 1024 * 1024)
                images[part] = str(image)
            with patch.object(alongside, "settle"), patch.object(alongside, "identity", return_value=disk), \
                    patch.object(alongside, "verify_new", return_value=parts), \
                    patch.object(alongside, "verify_partition", side_effect=lambda d, p: images[p]):
                entries = alongside.create_filesystems(state)
                confirmed = dict(alongside=state, node=disk["node"], partitions=entries)
                result = alongside.volumes(confirmed, entries)
                self.assertEqual([result[k]["fs"] for k in ("/boot", "/")], ["ext4", "btrfs"])
                for change in (dict(device="other"), dict(uuid="stale"), dict(mountPoint="/boot/efi")):
                    with self.subTest(change=change), self.assertRaises(InstallError):
                        alongside.volumes(confirmed, [dict(entries[0], **change), entries[1]])
                with self.assertRaises(InstallError):
                    alongside.create_filesystems(state)


class Firmware(unittest.TestCase):
    esp = dict(guid="9dbab57c-9078-4e89-9dad-802ec877c555", number=1, start=2048, size=532480,
               uuid="BCEF-4219")
    hd = f'HD(1,GPT,{esp["guid"]},0x800,0x82000)'
    before = ("BootOrder: 0012,0003\n"
              f"Boot0012* Windows Boot Manager\t{hd}/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)WINDOWS...\n"
              "Boot0003* USB Device\n")
    after = before + f"Boot000A* Nautical\t{hd}/\\EFI\\Nautical\\grubx64.efi\n"

    def test_reject_unverifiable_windows_or_existing_nautical(self):
        for bad in (self.before.replace("0012,", ""), self.before.replace("0012*", "0012 "),
                    self.before.replace("0x82000", "0x80000"), self.before.replace(self.esp["guid"], "stale"),
                    self.before.replace("bootmgfw.efi", "old.efi"), self.before + "BootNext: 0003\n",
                    self.before.replace("0012,0003", "0012,0012"), self.after):
            with self.subTest(text=bad), self.assertRaises(InstallError):
                efi.firmware_snapshot(bad, self.esp)

    def test_new_boot_option_appended_after_originals(self):
        expected = dict(efi.firmware_snapshot(self.before, self.esp), record="same")
        final = self.after.replace("0012,0003", "0012,0003,000A")
        with patch.object(efi, "windows_record", return_value="same"), \
                patch.object(efi, "output", side_effect=[self.before, "", self.after, "", final]) as out:
            efi.register("/dev/nvme0n1", dict(self.esp, firmware=expected))
        self.assertIn("--create-only", out.call_args_list[1].args)
        self.assertEqual(out.call_args_list[3], call("efibootmgr", "--bootorder", "0012,0003,000A"))

    def test_boot_order_or_windows_record_drift_stops_registration(self):
        expected = dict(efi.firmware_snapshot(self.before, self.esp), record="same")
        for after, last in ((self.after.replace("0012,0003", "0003,0012"), "same"), (self.after, "changed")):
            with patch.object(efi, "windows_record", side_effect=["same", last]), \
                    patch.object(efi, "output", side_effect=[self.before, "", after]) as out:
                with self.assertRaises(InstallError):
                    efi.register("/dev/nvme0n1", dict(self.esp, firmware=expected))
                self.assertEqual(out.call_count, 3)

    @unittest.skipUnless(os.name == "posix", "Needs executable shell scripts")
    def test_grub_chainloads_the_windows_uuid_and_fstab_stays_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for directory in ("etc/grub.d", "etc/default", "boot/grub"):
                (root / directory).mkdir(parents=True)
            efi.configure_menu(root, self.esp)
            entry = root / "etc/grub.d/10_windows_nautical"
            cfg = root / "boot/grub/grub.cfg"
            cfg.write_bytes(subprocess.check_output([entry]))
            efi.verify_menu(root, self.esp)
            if shutil.which("grub-script-check"):
                subprocess.run(["grub-script-check", cfg], check=True)
            self.assertIn("GRUB_TIMEOUT_STYLE=menu", (root / "etc/default/grub").read_text())
            self.assertIn("chainloader ($win)/" + efi.MICROSOFT, cfg.read_text())
            fstab = root / "etc/fstab"
            original = fstab.read_text()
            self.assertIn(f'UUID={self.esp["uuid"]} /boot/efi vfat ro,', original)
            fstab.write_text(original.replace(" ro,", " rw,"))
            with self.assertRaises(InstallError):
                efi.verify_menu(root, self.esp)
            fstab.write_text(original)
            cfg.write_text("")
            with self.assertRaises(InstallError):
                efi.verify_menu(root, self.esp)

    def test_existing_efi_files_preserved_and_loader_never_replaced(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(efi, "require_space"):
            root = Path(tmp)
            esp = root / "esp"
            loader = root / "stage.efi"
            # Minimal PE header sufficient for the installer header validator.
            data = bytearray(512)
            data[:2] = b"MZ"
            struct.pack_into("<I", data, 60, 128)
            data[128:134] = b"PE\0\0\x64\x86"
            data[152:154] = b"\x0b\x02"
            data[220:222] = b"\x0a\0"
            loader.write_bytes(data)
            for name in (efi.MICROSOFT, "EFI/Microsoft/Boot/BCD", "EFI/BOOT/BOOTX64.EFI", "EFI/Lenovo/oem.efi"):
                dest = esp / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data + name.encode())
            original = efi.check_original(esp)
            efi.create_only(esp, loader, original)
            self.assertEqual(efi.inventory(esp), {**original, "efi/nautical": None,
                                                  efi.LOADER.lower(): efi.digest(loader)})
            loader.write_bytes(data + b"replacement")
            with self.assertRaises(InstallError):
                efi.create_only(esp, loader, original)
            self.assertEqual((esp / efi.LOADER).read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
