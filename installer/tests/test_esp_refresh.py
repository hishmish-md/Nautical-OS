"""Rescans may renumber the same ESP. Test a synthetic GPT, sysfs tree and EFI files."""
from contextlib import contextmanager, ExitStack, nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "overlay/usr/lib/nautical-installer"))
sys.path.insert(0, str(HERE))

import alongside
import alongside_efi as efi
import alongside_gpt as gpt
import alongside_ui
import target
import windows_fixture as win
from disk_guard import InstallError


def fake_loader(path):
    data = bytearray(512)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    data[128:134] = b"PE\0\0\x64\x86"
    data[152:154] = b"\x0b\x02"
    data[220:222] = b"\x0a\0"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@unittest.skipUnless(hasattr(os, "memfd_create"), "Needs anonymous Linux memory files")
class ESPRefresh(unittest.TestCase):
    node = "/dev/nvme987n4"
    esp = node + "p1"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.fat = self.tmp / "shared"
        fake_loader(self.fat / efi.MICROSOFT)
        fake_loader(self.fat / "EFI/BOOT/BOOTX64.EFI")
        self.bcd = self.fat / "EFI/Microsoft/Boot/BCD"
        self.bcd.write_bytes(b"reviewed Windows boot configuration")
        stack.enter_context(patch.object(efi, "require_space"))

        self.fd = os.memfd_create("esp-revalidation")
        stack.callback(os.close, self.fd)
        self.disk = dict(node=self.node, diskseq=17, devnum=os.makedev(259, 0),
                         size=win.SECTORS * win.SECTOR, sector=win.SECTOR, ptuuid=str(win.DISK_ID))
        # Windows shrank C: before installation. Both new Linux partitions precede WinRE.
        start = win.RECOVERY - 48 * 1024 * win.MIB
        root = start + 2 * 1024 * win.MIB
        layout = [(kind, first, start - 1 if kind == gpt.DATA else last, flags, name)
                  for kind, first, last, flags, name in win.LAYOUT]
        self.original = self.gpt(layout)
        self.current = self.gpt(layout + [(gpt.LINUX, start, root - 1, 0, "Nautical boot"),
                                          (gpt.LINUX, root, win.RECOVERY - 1, 0, "Nautical root")])
        self.firmware = {"order": ["0001", "0003"], "windows": "0001", "record": "original"}
        esp = self.original.parts[0]
        self.reviewed = dict(device=self.esp, number=esp.number, start=esp.start, size=esp.size,
                             guid=esp.guid, uuid="F21D-390A", devnum=os.makedev(259, 1),
                             files=efi.check_original(self.fat), firmware=deepcopy(self.firmware))
        self.state = dict(review=dict(disk=deepcopy(self.disk), esp=self.reviewed,
                                      original=self.original.digest()), expected=self.current.digest(),
                          additions=[dict(guid=p.guid) for p in self.current.parts[-2:]])

        # Follow actual sysfs parent, geometry and device checks with no real block devices.
        self.block = self.tmp / "block"
        self.parent = self.block / Path(self.node).name
        (self.parent / "queue").mkdir(parents=True)
        (self.parent / "queue/logical_block_size").write_text(str(win.SECTOR))
        (self.parent / "size").write_text(str(win.SECTORS))
        (self.parent / "diskseq").write_text("17")
        self.devices = {self.node: self.disk["devnum"]}
        self.guids = {}
        for p in self.current.parts:
            path = alongside.part_node(self.node, p.number)
            self.devices[path] = os.makedev(259, p.number + 20)
            self.guids[path] = p.guid
            folder = self.parent / Path(path).name
            folder.mkdir()
            (self.block / folder.name).symlink_to(folder)
            for field, value in dict(dev=f"259:{p.number + 20}", partition=p.number,
                                     start=p.start, size=p.size).items():
                (folder / field).write_text(str(value))
        self.partition = self.block / Path(self.esp).name
        self.blkid = dict(TYPE="vfat", VERSION="FAT32", UUID=self.reviewed["uuid"],
                          PART_ENTRY_UUID=esp.guid)
        self.uuids = self.blkid["UUID"]
        self.mounts = []
        self.fsck = Mock(return_value=SimpleNamespace(returncode=0))
        stack.enter_context(patch.object(alongside, "BLOCK", self.block))
        fake_os = SimpleNamespace(**dict(vars(os), open=self.open_disk, lstat=self.devstat,
                                         stat=self.devstat, fstat=lambda fd: self.devstat(self.node)))
        for module in (efi, alongside):
            stack.enter_context(patch.object(module, "os", fake_os))
            stack.enter_context(patch.object(module, "output", self.output))
        stack.enter_context(patch.object(efi, "subprocess", SimpleNamespace(
            run=self.fsck, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT)))
        stack.enter_context(patch.object(efi, "read_firmware", side_effect=lambda _: deepcopy(self.firmware)))
        self.real_mounted = efi.mounted
        stack.enter_context(patch.object(efi, "mounted", self.mounted))
        self.register = stack.enter_context(patch.object(efi, "register"))

    def gpt(self, layout):
        with patch.object(win, "LAYOUT", layout):
            for sector, data in win.extents():
                os.pwrite(self.fd, data, sector * win.SECTOR)
        return gpt.read_gpt(self.fd, self.disk["size"], win.SECTOR)

    def devstat(self, path):
        return SimpleNamespace(st_mode=stat.S_IFBLK, st_rdev=self.devices[path])

    def open_disk(self, path, flags):
        self.assertEqual(path, self.node)
        self.assertEqual(flags, os.O_RDONLY | os.O_NOFOLLOW)
        return os.dup(self.fd)

    def output(self, program, *args):
        if program == "lsblk" and "PARTUUID" in args:
            return self.guids[args[-1]]
        if program == "lsblk" and "UUID" in args:
            return self.uuids
        if program == "blkid":
            self.assertIn("-p", args, "Avoid cached signatures after rereading the GPT")
            self.assertEqual(args[-1], self.esp)
            return self.blkid[args[args.index("-s") + 1]]
        self.fail(f"Unexpected command: {program} {args}")

    @contextmanager
    def mounted(self, esp, *, write=False):
        efi.check_device(esp)
        self.mounts.append("rw" if write else "ro")
        yield self.fat

    def test_rescan_accepts_only_device_number_change_after_full_recheck(self):
        original = deepcopy(self.state)
        with self.assertRaises(InstallError):
            efi.check_device(self.reviewed)
        fresh = alongside.refresh_esp(self.state)
        self.assertEqual(fresh, dict(self.reviewed, devnum=self.devices[self.esp]))
        self.assertEqual(self.state, original)
        self.assertEqual(self.mounts, ["ro"])
        self.assertEqual(self.fsck.call_args.args[0], ["fsck.fat", "-n", self.esp])
        efi.check_device(fresh)
        for field in ("PART_ENTRY_UUID", "UUID"):
            with self.subTest(field=field), patch.dict(self.blkid, {field: "stale"}), self.assertRaises(InstallError):
                efi.check_device(fresh)
        self.devices[self.esp] += 1
        with self.assertRaises(InstallError):
            efi.check_device(fresh)
        self.assertEqual(self.fsck.call_count, 2)

    def test_stale_parent_disk_or_unexpected_gpt_prevents_probe(self):
        with patch.object(alongside.os, "fstat", return_value=SimpleNamespace(st_rdev=998)), \
                self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        for field, value in (("diskseq", 18), ("devnum", 999), ("ptuuid", "different")):
            with self.subTest(field=field), patch.dict(self.state["review"]["disk"], {field: value}):
                with self.assertRaises(InstallError):
                    alongside.refresh_esp(self.state)
        self.state["expected"] = self.original.digest()
        with self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        self.assertEqual(self.mounts, [])

    def test_wrong_kernel_partition_identity_prevents_probe(self):
        for name, value in (("partition", "2"), ("dev", "259:1"), ("size", "1"), ("start", "0")):
            path = self.partition / name
            original = path.read_text()
            path.write_text(value)
            with self.subTest(field=name), self.assertRaises(InstallError):
                alongside.refresh_esp(self.state)
            path.write_text(original)
        with patch.dict(self.guids, {self.esp: self.current.parts[1].guid}), self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        # Even a clone reporting all the same IDs has the wrong physical parent.
        other = self.tmp / "another-disk"
        self.partition.resolve().rename(other)
        self.partition.unlink()
        self.partition.symlink_to(other)
        with self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        self.assertEqual(self.mounts, [])

    def test_esp_review_may_not_be_retargeted(self):
        for change in (dict(number=2), dict(guid=self.current.parts[2].guid), dict(start=4096),
                       dict(size=1), dict(device=self.node + "p2")):
            with self.subTest(change=change), patch.dict(self.reviewed, change), self.assertRaises(InstallError):
                alongside.refresh_esp(self.state)
        self.assertNotIn("rw", self.mounts)

    def test_spoofed_or_unclean_fat_volume_and_changed_boot_content_rejected(self):
        for field, value in (("TYPE", "ntfs"), ("VERSION", "FAT16"), ("PART_ENTRY_UUID", "different"),
                             ("UUID", "AB12-4321")):
            with self.subTest(field=field), patch.dict(self.blkid, {field: value}), \
                    patch.object(self, "uuids", self.blkid["UUID"]), self.assertRaises(InstallError):
                alongside.refresh_esp(self.state)
        with patch.object(self, "uuids", self.uuids + "\n" + self.uuids), self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        with patch.object(self.fsck.return_value, "returncode", 1), self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        with patch.dict(self.firmware, record="changed"), self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        self.bcd.write_bytes(b"modified")
        with self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        self.assertNotIn("rw", self.mounts)
        self.register.assert_not_called()

    @contextmanager
    def apply_session(self):
        for key, value in (("alongside", self.state), ("verified", {"profile": "none"}), ("disks", [])):
            (self.tmp / f"{key}.json").write_text(json.dumps(value))
        storage = Mock()
        storage.value.return_value = []
        real_handle = alongside.disk_handle
        new_number = self.devices[self.esp]
        self.devices[self.esp] = self.reviewed["devnum"]

        def simulated_append(disk, *, writing=False):
            return nullcontext((self.fd, self.original)) if writing else real_handle(disk)

        with ExitStack() as stack:
            def stub(module, name, **kwargs):
                return stack.enter_context(patch.object(module, name, **kwargs))

            stub(alongside, "session", return_value=self.tmp)
            stub(alongside, "identity", return_value=self.disk)
            stub(alongside, "inspect", return_value=deepcopy(self.state["review"]))
            stub(alongside, "disk_handle", side_effect=simulated_append)
            stub(alongside, "check_unused")
            stub(alongside_ui, "confirm")
            stub(gpt, "rehearse", return_value=self.current)
            append = stub(gpt, "append", return_value=self.current)

            def settle():
                if append.called:
                    self.devices[self.esp] = new_number

            stub(alongside, "settle", side_effect=settle)
            make = stub(alongside, "create_filesystems", return_value=[])
            yield storage, make

    def test_apply_uses_fresh_esp_for_format_and_boot_preserving_original_review(self):
        with self.apply_session() as (storage, make):
            def on_format(state):
                self.assertEqual(self.mounts, ["ro"])
                self.assertEqual(state["review"]["esp"]["devnum"], self.devices[self.esp])
                return []

            make.side_effect = on_format
            alongside.apply(storage, Mock())
            make.assert_called_once()
        self.assertEqual(json.loads((self.tmp / "alongside.json").read_text()), self.state)
        saved = json.loads((self.tmp / "confirmed.json").read_text())["alongside"]
        self.assertEqual(saved["review"]["esp"], dict(self.reviewed, devnum=self.devices[self.esp]))

    def test_apply_never_formats_if_windows_changes_after_append(self):
        with self.apply_session() as (storage, make):
            self.bcd.write_bytes(b"unexpected")
            with self.assertRaises(InstallError):
                alongside.apply(storage, Mock())
            make.assert_not_called()
            storage.insert.assert_not_called()
            self.assertFalse((self.tmp / "confirmed.json").exists())
            self.assertTrue((self.tmp / "append.started").exists())
            self.register.assert_not_called()

    def test_missing_or_ambiguous_esp_rejected_even_if_digest_matches(self):
        for entry, kind in ((0, gpt.DATA), (1, gpt.ESP)):
            layout = list(win.LAYOUT)
            layout[entry] = (kind, *layout[entry][1:])
            self.state["expected"] = self.gpt(layout).digest()
            with self.subTest(entry=entry), self.assertRaises(InstallError):
                alongside.refresh_esp(self.state)
        self.assertEqual(self.mounts, [])

    def test_disk_replacement_during_read_only_probe_stops_refresh(self):
        def replace_disk(_):
            (self.parent / "diskseq").write_text("18")
            return self.firmware

        with patch.object(efi, "read_firmware", side_effect=replace_disk), self.assertRaises(InstallError):
            alongside.refresh_esp(self.state)
        self.assertEqual(self.mounts, ["ro"])

    def test_wrong_mount_rejected_and_unmounted_even_when_source_path_matches(self):
        # The directory on the test filesystem has a different st_dev, simulating
        # the kernel mounting a different device behind the same path.
        fresh = alongside.refresh_esp(self.state)
        self.devices[self.esp] = fresh["devnum"] = self.tmp.stat().st_dev + 1
        self.fsck.reset_mock()

        def output(program, *args):
            if program == "findmnt":
                return self.esp if "SOURCE" in args else "rw,nodev,nosuid,noexec"
            return self.output(program, *args)

        with patch.object(efi, "session", return_value=self.tmp), patch.object(efi, "output", output), \
                patch.object(efi.os, "path", SimpleNamespace(samefile=lambda a, b: a == b)):
            with self.assertRaises(InstallError), self.real_mounted(fresh, write=True):
                self.fail("An unverified mount must never be exposed to the loader writer")
        self.assertEqual([c.args[0][0] for c in self.fsck.call_args_list], ["fsck.fat", "mount", "umount"])
        self.assertFalse(list(self.tmp.glob("efi-*")))

    def test_volume_selection_rechecks_actual_fs_uuid_and_never_returns_esp(self):
        entries = [dict(device=alongside.part_node(self.node, number), mountPoint=mount, fs=fs,
                        uuid="vol-" + str(number), claimed=True)
                   for number, mount, fs in ((5, "/boot", "ext4"), (6, "/", "btrfs"))]
        confirmed = dict(node=self.node, alongside=self.state, partitions=deepcopy(entries))
        live = {p["device"]: p["uuid"] for p in entries}

        def output(cmd, *args):
            if cmd == "blkid" and "UUID" in args:
                return live[args[-1]]
            return self.output(cmd, *args)

        with patch.object(alongside, "output", output):
            selected = alongside.volumes(confirmed, entries)
            self.assertEqual(set(selected), {"/boot", "/"})
            self.assertEqual({p["device"] for p in selected.values()}, set(live))
            for part in entries:
                with patch.dict(live, {part["device"]: "other"}), self.assertRaises(InstallError):
                    alongside.volumes(confirmed, entries)
            for change in (dict(device=self.esp), dict(mountPoint="/boot/efi"), dict(luksUuid="x")):
                with self.subTest(change=change), patch.dict(entries[0], change), \
                        patch.dict(confirmed["partitions"][0], change), self.assertRaises(InstallError):
                    alongside.volumes(confirmed, entries)

    def configure(self, during_install=lambda: None):
        root = self.tmp / "target"
        for folder in ("etc/grub.d", "etc/default", "boot"):
            (root / folder).mkdir(parents=True)
        fresh = alongside.refresh_esp(self.state)
        self.state["review"]["esp"] = fresh
        staged = False
        installers = []

        @contextmanager
        def stage(path):
            nonlocal staged
            self.assertEqual(path, root)
            staged = True
            try:
                yield
            finally:
                staged = False

        def command(*cmd):
            if "grub-mkconfig" in cmd:
                generator = root / "etc/grub.d/10_windows_nautical"
                menu = subprocess.check_output([generator])
                (root / "boot/grub/grub.cfg").write_bytes(menu)
            if "grub-install" in cmd:
                self.assertTrue(staged)
                self.assertEqual(cmd[:3], ("chroot", root, "grub-install"))
                self.assertIn("--no-nvram", cmd)
                self.assertIn("--efi-directory=/boot/efi", cmd)
                self.assertNotIn("--removable", cmd)
                self.assertNotIn("rw", self.mounts)
                fake_loader(root / "boot/efi" / efi.LOADER)
                installers.append(cmd)
                during_install()

        with ExitStack() as stack:
            for name in ("write_subvolumes", "write_keyboard", "boot_settings", "write_recovery", "check_boot_files"):
                stack.enter_context(patch.object(target, name))
            direct = stack.enter_context(patch.object(target, "register_efi_entry"))
            stack.enter_context(patch.object(target, "command", command))
            stack.enter_context(patch.object(efi, "staging", stage))
            target.configure(root, {"/": {}}, Mock(), Mock(), dual=self.state)
            direct.assert_not_called()
        self.assertEqual(len(installers), 1)
        return fresh

    def test_staged_grub_uses_revalidated_esp_and_preserves_all_original_files(self):
        fresh = self.configure()
        loader = self.fat / efi.LOADER
        self.assertEqual(self.mounts, ["ro", "rw", "ro"])
        self.assertEqual(efi.inventory(self.fat), {**self.reviewed["files"], "efi/nautical": None,
                                                   efi.LOADER.lower(): efi.digest(loader)})
        self.register.assert_called_once_with(self.node, fresh)

    def test_gpt_drift_while_staging_stops_before_shared_esp_write(self):
        with self.assertRaises(InstallError):
            self.configure(lambda: self.gpt(win.LAYOUT))
        self.assertEqual(self.mounts, ["ro"])
        self.assertEqual(efi.inventory(self.fat), self.reviewed["files"])
        self.register.assert_not_called()

    def test_changed_boot_files_before_publish_prevent_loader_creation(self):
        with self.assertRaises(InstallError):
            self.configure(lambda: self.bcd.write_bytes(b"unexpected"))
        self.assertFalse((self.fat / "EFI/Nautical").exists())
        self.register.assert_not_called()

    def test_failed_readback_prevents_firmware_registration(self):
        @contextmanager
        def corrupt_after_write(esp, *, write=False):
            with self.mounted(esp, write=write) as folder:
                yield folder
            if write:
                (folder / efi.LOADER).write_bytes(b"corrupted copy")

        with patch.object(efi, "mounted", corrupt_after_write), self.assertRaises(InstallError):
            self.configure()
        self.assertEqual(self.mounts, ["ro", "rw", "ro"])
        self.register.assert_not_called()


if __name__ == "__main__":
    unittest.main()
