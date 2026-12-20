"""Offline fixtures only. No device discovery, root, disk writes or mounts."""
from contextlib import ExitStack
import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

HERE = Path(__file__).resolve().parents[1]
OVERLAY = HERE / "overlay"
LIB = OVERLAY / "usr/lib/nautical-installer"
CONFIG = OVERLAY / "etc/calamares"
sys.path.insert(0, str(LIB))
sys.path.insert(0, str(HERE / "tests"))

import disk_guard
import media
import target
import windows_fixture
from disk_guard import GIB, InstallError


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class TempCase(unittest.TestCase):
    def setUp(self):
        testing = HERE / ".research" if os.name == "nt" else None
        if testing:
            testing.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="nautical-installer-", dir=testing)
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()


class ConfigTests(unittest.TestCase):
    def test_sequence_and_assets(self):
        settings = load(CONFIG / "settings.conf")
        self.assertTrue(settings["prompt-install"])
        self.assertTrue(settings["disable-cancel-during-exec"])
        steps, jobs, end = settings["sequence"]
        self.assertEqual(steps["show"][-1], "summary")
        self.assertIn("packagechooser@model", steps["show"])
        self.assertEqual(jobs["exec"][:4], ["nauticalverify", "partition", "mount", "nauticaldeploy"])
        self.assertEqual(jobs["exec"][-2:], ["nauticalconfigure", "umount"])
        self.assertEqual(end["show"], ["finished"])
        for job in jobs["exec"]:
            if job.startswith("nautical"):
                path = OVERLAY / "usr/lib/calamares/modules" / job
                module = load(path / "module.desc")
                self.assertEqual(module["name"], job)
                self.assertTrue((path / module["script"]).is_file())
        brand = CONFIG / "branding" / settings["branding"]
        self.assertEqual(load(brand / "branding.desc")["componentName"], settings["branding"])
        chooser = load(OVERLAY / "usr/share/nautical-installer/models.conf")
        self.assertEqual(chooser["default"], "none")
        self.assertEqual([m["id"] for m in chooser["items"]], ["none", "light", "full"])
        for item in chooser["items"]:
            ET.parse(brand / item["screenshot"])
        ET.parse(brand / "welcome.svg")

    def test_partition_contract(self):
        layout = load(CONFIG / "modules/partition.conf")
        self.assertEqual(layout["initialPartitioningChoice"], "none")
        self.assertFalse(layout["allowManualPartitioning"])
        self.assertEqual(layout["luksGeneration"], "luks2")
        self.assertEqual([(p["mountPoint"], p["noEncrypt"]) for p in layout["partitionLayout"]],
                         [("/boot", True), ("/", False)])
        mounts = load(CONFIG / "modules/mount.conf")
        self.assertEqual({p["mountPoint"]: p["subvolume"] for p in mounts["btrfsSubvolumes"]},
                         target.SUBVOLUMES)
        self.assertNotIn("efivarfs", str(mounts["extraMounts"]))
        self.assertNotIn("docker", str(load(CONFIG / "modules/users.conf")["defaultGroups"]))

    @unittest.skipUnless(os.environ.get("CALAMARES_SOURCE"), "Set CALAMARES_SOURCE to validate upstream schemas")
    def test_upstream_schemas(self):
        import jsonschema
        upstream = Path(os.environ["CALAMARES_SOURCE"]) / "src/modules"
        for config in sorted((CONFIG / "modules").glob("*.conf")):
            schema = upstream / config.stem / (config.stem + ".schema.yaml")
            with self.subTest(module=config.stem):
                self.assertTrue(schema.is_file())
                rules = load(schema)
                # Calamares 3.4.3 names the generic, unversioned meta-schema.
                # Resolve it locally so CI consistently uses the same dialect.
                if rules.get("$schema") == "https://json-schema.org/schema#":
                    rules["$schema"] = jsonschema.Draft202012Validator.META_SCHEMA["$id"]
                jsonschema.validate(load(config), rules)

    def test_scripts_parse(self):
        scripts = [LIB / "eligible", LIB / "start", *OVERLAY.rglob("*.py")]
        for script in scripts:
            compile(script.read_bytes(), str(script), "exec")

    def test_pkgbuild_patch_hash_and_guard_version_aligned(self):
        pkg_dir = HERE / "package"
        pkgbuild = (pkg_dir / "PKGBUILD").read_text(encoding="utf-8")
        patch_hash = sha(pkg_dir / "nautical-disk-guard.patch")
        self.assertIn(patch_hash, pkgbuild)
        self.assertIn("dedicated-disk-v3", pkgbuild)
        self.assertIn("dedicated-disk-v3", (LIB / "start").read_text(encoding="utf-8"))
        repo = HERE.parent
        for rel in ("build/release.sh", "qa/verify-image.sh"):
            path = repo / rel
            if path.is_file():
                self.assertIn("dedicated-disk-v3", path.read_text(encoding="utf-8"))

    def test_overlay_and_package_files_use_lf_line_endings(self):
        files = [
            HERE / "package/PKGBUILD",
            HERE / "package/nautical-disk-guard.patch",
            LIB / "disk_guard.py",
            LIB / "eligible",
            LIB / "start",
            CONFIG / "modules/partition.conf",
            CONFIG / "branding/nautical/stylesheet.qss",
            OVERLAY / "usr/share/nautical-installer/models.conf",
            OVERLAY / "usr/share/applications/nautical-install.desktop",
            HERE / "README.md",
        ]
        for path in files:
            with self.subTest(path=str(path)):
                self.assertNotIn(b"\r\n", path.read_bytes())


class DiskTests(TempCase):
    @unittest.skipUnless(hasattr(os, "memfd_create") and shutil.which("sfdisk"), "Uses a Linux memory file")
    def test_windows_witness_gpt_is_selectable_when_unmounted_and_blocked_when_mounted(self):
        fd = os.memfd_create("nautical-synthetic-windows-disk")
        with os.fdopen(fd, "w+b") as disk:
            for sector, block in windows_fixture.extents():
                disk.seek(sector * windows_fixture.SECTOR)
                disk.write(block)
            disk.flush()
            self.assertEqual(disk.tell(), 96 * GIB)
            # Use an anonymous memory file. No host device or loop mount is opened.
            raw = subprocess.check_output(["sfdisk", "--json", f"/proc/self/fd/{fd}"], pass_fds=(fd,))
            table = json.loads(raw)["partitiontable"]
            self.assertEqual(table["label"], "gpt")
            self.assertEqual([item["type"].lower() for item in table["partitions"]],
                             [item[0] for item in windows_fixture.LAYOUT])
            populated = dict(path="/dev/vdb", type="disk", ro=False, rm=False, tran="virtio",
                             fstype=None, pttype=table["label"], mountpoints=[None],
                             children=table["partitions"], size=disk.tell())
            disk_guard.validate_record("/dev/vdb", populated, 80)
            summary, has_data = disk_guard.summarize_layout(populated)
            self.assertTrue(has_data)
            self.assertIn("GPT (4 partitions:", summary)

            mounted_children = [dict(table["partitions"][0], mountpoints=["/mnt/windows"]),
                                *table["partitions"][1:]]
            with self.assertRaises(InstallError):
                disk_guard.validate_record("/dev/vdb", {**populated, "children": mounted_children}, 80)

    def test_accept_unmounted_internal_disks_and_reject_protected_or_invalid_ones(self):
        blank = dict(path="/dev/vda", type="disk", ro=False, rm=False, tran=None, fstype=None,
                     pttype=None, mountpoints=[None], size=80 * GIB)
        # Empty/RAW, MBR with 0 partitions, GPT with partitions, and whole-disk formatted are all allowed.
        for allowed in (
            blank,
            {**blank, "pttype": "dos", "children": []},
            {**blank, "pttype": "gpt", "children": [{"path": "/dev/vda1", "fstype": "ntfs", "mountpoints": [None]}]},
            {**blank, "fstype": "ext4"},
            {**blank, "fstype": "ntfs"},
            {**blank, "fstype": "crypto_LUKS"},
            {**blank, "tran": "nvme"},
            {**blank, "tran": "sata"},
        ):
            with self.subTest(allowed=allowed):
                disk_guard.validate_record("/dev/vda", allowed, 80)

        # Live boot media, removable, USB, read-only, mounted, active swap, iso9660, undersized rejected.
        for edit in (
            dict(type="part"),
            dict(path="/dev/vdb"),
            dict(ro=True),
            dict(ro=1),
            dict(rm=True),
            dict(rm=1),
            dict(tran="usb"),
            dict(tran="mmc"),
            dict(fstype="iso9660"),
            dict(children=[{"path": "/dev/vda1", "fstype": "iso9660", "mountpoints": [None]}]),
            dict(mountpoints=["/"]),
            dict(children=[{"path": "/dev/vda1", "fstype": "vfat", "mountpoints": ["/run/archiso/bootmnt"]}]),
            dict(children=[{"path": "/dev/vda2", "fstype": "swap", "mountpoints": ["[SWAP]"]}]),
            dict(children=[{"path": "/dev/vda1", "children": [{"path": "/dev/mapper/crypt", "mountpoints": ["/mnt"]}]}]),
            dict(size=80 * GIB - 1),
        ):
            with self.subTest(edit=edit), self.assertRaises(InstallError):
                disk_guard.validate_record("/dev/vda", {**blank, **edit}, 80)

        with self.assertRaisesRegex(InstallError, "live boot medium"):
            disk_guard.validate_record("/dev/vda", blank, 80, protected=frozenset({"/dev/vda"}))

    def test_protected_live_disks_resolves_bootmnt_partitions_and_slaves(self):
        mountinfo = self.folder / "mountinfo"
        mountinfo.write_text(
            "25 1 0:23 / / rw,relatime - overlay airootfs rw\n"
            "35 25 8:17 / /run/archiso/bootmnt ro,relatime - iso9660 /dev/sdb1 ro\n"
            "36 25 259:1 / /run/archiso/extra ro,relatime - ext4 /dev/nvme0n1p1 ro\n"
            "40 25 253:0 / /run/archiso/ventoy ro,relatime - iso9660 /dev/mapper/ventoy ro\n"
            "45 25 8:33 / /mnt/data rw,relatime - ext4 /dev/sdc1 rw\n",
            encoding="utf-8",
        )
        sys_block = self.folder / "sys/class/block"
        sys_dev = self.folder / "sys/dev/block"
        real_sdd = self.folder / "sys/devices/virtual/block/sdd"
        (real_sdd / "sdd1").mkdir(parents=True)
        (real_sdd / "sdd1/partition").write_text("1\n")
        (sys_block / "dm-0/slaves").mkdir(parents=True)
        (sys_block / "dm-0/slaves/sdd1").mkdir(parents=True)
        sys_dev.mkdir(parents=True)
        if os.name == "posix":
            (sys_block / "sdd").symlink_to(real_sdd)
            (sys_block / "sdd1").symlink_to(real_sdd / "sdd1")
            (sys_dev / "253:0").symlink_to(sys_block / "dm-0")
        protected = disk_guard.protected_live_disks(
            mountinfo=mountinfo, sys_block=sys_block, sys_dev_block=sys_dev
        )
        self.assertIn("/dev/sdb", protected)
        self.assertIn("/dev/nvme0n1", protected)
        self.assertNotIn("/dev/sdc", protected)
        if os.name == "posix":
            self.assertIn("/dev/sdd", protected)

    def test_active_holders_detected_on_disk_or_partition(self):
        sysdev = self.folder / "nvme1n1"
        (sysdev / "holders").mkdir(parents=True)
        (sysdev / "nvme1n1p1/holders").mkdir(parents=True)
        (sysdev / "nvme1n1p1/partition").write_text("1\n")
        self.assertFalse(disk_guard._has_active_holders(sysdev))
        (sysdev / "nvme1n1p1/holders/dm-0").touch()
        self.assertTrue(disk_guard._has_active_holders(sysdev))
        (sysdev / "nvme1n1p1/holders/dm-0").unlink()
        (sysdev / "holders/dm-1").touch()
        self.assertTrue(disk_guard._has_active_holders(sysdev))

    def test_identical_dual_nvme_disambiguation_and_html_escaping(self):
        mbr_summary, mbr_has_data = disk_guard.summarize_layout(
            {"pttype": "dos", "fstype": None, "children": []}
        )
        raw_summary, raw_has_data = disk_guard.summarize_layout(
            {"pttype": None, "fstype": None, "children": []}
        )
        self.assertEqual(mbr_summary, "MBR (0 partitions)")
        self.assertTrue(mbr_has_data)
        self.assertEqual(raw_summary, "Empty / RAW (no partition table)")
        self.assertFalse(raw_has_data)

        disk_a = disk_guard.format_disk_presentation(
            "/dev/nvme2n1",
            model="Synthetic NVMe Pro 250GB",
            size=250_059_350_016,
            serial="TEST_SER_ALPHA_1111.",
            wwn="eui.0000111122223333",
            tran="nvme",
            by_id="/dev/disk/by-id/nvme-Synthetic_NVMe_Pro_250GB_TEST_SER_ALPHA_1111",
            pci="0000:06:00.0",
            layout_summary=mbr_summary,
            has_existing_data=mbr_has_data,
        )
        disk_b = disk_guard.format_disk_presentation(
            "/dev/nvme3n1",
            model="Synthetic NVMe Pro 250GB",
            size=250_059_350_016,
            serial="TEST_SER_BETA_2222.",
            wwn="eui.0000111122224444",
            tran="nvme",
            by_id="/dev/disk/by-id/nvme-Synthetic_NVMe_Pro_250GB_TEST_SER_BETA_2222",
            pci="0000:0c:00.0",
            layout_summary=raw_summary,
            has_existing_data=raw_has_data,
        )
        self.assertNotEqual(disk_a["dropdown_label"], disk_b["dropdown_label"])
        for field in ("dropdown_label", "tooltip", "summary_html", "banner_html", "erase_label_html", "confirm_html"):
            self.assertIn("TEST_SER_ALPHA_1111.", disk_a[field])
            self.assertIn("0000:06:00.0", disk_a[field])
            self.assertIn("TEST_SER_BETA_2222.", disk_b[field])
            self.assertIn("0000:0c:00.0", disk_b[field])
        for field in ("tooltip", "summary_html", "banner_html", "confirm_html"):
            self.assertIn("/dev/disk/by-id/nvme-Synthetic_NVMe_Pro_250GB_TEST_SER_ALPHA_1111", disk_a[field])
            self.assertIn("MBR (0 partitions)", disk_a[field])
        self.assertIn("Existing partition table or data", disk_a["banner_html"])
        self.assertNotIn("Existing partition table or data", disk_b["banner_html"])

        # Untrusted model/serial strings must be HTML-escaped and stripped of bidi controls.
        evil = disk_guard.format_disk_presentation(
            "/dev/vda",
            model=disk_guard._clean_text("Bad<script>alert(1)</script>\u202eDrive"),
            size=50 * GIB,
            serial=disk_guard._clean_text("SN<img src=x>"),
            wwn="",
            tran="virtio",
            by_id="",
            pci="",
            layout_summary="Empty / RAW (no partition table)",
            has_existing_data=False,
        )
        self.assertNotIn("<script>", evil["banner_html"])
        self.assertNotIn("<img", evil["banner_html"])
        self.assertNotIn("\u202e", evil["dropdown_label"])

    @unittest.skipUnless(os.name == "posix", "Requires symlinks")
    def test_probe_by_id_and_pci_address_ranking(self):
        fake_dev = self.folder / "dev"
        fake_dev.mkdir()
        target_node = fake_dev / "nvme2n1"
        target_node.touch()
        other_node = fake_dev / "nvme3n1"
        other_node.touch()
        by_id = self.folder / "by-id"
        by_id.mkdir()
        (by_id / "wwn-0x5000000000000001").symlink_to(target_node)
        (by_id / "nvme-eui.0000111122223333").symlink_to(target_node)
        (by_id / "nvme-Synth_SSD_SER1111_1").symlink_to(target_node)
        (by_id / "nvme-Synth_SSD_SER1111").symlink_to(target_node)
        (by_id / "nvme-Synth_SSD_SER1111-part1").symlink_to(target_node)
        (by_id / "nvme-Synth_SSD_SER2222").symlink_to(other_node)
        self.assertEqual(
            disk_guard.probe_by_id(str(target_node), by_id_dir=by_id),
            "/dev/disk/by-id/nvme-Synth_SSD_SER1111",
        )

        # Direct device/address file and NVMe multipath /sys/class/nvme fallback.
        sys_block = self.folder / "sys/class/block"
        sys_nvme = self.folder / "sys/class/nvme"
        (sys_block / "nvme2n1/device").mkdir(parents=True)
        (sys_block / "nvme2n1/device/address").write_text("0000:06:00.0\n")
        self.assertEqual(
            disk_guard.probe_pci_address("/dev/nvme2n1", sys_block=sys_block, sys_nvme=sys_nvme),
            "0000:06:00.0",
        )
        (sys_block / "nvme3n1").mkdir(parents=True)
        (sys_nvme / "nvme3").mkdir(parents=True)
        (sys_nvme / "nvme3/address").write_text("0000:0C:00.0\n")
        (sys_nvme / "nvme3/serial").write_text("TEST_SER_BETA_2222.\n")
        self.assertEqual(
            disk_guard.probe_pci_address("/dev/nvme3n1", sys_block=sys_block, sys_nvme=sys_nvme),
            "0000:0c:00.0",
        )
        self.assertEqual(
            disk_guard.probe_sysfs_serial("/dev/nvme3n1", sys_block=sys_block, sys_nvme=sys_nvme),
            "TEST_SER_BETA_2222.",
        )

    def test_confirmation_and_describe_bind_one_original_disk_and_verified_profile(self):
        record = dict(node="/dev/vda", fingerprint="initial", size=100 * GIB,
                      dropdown_label="Virtual disk - 100.0 GiB (/dev/vda)")
        (self.folder / "disks.json").write_text(json.dumps([record]))
        with patch.object(disk_guard, "session", return_value=self.folder), \
                patch.object(disk_guard, "check_firmware"), \
                patch.object(disk_guard, "identity", return_value=record) as identity:
            self.assertEqual(disk_guard.describe("/dev/vda")["dropdown_label"], record["dropdown_label"])
            with self.assertRaises(InstallError):
                disk_guard.describe("/dev/vdb")
            disk_guard.authorize("scan", record["node"])
            with self.assertRaises(FileNotFoundError):
                disk_guard.authorize("confirm", record["node"])
            (self.folder / "verified.json").write_text('{"profile":"full"}')
            identity.return_value = {**record, "fingerprint": "replacement"}
            with self.assertRaises(InstallError):
                disk_guard.authorize("confirm", record["node"])
            identity.return_value = record
            disk_guard.authorize("confirm", record["node"])
            identity.assert_called_with("/dev/vda", 80)
            with self.assertRaises(FileExistsError):
                disk_guard.authorize("confirm", record["node"])

    def test_firmware(self):
        (self.folder / "fw_platform_size").write_text("64\n")
        flags = self.folder / "efivars"
        flags.mkdir()
        boot = flags / "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
        boot.write_bytes(bytes(5))
        disk_guard.check_firmware(self.folder)
        for bad in (bytes(4) + b"\x01", bytes(3)):
            boot.write_bytes(bad)
            with self.assertRaises(InstallError):
                disk_guard.check_firmware(self.folder)

    def test_wrong_esp_and_mapper_injection_rejected(self):
        parts = [dict(mountPoint=mount, fs=fs, device=f"/dev/nvme2n1p{i}", claimed=True)
                 for i, (mount, fs) in enumerate((("/boot/efi", "fat32"), ("/boot", "ext4"), ("/", "btrfs")), 1)]
        target.volumes("/dev/nvme2n1", parts)
        parts[0]["device"] = "/dev/nvme0n1p1"
        with self.assertRaises(InstallError):
            target.volumes("/dev/nvme2n1", parts)
        identifier = "37ecc9f0-436d-4376-82b0-81918a48b511"
        self.assertEqual(target.encryption(dict(luksUuid=identifier, luksMapperName="vault")),
                         "rd.luks.name=" + identifier + "=vault")
        with self.assertRaises(InstallError):
            target.encryption(dict(luksUuid=identifier, luksMapperName='bad"$(bad)'))

    def test_uefi_registration_uses_only_the_verified_vm_disk(self):
        parts = [dict(mountPoint=mount, fs=fs, device=f"/dev/vda{i}", claimed=True)
                 for i, (mount, fs) in enumerate((("/boot/efi", "fat32"), ("/boot", "ext4"), ("/", "btrfs")), 1)]
        witness = dict(parts[0], device="/dev/vdb1")
        for ambiguous in ([witness, *parts], [*parts, witness]):
            with self.assertRaises(InstallError):
                target.volumes("/dev/vda", ambiguous)

        root = self.folder / "calamares-root-fixture"
        esp = root / "boot/efi/EFI"
        (esp / "Nautical").mkdir(parents=True)
        (esp / "Nautical/grubx64.efi").write_bytes(b"fixture")
        inputs = {"partitions": [dict(witness, mountPoint="", claimed=False), *parts],
                  "rootMountPoint": str(root)}
        storage = SimpleNamespace(value=inputs.get)
        with ExitStack() as stack:
            for name in ("validate_mount", "write_subvolumes", "write_keyboard", "boot_settings",
                         "command", "write_recovery", "label_boot_menu", "check_boot_files"):
                stack.enter_context(patch.object(target, name))
            stack.enter_context(patch.object(target.os.path, "ismount", return_value=True))
            register = stack.enter_context(patch.object(target, "register_efi_entry"))
            location, verified = target.mounted_target(storage, {"node": "/dev/vda"})
            parts[0]["device"] = witness["device"]
            inputs["partitions"] = [witness]  # A later lookup would now point at the second disk.
            target.configure(location, verified, storage, lambda _: None)
            register.assert_called_once_with("/dev/vda1")
            self.assertEqual((esp / "BOOT/BOOTX64.EFI").read_bytes(), b"fixture")

    def test_efi_reinstall_matches_partition_id_and_preserves_other_entries(self):
        guid = "37ecc9f0-436d-4376-82b0-81918a48b511"
        stale = "f7d16cf1-b7ea-4a6e-9070-a3e28de21019"
        before = ("BootOrder: 0000,0002,0004\nBoot0000* Windows Boot Manager\nBoot0002* Arch\n"
                  f"Boot0004* Nautical\tHD(1,GPT,{stale},0x800,0x10000)/\\EFI\\Nautical\\grubx64.efi\n")
        after = before + f"Boot000A* Nautical\tHD(1,GPT,{guid},0x800,0x10000)/File(\\EFI\\Nautical\\grubx64.efi)\n"
        with patch.object(Path, "is_dir", return_value=True), patch.object(target.shutil, "which", return_value="efibootmgr"):
            with patch.object(target, "output", side_effect=[guid, before, "", after, ""]) as invoke:
                target.register_efi_entry("/dev/nvme3n1p1")
                self.assertEqual(invoke.call_args_list[2].args[2:6], ("--disk", "/dev/nvme3n1", "--part", "1"))
                invoke.assert_called_with("efibootmgr", "--bootorder", "0000,0002,0004,000A")
            with patch.object(target, "output", side_effect=[guid, after.replace("0002,0004", "0002,0004,000A")]) as invoke:
                target.register_efi_entry("/dev/nvme3n1p1")
                self.assertEqual(invoke.call_count, 2)
            with patch.object(target, "output", side_effect=[guid, before, "", after.replace("0002,0004", "0004,0002")]) as invoke:
                target.register_efi_entry("/dev/nvme3n1p1")
                self.assertEqual(invoke.call_count, 4)

    def test_luks_uses_public_boot_theme_and_systemd_unlock(self):
        root = self.folder
        (root / "etc/default").mkdir(parents=True)
        grub = root / "etc/default/grub"
        grub.write_text('GRUB_CMDLINE_LINUX=""\n')
        base = root / "usr/share/grub/themes/nautical"
        base.mkdir(parents=True)
        (base / "theme.txt").write_text('desktop-image: "background.png"')
        (base / "background.png").write_bytes(b"test")
        (base / "private.key").write_text("exclude")
        identifier = "37ecc9f0-436d-4376-82b0-81918a48b511"
        snapshots = root / "etc/default/grub-btrfs/config"
        snapshots.parent.mkdir()
        snapshots.write_text("# distro defaults\n")
        (root / "etc/systemd").mkdir(exist_ok=True)
        (root / "etc/systemd/zram-generator.conf").write_text("[zram0]\n")
        target.boot_settings(root, dict(luksUuid=identifier, luksMapperName="vault"))
        initrd = (root / "etc/mkinitcpio.conf.d/90-nautical.conf").read_text()
        self.assertIn("btrfs ext4 overlay", initrd)
        self.assertIn("systemd-volatile-root.service", initrd)
        self.assertIn("/usr/lib/nautical/snapshot-fstab", initrd)
        self.assertIn("systemd.volatile=overlay nautical.snapshot=1", snapshots.read_text())
        for unit in ("snapper-cleanup.timer", "grub-btrfsd.service"):
            self.assertIn(f"systemd.mask={unit}", snapshots.read_text())
        self.assertNotIn("systemd.mask=", grub.read_text())
        self.assertIn("zswap.enabled=0", grub.read_text())
        self.assertNotIn("systemd.volatile", grub.read_text())
        copied = root / "boot/grub/themes/nautical"
        self.assertTrue((copied / "background.png").is_file())
        self.assertFalse((copied / "private.key").exists())
        config = grub.read_text()
        self.assertIn("rd.luks.name=" + identifier + "=vault", config)
        self.assertIn("GRUB_DISABLE_OS_PROBER=true", config)
        self.assertIn("GRUB_DISABLE_BOOTNEXT=true", config)
        self.assertIn("sd-encrypt", (root / "etc/mkinitcpio.conf.d/90-nautical.conf").read_text())


class KeyboardTests(TempCase):
    def setUp(self):
        super().setUp()
        config = load(CONFIG / "modules/keyboard.conf")
        self.x11 = self.folder / config["xOrgConfFileName"].lstrip("/")
        self.lua = self.folder / "etc/nautical/keyboard.lua"
        for path in (self.x11, self.lua):
            path.parent.mkdir(parents=True)

    def keyboard(self, layouts, variants="", switcher=None):
        # Calamares 3.4.3 SetKeyboardLayoutJob::writeX11Data output.
        lines = ['Section "InputClass"', '        Identifier "system-keyboard"',
                 '        MatchIsKeyboard "on"', f'        Option "XkbLayout" "{layouts}"',
                 f'        Option "XkbVariant" "{variants}"']
        if switcher is not None:
            lines.append(f'        Option "XkbOptions" "{switcher}"')
        lines.append("EndSection")
        text = "\n".join(lines) + "\n"
        self.x11.write_text(text)
        return text

    def test_single_layout_keeps_user_choice_and_x11(self):
        original = self.keyboard("us", "altgr-intl")
        target.write_keyboard(self.folder, "us", "altgr-intl")
        self.assertEqual(self.lua.read_text(), 'return { layout = "us", variant = "altgr-intl" }\n')
        self.assertEqual(self.x11.read_text(), original)

    def test_us_arabic_preserves_custom_switch_and_both_layouts(self):
        original = self.keyboard("us,ara", switcher="grp:win_space_toggle")
        target.write_keyboard(self.folder, "ara", "")
        self.assertEqual((self.folder / "etc/vconsole.conf").read_text(), "KEYMAP=us\n")
        self.assertEqual(self.lua.read_text(),
                         'return { layout = "us,ara", variant = "", options = "grp:win_space_toggle" }\n')
        self.assertEqual(self.x11.read_text(), original)

    def test_paired_console_uses_us_before_unlock_and_preserves_font(self):
        self.keyboard("us,ara", switcher="grp:alt_shift_toggle")
        path = self.folder / "etc/vconsole.conf"
        path.write_text("# KEYMAP=fr\nKEYMAP=ara\nFONT=test\n KEYMAP = ara")
        for _ in range(2):
            target.write_keyboard(self.folder, "ara", "")
            self.assertEqual(path.read_text(), "# KEYMAP=fr\nFONT=test\nKEYMAP=us\n")

    def test_single_layout_leaves_console_alone(self):
        self.keyboard("de")
        path = self.folder / "etc/vconsole.conf"
        path.write_text("KEYMAP=de-latin1\n")
        target.write_keyboard(self.folder, "de", "")
        self.assertEqual(path.read_text(), "KEYMAP=de-latin1\n")

    @unittest.skipUnless(os.name == "posix", "Requires symlink")
    def test_paired_console_refuses_an_indirect_target(self):
        self.keyboard("us,ara", switcher="grp:alt_shift_toggle")
        other = self.folder / "other"
        other.write_text("KEYMAP=fr\n")
        (self.folder / "etc/vconsole.conf").symlink_to(other)
        with self.assertRaises(InstallError):
            target.write_keyboard(self.folder, "ara", "")
        self.assertEqual(other.read_text(), "KEYMAP=fr\n")

    def test_second_layout_variant_does_not_replace_us_variant(self):
        original = self.keyboard("us,ara", "azerty", "grp:alt_shift_toggle")
        target.write_keyboard(self.folder, "ara", "azerty")
        self.assertEqual(self.x11.read_text(), original.replace('"azerty"', '",azerty"'))
        self.assertEqual(self.lua.read_text(),
                         'return { layout = "us,ara", variant = ",azerty", options = "grp:alt_shift_toggle" }\n')
        corrected = self.x11.read_bytes()
        target.write_keyboard(self.folder, "ara", "azerty")
        self.assertEqual(self.x11.read_bytes(), corrected)

    def test_malformed_or_ambiguous_layouts_are_rejected_before_writing(self):
        for layouts, variants, switcher, selected, variant in (
                ("us,ara", "", 'grp:x";os.exit()--', "ara", ""),
                ("us,ara", "", "grp:alt_shift_toggle,other:option", "ara", ""),
                ("us,ara", "", "grp:" + "x" * 200, "ara", ""),
                ("us,ara", "", None, "ara", ""),
                ("us,ara,ru", "", "grp:alt_shift_toggle", "ara", ""),
                ("us,ara", "dvorak", "grp:alt_shift_toggle", "ara", "azerty"),
                ("us,ara", "", "grp:alt_shift_toggle", "ru", ""),
                ("us", "", None, "us,ara", ""),
                ("us", "", None, "us", '";print("oops")'),
                ("us", "", None, False, "")):
            with self.subTest(layout=layouts, switch=switcher):
                original = self.keyboard(layouts, variants, switcher)
                with self.assertRaises(InstallError):
                    target.write_keyboard(self.folder, selected, variant)
                self.assertFalse(self.lua.exists())
                self.assertEqual(self.x11.read_text(), original)

    def test_duplicate_group_switch_is_rejected(self):
        original = self.keyboard("us,ara", switcher="grp:alt_shift_toggle")
        self.x11.write_text(original.replace('EndSection', 'Option "XkbOptions" "grp:ctrl_shift_toggle"\nEndSection'))
        with self.assertRaises(InstallError):
            target.write_keyboard(self.folder, "ara", "")
        self.assertFalse(self.lua.exists())

    @unittest.skipUnless(os.environ.get("CALAMARES_SOURCE"), "Set CALAMARES_SOURCE to check upstream layout pairs")
    def test_all_pinned_non_ascii_layouts_retain_ascii_input(self):
        source = Path(os.environ["CALAMARES_SOURCE"]) / "src/modules/keyboard"
        table = (source / "non-ascii-layouts").read_text(encoding="utf-8")
        pairs = [row.split() for row in table.splitlines() if row.strip() and not row.startswith("#")]
        self.assertIn("ara", {row[0] for row in pairs})
        for selected, extra, extra_variant, _ in pairs:
            with self.subTest(layout=selected):
                self.assertEqual((extra, extra_variant), ("us", "-"))
                self.keyboard(f"{extra},{selected}", switcher="grp:alt_shift_toggle")
                target.write_keyboard(self.folder, selected, "")
                self.assertIn(f'layout = "us,{selected}"', self.lua.read_text())
                self.assertIn('options = "grp:alt_shift_toggle"', self.lua.read_text())


class FstabTests(TempCase):
    def setUp(self):
        super().setUp()
        self.uuid = "e760ee37-cb3d-401f-b55b-20ac1a6c5916"
        self.enterContext(patch.object(target, "output", return_value=self.uuid))
        self.fstab = self.folder / "etc/fstab"
        self.fstab.parent.mkdir()
        self.boot = ("# Generated by Calamares\nUUID=1234-ABCD /boot/efi vfat defaults,umask=0077 0 2\n"
                     "UUID=17874ed6-117d-4c9f-8db0-3ca11eec8282 /boot ext4 defaults 0 2\n")
        self.crypttab = self.folder / "etc/crypttab"
        self.crypttab.write_text("untouched\n")

    def test_arch_kpmcore_single_root_row_and_full_layout_are_idempotent(self):
        encrypted = dict(luksUuid="f35384da-7d32-456b-b0d5-f7360ebdff4d", luksMapperName="vault")
        for source, part in (("UUID=" + self.uuid, dict(uuid=self.uuid)), ("/dev/mapper/vault", encrypted)):
            flags = "defaults,noatime,compress=zstd:1"
            self.fstab.write_text(self.boot + f"{source} / btrfs {flags} 0 0\n")
            target.write_subvolumes(self.folder, part)
            expected = self.boot + "".join(f"{source} {p} btrfs subvol={s},{flags} 0 0\n"
                                           for p, s in target.SUBVOLUMES.items())
            self.assertEqual(self.fstab.read_text(), expected)
            target.write_subvolumes(self.folder, part)
            self.assertEqual(self.fstab.read_text(), expected)
            self.assertEqual(self.crypttab.read_text(), "untouched\n")

    def test_refuse_wrong_root_conflicts_and_incomplete_layout(self):
        root = f"UUID={self.uuid} / btrfs defaults,noatime,compress=zstd:1 0 0\n"
        for bad in (root.replace(self.uuid, "another"), root + root, "", root.replace("btrfs", "ext4"),
                    root.replace("defaults", "subvol=/@wrong"), root + root.replace(" / ", " /home ")):
            self.fstab.write_text(self.boot + bad)
            with self.subTest(bad=bad), self.assertRaises(InstallError):
                target.write_subvolumes(self.folder, dict(uuid=self.uuid))
            self.assertEqual(self.fstab.read_text(), self.boot + bad)

    @unittest.skipUnless(os.environ.get("CALAMARES_SOURCE"), "Set CALAMARES_SOURCE to test its fstab generator")
    def test_kpmcore_case_variants_through_real_calamares_generator(self):
        script = Path(os.environ["CALAMARES_SOURCE"]) / "src/modules/fstab/main.py"
        config = load(CONFIG / "modules/mount.conf")
        utils = SimpleNamespace(gettext_path=lambda: str(self.folder), gettext_languages=lambda: ["en"])
        globals_ = SimpleNamespace(value=lambda key: config[key])
        calamares = SimpleNamespace(utils=utils, globalstorage=globals_)
        with patch.dict(sys.modules, libcalamares=calamares):
            generator = runpy.run_path(str(script))["FstabGenerator"]
        options = [{"mountpoint": name, "option_string": "defaults,noatime,compress=zstd:1"}
                   for name in target.SUBVOLUMES]
        results = []
        for spelling in ("Btrfs", "btrfs"):
            partition = dict(fs=spelling, device="/dev/vda3", mountPoint="/", uuid=self.uuid)
            case = generator([partition], str(self.folder), options, "luks", {})
            case.generate_fstab()
            target.write_subvolumes(self.folder, partition)
            text = self.fstab.read_text()
            self.assertEqual(text.count("subvol="), len(target.SUBVOLUMES))
            results.append(text)
        self.assertEqual(*results)


class MediaTests(TempCase):
    def setUp(self):
        super().setUp()
        # test_media exercises the same installer path with real disposable signatures.
        self.authenticate = self.enterContext(patch.object(media, "authenticate"))
        self.media = self.folder / "nautical"
        self.root = self.folder / "calamares-root-fixture"
        self.root.mkdir()
        for name in (media.SYSTEM, media.RUNTIME):
            image = self.media / name
            image.parent.mkdir(parents=True)
            image.write_bytes(b"fixture")
            image.with_suffix(".sfs.sha256").write_text(sha(image) + "  " + image.name + "\n")
        for profile in ("light", "full"):
            folder = self.media / "models"
            weights = folder / profile / "model.safetensors"
            weights.parent.mkdir(parents=True)
            weights.write_bytes(profile.encode())
            sibling = folder / (profile + ".gguf")
            sibling.write_bytes(b"gguf")
            (folder / (profile + ".sha256")).write_text("".join(
                f"{sha(p)}  ./{p.relative_to(folder).as_posix()}\n" for p in (weights, sibling)))

    def test_no_model_needs_only_target(self):
        (self.media / media.RUNTIME).unlink()
        (self.media / "models/light.gguf").unlink()
        plan = media.describe(self.media, "none")
        self.assertEqual(list(plan["files"]), [media.SYSTEM])
        with patch.object(media, "extract") as extract:
            media.install(self.media, self.root, plan, lambda _: None)
            self.assertEqual(extract.call_count, 1)
        self.assertEqual((self.root / "etc/nautical/model-profile").read_text(), "none\n")
        self.assertFalse((self.root / "opt/nautical/runtime").exists())

    def test_download_choices_only_mark_a_preference(self):
        release = self.media / "release.json"
        for choice, expected in (("download-light", "nautical-light-3b"),
                                 ("download-full", "nautical-full-7b")):
            release.write_text('{"edition":"desktop","profile":"standard"}')
            plan = media.describe(self.media, choice)
            self.assertEqual(plan["profile"], "none")
            self.assertEqual(list(plan["files"]), [media.SYSTEM])
            target = self.root / choice
            target.mkdir(parents=True)
            with patch.object(media, "extract") as extract:
                media.install(self.media, target, plan, lambda _: None)
                self.assertEqual(extract.call_count, 1)
            cfg = target / "etc/nautical"
            self.assertEqual((cfg / "model-profile").read_text().strip(), "none")
            self.assertEqual((cfg / "model-suggestion").read_text().strip(), expected)
            release.write_text('{"edition":"desktop","profile":"no-assistant"}')
            with self.assertRaises(media.InstallError):
                media.describe(self.media, choice)

    def test_fallback_full_disclosure_uses_literal_boolean(self):
        metadata = self.media / "models/full/nautical-model.json"
        item = dict(id="full", name="Full", description="Install offline.")
        for flag in (True, "false", 0, None):
            metadata.write_text(json.dumps({"fine_tuned": flag}))
            self.assertEqual(media.profile_item(self.media, item), item)
        metadata.write_text('{"fine_tuned":false}')
        fallback = media.profile_item(self.media, item)
        self.assertIn("upstream Qwen 7B Instruct", fallback["description"])
        self.assertIn("not fine-tuned", fallback["description"])
        self.assertEqual(item["name"], "Full")

    def test_tampered_and_unlisted_files_rejected(self):
        item = self.media / "models/light.gguf"
        item.write_bytes(b"changed")
        with patch.object(subprocess, "run"), self.assertRaisesRegex(InstallError, "Integrity check failed"):
            media.verify(self.media, "light", lambda _: None)
        (self.media / "models/full/unlisted").touch()
        with self.assertRaises(InstallError):
            media.describe(self.media, "full")

    def test_manifest_path_and_profile_rejection(self):
        manifest = self.media / "models/light.sha256"
        for name in ("../evil", "/etc/root", "full/model.bin", "light/../full", r"light\hidden"):
            manifest.write_text("a" * 64 + "  " + name + "\n")
            with self.subTest(path=name), self.assertRaises(InstallError):
                media.describe(self.media, "light")
        with self.assertRaises(InstallError):
            media.describe(self.media, "../system")

    @unittest.skipUnless(os.name == "posix" and shutil.which("mksquashfs") and shutil.which("unsquashfs"),
                         "Requires Linux squashfs-tools")
    def test_real_squashfs_selected_model_and_no_virtual_tree_overwrite(self):
        for name in (media.SYSTEM, media.RUNTIME):
            source = self.folder / name.split("/")[0]
            source.mkdir()
            if name == media.SYSTEM:
                for path in ("dev/private", "proc/private", "sys/private", "run/private",
                             "boot/efi/private", "boot/vmlinuz-linux", "etc/os-release"):
                    file = source / path
                    file.parent.mkdir(exist_ok=True, parents=True)
                    file.write_bytes(b"fixture")
            else:
                (source / "python").write_bytes(b"exe")
                (source / "python3").symlink_to("python")
            image = self.media / name
            subprocess.run(["mksquashfs", source, image, "-noappend", "-processors", "1",
                            "-quiet", "-no-progress"], check=True)
            image.with_suffix(".sfs.sha256").write_text(sha(image) + "  " + image.name + "\n")
        plan = media.verify(self.media, "light", lambda _: None)
        self.assertEqual([args.args[0].name for args in self.authenticate.call_args_list],
                         ["target.sfs.sha256", "runtime.sfs.sha256", "light.sha256"] * 2)
        (self.root / "boot/efi").mkdir(parents=True)
        progress = []
        media.install(self.media, self.root, plan, progress.append)
        self.assertEqual(progress[-1], 1.0)
        self.assertFalse(list(self.root.rglob("private")))
        self.assertTrue((self.root / "boot/vmlinuz-linux").is_file())
        self.assertTrue((self.root / "opt/nautical/runtime/python3").is_symlink())
        models = self.root / "var/lib/nautical/models"
        self.assertEqual((models / "light/model.safetensors").read_bytes(), b"light")
        self.assertTrue((models / "light.gguf").is_file())
        self.assertFalse((models / "full").exists())
        self.assertFalse((models / "full.gguf").exists())
        self.assertEqual((self.root / "etc/nautical/model-profile").read_text(), "light\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
