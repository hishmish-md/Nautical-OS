"""Local Windows/cross-platform unit tests for Nautical Live Welcome.

Runs using only the Python standard library (no GTK, WSL, network, or host changes).
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

LIVE_ROOT = Path(__file__).resolve().parent.parent
SHARE_NAUTICAL = LIVE_ROOT / "overlay" / "usr" / "share" / "nautical"
if str(SHARE_NAUTICAL) not in sys.path:
    sys.path.insert(0, str(SHARE_NAUTICAL))

from live import handbook_data, launcher, preflight

DUMMY_HASH = "a" * 64


def _write_sha256(path: Path, entries: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{digest}  {name}" for digest, name in entries]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _build_synthetic_media(
    root: Path,
    *,
    include_target: bool = True,
    include_runtime: bool = False,
    include_light: bool = False,
    include_full: bool = False,
    full_metadata: object = None,
    include_full_metadata: bool = False,
) -> Path:
    if include_target:
        target = root / "x86_64" / "target.sfs"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"squashfs-system-payload")
        _write_sha256(root / "x86_64" / "target.sfs.sha256", [(DUMMY_HASH, "target.sfs")])

    if include_runtime:
        runtime = root / "runtime" / "runtime.sfs"
        runtime.parent.mkdir(parents=True, exist_ok=True)
        runtime.write_bytes(b"squashfs-runtime-payload")
        _write_sha256(root / "runtime" / "runtime.sfs.sha256", [(DUMMY_HASH, "runtime.sfs")])

    if include_light:
        light_file = root / "models" / "light" / "model-light.gguf"
        light_file.parent.mkdir(parents=True, exist_ok=True)
        light_file.write_bytes(b"light-weights")
        _write_sha256(
            root / "models" / "light.sha256",
            [(DUMMY_HASH, "light/model-light.gguf")],
        )

    if include_full:
        full_file = root / "models" / "full" / "qwen-7b.gguf"
        full_file.parent.mkdir(parents=True, exist_ok=True)
        full_file.write_bytes(b"full-weights")
        entries = [(DUMMY_HASH, "full/qwen-7b.gguf")]
        if include_full_metadata:
            meta = root / "models" / "full" / "nautical-model.json"
            if isinstance(full_metadata, str):
                meta.write_text(full_metadata, encoding="utf-8", newline="\n")
            else:
                meta.write_text(json.dumps(full_metadata), encoding="utf-8", newline="\n")
            entries.append((DUMMY_HASH, "full/nautical-model.json"))
        _write_sha256(root / "models" / "full.sha256", entries)

    return root


class MediaPayloadPreflightTests(unittest.TestCase):
    def test_complete_iso_with_unfinetuned_qwen_disclosure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(
                Path(td),
                include_target=True,
                include_runtime=True,
                include_light=True,
                include_full=True,
                include_full_metadata=True,
                full_metadata={"model": "Qwen2.5-7B-Instruct", "fine_tuned": False},
            )
            payload, profiles = preflight.probe_media_payload(media)

            self.assertTrue(payload.system_ready)
            self.assertTrue(payload.runtime_ready)
            self.assertEqual(payload.mode, "complete")

            light, full = profiles
            self.assertTrue(light.available)
            self.assertEqual(light.title, "Light")
            self.assertIsNone(light.disclosure)

            self.assertTrue(full.available)
            self.assertEqual(full.title, "Full · Qwen 7B")
            self.assertIsNotNone(full.disclosure)
            self.assertIn("upstream qwen 7b instruct", (full.disclosure or "").lower())
            self.assertIn("not fine-tuned", (full.disclosure or "").lower())

    def test_full_model_disclosure_requires_literal_false(self) -> None:
        for non_false_value in (True, 0, "", None, "false"):
            with self.subTest(value=non_false_value), tempfile.TemporaryDirectory() as td:
                media = _build_synthetic_media(
                    Path(td),
                    include_target=True,
                    include_runtime=True,
                    include_full=True,
                    include_full_metadata=True,
                    full_metadata={"fine_tuned": non_false_value},
                )
                _, profiles = preflight.probe_media_payload(media)
                full = profiles[1]
                self.assertTrue(full.available)
                self.assertEqual(full.title, "Full")
                self.assertIsNone(full.disclosure)

    def test_invalid_full_metadata_rejects_full_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(
                Path(td),
                include_target=True,
                include_runtime=True,
                include_full=True,
                include_full_metadata=True,
                full_metadata="{not valid json",
            )
            _, profiles = preflight.probe_media_payload(media)
            self.assertFalse(profiles[1].available)
            self.assertEqual(profiles[1].status, "warn")

    def test_desktop_only_iso_with_only_target_sfs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(Path(td), include_target=True)
            payload, profiles = preflight.probe_media_payload(media)
            self.assertTrue(payload.system_ready)
            self.assertFalse(payload.runtime_ready)
            self.assertEqual(payload.mode, "desktop")
            self.assertTrue(all(not p.available for p in profiles))

    def test_only_standard_desktop_offers_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(Path(td), include_target=True)
            release = media / "release.json"
            release.write_text('{"edition":"desktop","profile":"standard"}')
            payload, profiles = preflight.probe_media_payload(media)
            self.assertTrue(payload.downloads)
            self.assertIn("optional downloads", payload.runtime_detail)
            self.assertFalse(any(p.available for p in profiles))
            for value in ('{"edition":"complete","profile":"standard"}',
                          '{"edition":"desktop","profile":"minimal"}', 'bad json', '[]'):
                release.write_text(value)
                self.assertFalse(preflight.probe_media_payload(media)[0].downloads)

    def test_live_only_iso_without_target_sfs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(Path(td), include_target=False)
            payload, profiles = preflight.probe_media_payload(media)
            self.assertFalse(payload.system_ready)
            self.assertEqual(payload.mode, "live-only")
            self.assertTrue(all(not p.available for p in profiles))

    def test_directory_presence_without_sha256_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(Path(td), include_target=True, include_runtime=True)
            orphan = media / "models" / "light" / "orphan.gguf"
            orphan.parent.mkdir(parents=True, exist_ok=True)
            orphan.write_bytes(b"weights-without-manifest")

            payload, profiles = preflight.probe_media_payload(media)
            self.assertEqual(payload.mode, "desktop")
            self.assertFalse(profiles[0].available)
            self.assertEqual(profiles[0].status, "warn")

    def test_unlisted_file_and_missing_weights_and_traversal_rejected(self) -> None:
        # Unlisted file in models/light
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(
                Path(td), include_target=True, include_runtime=True, include_light=True
            )
            (media / "models" / "light" / "extra.bin").write_bytes(b"unlisted")
            _, profiles = preflight.probe_media_payload(media)
            self.assertFalse(profiles[0].available)
            self.assertIn("incomplete or has unlisted", profiles[0].reason or "")

        # No weight extension
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(Path(td), include_target=True, include_runtime=True)
            readme = media / "models" / "light" / "README.txt"
            readme.parent.mkdir(parents=True, exist_ok=True)
            readme.write_text("docs only", encoding="utf-8")
            _write_sha256(media / "models" / "light.sha256", [(DUMMY_HASH, "light/README.txt")])
            _, profiles = preflight.probe_media_payload(media)
            self.assertFalse(profiles[0].available)
            self.assertIn("no weights", profiles[0].reason or "")

        # Path traversal in manifest
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(Path(td), include_target=True, include_runtime=True)
            _write_sha256(media / "models" / "light.sha256", [(DUMMY_HASH, "../escape.gguf")])
            _, profiles = preflight.probe_media_payload(media)
            self.assertFalse(profiles[0].available)
            self.assertIn("Unsafe path", profiles[0].reason or "")

    def test_missing_runtime_blocks_models_even_when_model_manifest_valid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            media = _build_synthetic_media(
                Path(td), include_target=True, include_runtime=False, include_light=True
            )
            payload, profiles = preflight.probe_media_payload(media)
            self.assertTrue(payload.system_ready)
            self.assertFalse(payload.runtime_ready)
            self.assertEqual(payload.mode, "desktop")
            self.assertFalse(profiles[0].available)


class FirmwareMemoryDiskTests(unittest.TestCase):
    def test_firmware_64bit_uefi_and_secure_boot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            efi = Path(td) / "efi"
            (efi / "efivars").mkdir(parents=True)
            (efi / "fw_platform_size").write_text("64\n", encoding="utf-8")
            sb = efi / "efivars" / preflight.SECURE_BOOT_VAR

            for data in (None, b"\x01", b"\x06\x00\x00\x00\x03"):
                with self.subTest(unknown_flag=data):
                    if data is not None:
                        sb.write_bytes(data)
                    unknown = preflight.probe_firmware(efi)
                    self.assertEqual(unknown.status, "warn")
                    self.assertIsNone(unknown.secure_boot_enabled)
                    self.assertIn("unknown", unknown.label)

            # Secure Boot off
            sb.write_bytes(b"\x06\x00\x00\x00\x00")
            fw = preflight.probe_firmware(efi)
            self.assertTrue(fw.is_uefi)
            self.assertEqual(fw.status, "ok")
            self.assertFalse(fw.secure_boot_enabled)

            # Secure Boot on -> rejected
            sb.write_bytes(b"\x06\x00\x00\x00\x01")
            fw_sb = preflight.probe_firmware(efi)
            self.assertEqual(fw_sb.status, "error")
            self.assertTrue(fw_sb.secure_boot_enabled)

            # 32-bit UEFI -> rejected
            (efi / "fw_platform_size").write_text("32\n", encoding="utf-8")
            fw32 = preflight.probe_firmware(efi)
            self.assertEqual(fw32.status, "error")

            # Legacy BIOS -> rejected
            fw_bios = preflight.probe_firmware(Path(td) / "missing")
            self.assertFalse(fw_bios.is_uefi)
            self.assertEqual(fw_bios.status, "error")

    def test_memory_and_disks_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mem = base / "meminfo"
            mem.write_text(
                "MemTotal:       16777216 kB\nMemAvailable:   12582912 kB\n",
                encoding="utf-8",
            )
            mi = preflight.probe_memory(mem)
            self.assertEqual(mi.status, "ok")
            self.assertIn("16.0 GiB", mi.label)

            sb = base / "sys_block"
            nvme = sb / "nvme0n1"
            (nvme / "device").mkdir(parents=True)
            (nvme / "size").write_text("209715200\n", encoding="utf-8")
            (nvme / "removable").write_text("0\n", encoding="utf-8")
            (nvme / "device" / "model").write_text("NVMe Test SSD\n", encoding="utf-8")
            disks = preflight.probe_disks(sb)
            self.assertEqual(len(disks), 1)
            self.assertEqual(disks[0].name, "nvme0n1")
            self.assertEqual(disks[0].partition_count, 0)
            self.assertIn("no partitions detected", disks[0].summary())
            self.assertNotIn("Internal", disks[0].summary())
            self.assertNotIn("empty", disks[0].summary())

            partition = nvme / "nvme0n1p1"
            partition.mkdir()
            (partition / "partition").write_text("1\n", encoding="utf-8")
            (nvme / "device" / "model").write_text("Unsafe\u202emodel", encoding="utf-8")
            (nvme / "removable").write_text("1\n", encoding="utf-8")
            summary = preflight.probe_disks(sb)[0].summary()
            self.assertIn("removable", summary)
            self.assertIn("1 partition", summary)
            self.assertNotIn("preserved", summary)
            self.assertNotIn("Unsafe", summary)

    def test_identical_dual_nvme_disambiguation_cross_platform(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sb = base / "sys_block"

            # Two identical 233 GiB NVMe SSDs differing only in serial, PCI path, and partitions.
            nvme0 = sb / "nvme0n1"
            (nvme0 / "device").mkdir(parents=True)
            (nvme0 / "size").write_text("488397168\n", encoding="utf-8")
            (nvme0 / "removable").write_text("0\n", encoding="utf-8")
            (nvme0 / "device" / "model").write_text(
                "Seagate FireCuda 510 SSD ZP250GM30001   \n", encoding="utf-8"
            )
            (nvme0 / "device" / "serial").write_text("1234_5678_9ABC_0001.\n", encoding="utf-8")
            (nvme0 / "device" / "address").write_text("0000:0a:00.0\n", encoding="utf-8")
            for idx in (1, 2):
                p = nvme0 / f"nvme0n1p{idx}"
                p.mkdir()
                (p / "partition").write_text(f"{idx}\n", encoding="utf-8")

            nvme1 = sb / "nvme1n1"
            (nvme1 / "device").mkdir(parents=True)
            (nvme1 / "size").write_text("488397168\n", encoding="utf-8")
            (nvme1 / "removable").write_text("0\n", encoding="utf-8")
            (nvme1 / "device" / "model").write_text(
                "Seagate FireCuda 510 SSD ZP250GM30001   \n", encoding="utf-8"
            )
            (nvme1 / "device" / "serial").write_text("1234_5678_9ABC_0002.\n", encoding="utf-8")
            (nvme1 / "device" / "address").write_text("0000:04:00.0\n", encoding="utf-8")

            fake_by_id = {
                "nvme0n1": sorted(
                    [
                        "wwn-0x5000c50000000001",
                        "nvme-eui.123456789abc0001",
                        "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0001._1",
                        "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0001.",
                    ],
                    key=preflight._disk_id_rank,
                ),
                "nvme1n1": sorted(
                    [
                        "nvme-eui.123456789abc0002",
                        "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0002._1",
                    ],
                    key=preflight._disk_id_rank,
                ),
            }

            with mock.patch.object(preflight, "_index_disk_by_id", return_value=fake_by_id):
                disks = preflight.probe_disks(sb, disk_by_id=base / "by-id")

            self.assertEqual(len(disks), 2)
            d0, d1 = disks
            self.assertEqual(d0.model, d1.model)
            self.assertEqual(d0.size_human, "233 GiB")
            self.assertEqual(d1.size_human, "233 GiB")

            self.assertEqual(d0.serial, "1234_5678_9ABC_0001.")
            self.assertEqual(d0.pci_address, "0000:0a:00.0")
            self.assertEqual(
                d0.disk_id,
                "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0001.",
            )
            self.assertEqual(d0.partition_count, 2)

            self.assertEqual(d1.serial, "1234_5678_9ABC_0002.")
            self.assertEqual(d1.pci_address, "0000:04:00.0")
            self.assertEqual(
                d1.disk_id,
                "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0002._1",
            )
            self.assertEqual(d1.partition_count, 0)

            s0, s1 = d0.summary(), d1.summary()
            self.assertIn("Serial: 1234_5678_9ABC_0001.", s0)
            self.assertIn("PCI: 0000:0a:00.0", s0)
            self.assertIn(
                "/dev/disk/by-id/nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0001.",
                s0,
            )
            self.assertIn("2 partitions", s0)

            self.assertIn("Serial: 1234_5678_9ABC_0002.", s1)
            self.assertIn("PCI: 0000:04:00.0", s1)
            self.assertIn(
                "/dev/disk/by-id/nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0002._1",
                s1,
            )
            self.assertIn("no partitions detected", s1)
            self.assertNotEqual(d0.compact_summary(), d1.compact_summary())

            report = preflight.PreflightReport(
                firmware=preflight.probe_firmware(base / "no-efi"),
                memory=preflight.probe_memory(base / "no-mem"),
                media=preflight.probe_media_payload(base / "no-media")[0],
                model_profiles=(),
                disks=disks,
                system=preflight.probe_system(base / "no-installer"),
                collected_at="12:00:00",
            )
            preview = report.disks_preview(max_items=2)
            self.assertIn("SN 1234_5678_9ABC_0001.", preview)
            self.assertIn("0000:0a:00.0", preview)
            self.assertIn("SN 1234_5678_9ABC_0002.", preview)
            self.assertIn("0000:04:00.0", preview)
            self.assertIn("+ 1 more", report.disks_preview(max_items=1))

    def test_disk_id_ranking_serial_fallbacks_and_pci_extraction(self) -> None:
        # Ranking preference: nvme- > ata- > scsi- > virtio- > usb- > nvme-eui. > wwn-/eui.
        ranked = sorted(
            [
                "wwn-0x5000c50000000001",
                "eui.0025385a00000001",
                "nvme-eui.123456789abc0001",
                "usb-Vendor_Model_USB123-0:0",
                "virtio-VMSERIAL01",
                "scsi-0QEMU_QEMU_HARDDISK_drive-scsi0",
                "ata-Samsung_SSD_870_EVO_500GB_S621NX0R999",
                "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_SER01_1",
                "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_SER01",
            ],
            key=preflight._disk_id_rank,
        )
        self.assertEqual(ranked[0], "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_SER01")
        self.assertEqual(ranked[1], "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_SER01_1")
        self.assertEqual(ranked[2], "ata-Samsung_SSD_870_EVO_500GB_S621NX0R999")
        self.assertEqual(ranked[3], "scsi-0QEMU_QEMU_HARDDISK_drive-scsi0")
        self.assertEqual(ranked[4], "virtio-VMSERIAL01")
        self.assertEqual(ranked[5], "usb-Vendor_Model_USB123-0:0")
        self.assertEqual(ranked[6], "nvme-eui.123456789abc0001")
        self.assertEqual(ranked[-2:], ["eui.0025385a00000001", "wwn-0x5000c50000000001"])

        # Fallback serial extraction from /dev/disk/by-id names
        self.assertEqual(
            preflight._serial_from_disk_id(
                "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_1234_5678_9ABC_0002._1",
                name="nvme1n1",
                model="Seagate FireCuda 510 SSD ZP250GM30001",
            ),
            "1234_5678_9ABC_0002.",
        )
        self.assertEqual(
            preflight._serial_from_disk_id(
                "ata-Samsung_SSD_870_EVO_500GB_S621NX0R999",
                name="sda",
                model="Samsung SSD 870 EVO 500GB",
            ),
            "S621NX0R999",
        )
        # 16-char SCSI INQUIRY truncation must not leak tail of model into serial
        self.assertEqual(
            preflight._serial_from_disk_id(
                "ata-Samsung_SSD_870_EVO_500GB_S621NX0R999",
                name="sda",
                model="Samsung SSD 870",
            ),
            "S621NX0R999",
        )
        self.assertEqual(
            preflight._serial_from_disk_id(
                "scsi-0QEMU_QEMU_HARDDISK_drive-scsi0",
                name="sda",
                model="QEMU HARDDISK",
            ),
            "drive-scsi0",
        )
        self.assertEqual(
            preflight._serial_from_disk_id("virtio-TESTMBR01", name="vda", model="Storage device"),
            "TESTMBR01",
        )
        self.assertIsNone(
            preflight._serial_from_disk_id("wwn-0x5000c50000000001", name="sda", model="Storage device")
        )
        self.assertIsNone(
            preflight._serial_from_disk_id("nvme-eui.123456789abc0001", name="nvme0n1", model="Storage device")
        )

        # PCI endpoint (last BDF) extraction & validation
        self.assertEqual(
            preflight._extract_pci_address(
                "/sys/devices/pci0000:00/0000:00:01.2/0000:02:00.0/0000:03:01.0/0000:0C:00.0/nvme/nvme0"
            ),
            "0000:0c:00.0",
        )
        self.assertIsNone(preflight._extract_pci_address("0000:0c:00.8"))
        self.assertIsNone(preflight._extract_pci_address("10000:0c:00.0"))

        # VirtIO direct serial, SCSI VPD page 0x80, NVMe multipath controller address, unsafe serial rejection
        with tempfile.TemporaryDirectory() as td:
            sb = Path(td) / "sys_block"

            vda = sb / "vda"
            (vda / "device").mkdir(parents=True)
            (vda / "size").write_text("104857600\n", encoding="utf-8")
            (vda / "removable").write_text("0\n", encoding="utf-8")
            (vda / "serial").write_text("VIRTIO_TEST_01\n", encoding="utf-8")

            sda = sb / "sda"
            (sda / "device").mkdir(parents=True)
            (sda / "size").write_text("209715200\n", encoding="utf-8")
            (sda / "removable").write_text("0\n", encoding="utf-8")
            (sda / "device" / "model").write_text("Test SATA Drive\n", encoding="utf-8")
            vpd_payload = b"SATA_VPD_98765  "
            (sda / "device" / "vpd_pg80").write_bytes(
                bytes([0x00, 0x80, 0x00, len(vpd_payload)]) + vpd_payload
            )

            nvme2 = sb / "nvme2n1"
            (nvme2 / "device" / "nvme2").mkdir(parents=True)
            (nvme2 / "size").write_text("209715200\n", encoding="utf-8")
            (nvme2 / "removable").write_text("0\n", encoding="utf-8")
            (nvme2 / "device" / "serial").write_text("Unsafe\u202eserial\n", encoding="utf-8")
            (nvme2 / "device" / "nvme2" / "address").write_text("0000:08:00.0\n", encoding="utf-8")

            by_name = {d.name: d for d in preflight.probe_disks(sb)}
            self.assertEqual(by_name["vda"].serial, "VIRTIO_TEST_01")
            self.assertEqual(by_name["sda"].serial, "SATA_VPD_98765")
            self.assertIsNone(by_name["nvme2n1"].serial)
            self.assertEqual(by_name["nvme2n1"].pci_address, "0000:08:00.0")

    def test_real_symlinks_dual_nvme_and_by_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            probe_link = base / "symlink_check"
            try:
                os.symlink("target", probe_link)
            except (OSError, NotImplementedError):
                self.skipTest("OS symlink creation requires elevated/developer privilege on this host")

            # Build realistic /sys/devices, /sys/block, and /dev/disk/by-id trees
            sys_root = base / "sys"
            sb = sys_root / "block"
            sb.mkdir(parents=True)

            # NVMe 0 behind PCI 0000:0a:00.0 (2 partitions, serial from sysfs)
            ctrl0 = sys_root / "devices" / "pci0000:00" / "0000:00:01.2" / "0000:0a:00.0" / "nvme" / "nvme0"
            ns0 = ctrl0 / "nvme0n1"
            ns0.mkdir(parents=True)
            (ctrl0 / "model").write_text("Seagate FireCuda 510 SSD ZP250GM30001\n", encoding="utf-8")
            (ctrl0 / "serial").write_text("FC510TEST0001A\n", encoding="utf-8")
            (ns0 / "size").write_text("488397168\n", encoding="utf-8")
            (ns0 / "removable").write_text("0\n", encoding="utf-8")
            os.symlink(ctrl0, ns0 / "device")
            (ns0 / "nvme0n1p1").mkdir()
            (ns0 / "nvme0n1p1" / "partition").write_text("1\n", encoding="utf-8")
            os.symlink(ns0, sb / "nvme0n1")

            # NVMe 1 behind PCI 0000:04:00.0 (no sysfs serial -> fallback from /dev/disk/by-id)
            ctrl1 = sys_root / "devices" / "pci0000:00" / "0000:00:01.1" / "0000:04:00.0" / "nvme" / "nvme1"
            ns1 = ctrl1 / "nvme1n1"
            ns1.mkdir(parents=True)
            (ctrl1 / "model").write_text("Seagate FireCuda 510 SSD ZP250GM30001\n", encoding="utf-8")
            (ns1 / "size").write_text("488397168\n", encoding="utf-8")
            (ns1 / "removable").write_text("0\n", encoding="utf-8")
            os.symlink(ctrl1, ns1 / "device")
            os.symlink(ns1, sb / "nvme1n1")

            # /dev/disk/by-id symlinks (relative ../../<dev>, including partitions & lower-priority WWN/EUI)
            by_id = base / "dev" / "disk" / "by-id"
            by_id.mkdir(parents=True)
            os.symlink("../../nvme0n1", by_id / "wwn-0x5000c50000000001")
            os.symlink("../../nvme0n1", by_id / "nvme-eui.0000000000000001")
            os.symlink(
                "../../nvme0n1",
                by_id / "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_FC510TEST0001A",
            )
            os.symlink(
                "../../nvme0n1",
                by_id / "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_FC510TEST0001A_1",
            )
            os.symlink(
                "../../nvme0n1p1",
                by_id / "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_FC510TEST0001A-part1",
            )

            os.symlink("../../nvme1n1", by_id / "nvme-eui.0000000000000002")
            os.symlink(
                "../../nvme1n1",
                by_id / "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_FC510TEST0002B_1",
            )

            disks = preflight.probe_disks(sb, disk_by_id=by_id)
            self.assertEqual(len(disks), 2)
            d0, d1 = disks

            self.assertEqual(d0.name, "nvme0n1")
            self.assertEqual(d0.serial, "FC510TEST0001A")
            self.assertEqual(d0.pci_address, "0000:0a:00.0")
            self.assertEqual(
                d0.disk_id,
                "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_FC510TEST0001A",
            )
            self.assertEqual(d0.partition_count, 1)

            self.assertEqual(d1.name, "nvme1n1")
            self.assertEqual(d1.serial, "FC510TEST0002B")
            self.assertEqual(d1.pci_address, "0000:04:00.0")
            self.assertEqual(
                d1.disk_id,
                "nvme-Seagate_FireCuda_510_SSD_ZP250GM30001_FC510TEST0002B_1",
            )
            self.assertEqual(d1.partition_count, 0)

            # Ensure synthetic sys_block without disk_by_id never reads host /dev/disk/by-id
            disks_no_by_id = preflight.probe_disks(sb)
            self.assertIsNone(disks_no_by_id[0].disk_id)
            self.assertIsNone(disks_no_by_id[1].disk_id)


class LauncherAndSafeguardTests(unittest.TestCase):
    def test_installer_exit_formatting(self) -> None:
        ok = launcher.format_installer_exit(0, "", "")
        self.assertTrue(ok.ok)

        err = launcher.format_installer_exit(
            1,
            "",
            "Could not launch Nautical: No eligible internal disk was found.\n\nPrivate details.",
        )
        self.assertFalse(err.ok)
        self.assertIn("No eligible internal disk", err.message)
        self.assertNotIn("Private details", err.message)

        sudo_err = launcher.format_installer_exit(1, "", "sudo: a password is required")
        self.assertFalse(sudo_err.ok)
        self.assertIn("permission", sudo_err.message)
        self.assertNotIn("password", sudo_err.message)

    def test_unexpected_exit_always_warns_without_relaying_logs(self) -> None:
        for code, out, err in (
            (1, "", ""),
            (1, "private-user", "sudo: a password is required"),
            (1, "", "private-user\nsudo: a password is required"),
            (1, "", "Could not launch Nautical: private-user\nNo disks were changed."),
            (2, "private-user", "<b>private-token</b>\n" * 1000),
            (-9, "", "sudo: a password is required"),
        ):
            with self.subTest(code=code):
                result = launcher.format_installer_exit(code, out, err)
                self.assertFalse(result.ok)
                self.assertIn("partially written", result.message)
                self.assertNotIn("private", result.message)
                self.assertNotIn("No disks were changed", result.message)

    def test_launcher_and_power_errors_are_private(self) -> None:
        with mock.patch.object(launcher, "_resolve_executable", return_value="/mock"):
            with mock.patch.object(subprocess, "Popen", side_effect=OSError("private-token")):
                result, process = launcher.launch_installer()
                self.assertIsNone(process)
                self.assertFalse(result.ok)
                self.assertNotIn("private-token", result.message)
            failure = subprocess.CompletedProcess(["mock"], 1, "private-token", "private-token")
            with mock.patch.object(subprocess, "run", return_value=failure) as run:
                result = launcher.trigger_power_action("reboot")
                self.assertFalse(result.ok)
                self.assertNotIn("private-token", result.message)
                self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)

    def test_launch_installer_zero_args_and_error_callback(self) -> None:
        done = threading.Event()
        captured: list[launcher.LaunchResult] = []

        class _FakeProc:
            stderr = io.BytesIO(
                b"Could not launch Nautical: Nautical needs 64-bit UEFI. Boot the live image in UEFI mode.\n"
                + b"\xffprivate-token" * 10000
            )

            def wait(self) -> int:
                return 1

        with mock.patch.object(launcher, "_resolve_executable", return_value="/usr/bin/nautical-install"):
            with mock.patch("subprocess.Popen", return_value=_FakeProc()) as popen_mock:
                res, proc = launcher.launch_installer(
                    on_exit=lambda r: (captured.append(r), done.set()),
                )
                self.assertTrue(res.ok)
                self.assertIsNotNone(proc)
                # Ensure zero CLI arguments were passed to /usr/bin/nautical-install
                called_argv = popen_mock.call_args.args[0]
                self.assertEqual(called_argv, ["/usr/bin/nautical-install"])
                self.assertEqual(popen_mock.call_args.kwargs["stdout"], subprocess.DEVNULL)

        self.assertTrue(done.wait(timeout=3.0))
        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0].ok)
        self.assertIn("64-bit UEFI", captured[0].message)
        self.assertNotIn("private-token", captured[0].message)
        self.assertTrue(_FakeProc.stderr.closed)

    def test_no_privileged_or_destructive_commands_in_live_overlay(self) -> None:
        forbidden = (
            "pkexec",
            "doas",
            "wipefs",
            "mkfs",
            "parted",
            "fdisk",
            "cryptsetup",
            "xdg-open",
        )
        py_files = list((LIVE_ROOT / "overlay").rglob("*.py")) + [
            LIVE_ROOT / "overlay" / "usr" / "bin" / "nautical-welcome"
        ]
        for file_path in py_files:
            content = file_path.read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(
                    token,
                    content,
                    f"Disallowed command token '{token}' found in {file_path}",
                )
            # Ensure sudo is never executed as a subprocess command
            self.assertIsNone(
                re.search(r"""["']sudo["']""", content),
                f"Direct sudo invocation found in {file_path}",
            )


class CopyStyleAndAssetConstraintTests(unittest.TestCase):
    def test_accurate_encryption_and_openbox_copy(self) -> None:
        text_files = [
            LIVE_ROOT / "README.md",
            SHARE_NAUTICAL / "live" / "handbook_data.py",
            SHARE_NAUTICAL / "live" / "views" / "welcome_view.py",
            SHARE_NAUTICAL / "live" / "views" / "details_view.py",
        ]
        combined = "\n".join(p.read_text(encoding="utf-8") for p in text_files)
        self.assertNotIn("full-disk encryption", combined.lower())
        self.assertIn("LUKS2", combined)
        self.assertIn("/boot", combined)
        self.assertIn("64-bit UEFI", combined)
        self.assertIn("Windows", combined)
        self.assertIn("Super+Space", combined)
        self.assertIn("Super+Enter", combined)
        self.assertGreaterEqual(len(handbook_data.HANDBOOK_TOPICS), 5)
        self.assertIn("partially written", combined)
        self.assertIn("Disconnect", combined)
        self.assertIn("lower Change…", combined)
        self.assertIn("/dev/disk/by-id", combined)
        self.assertIn("serial", combined.lower())
        self.assertIn("pci", combined.lower())
        for claim in ("no disks are changed", "preserved and unmodified", "always supported",
                      "boot order is left untouched", "external backups read-only",
                      "dedicated empty", "data at either end", "detected signatures"):
            self.assertNotIn(claim, combined.lower())

    def test_gtk4_css_constraints(self) -> None:
        css = (SHARE_NAUTICAL / "live" / "style.css").read_text(encoding="utf-8")
        self.assertEqual(css.count("{"), css.count("}"))
        for unsupported in (
            "backdrop-filter",
            "display:",
            "gap:",
            "max-width:",
            "max-height:",
            "text-transform:",
            "cursor:",
            "var(",
            "calc(",
            "position:",
            "overflow:",
        ):
            self.assertNotIn(unsupported, css, f"Unsupported GTK4 CSS token: {unsupported}")

    def test_python_compile_lf_endings_and_svg_xml(self) -> None:
        py_files = list((LIVE_ROOT / "overlay").rglob("*.py")) + [
            LIVE_ROOT / "overlay" / "usr" / "bin" / "nautical-welcome"
        ]
        for f in py_files:
            compile(f.read_bytes(), str(f), "exec")
            self.assertNotIn(b"\r\n", f.read_bytes(), f"CRLF line ending found in {f}")

        for svg in (LIVE_ROOT / "overlay").rglob("*.svg"):
            ET.parse(svg)
            self.assertNotIn(b"\r\n", svg.read_bytes(), f"CRLF line ending found in {svg}")

        for extra in (SHARE_NAUTICAL / "live" / "style.css", LIVE_ROOT / "README.md"):
            self.assertNotIn(b"\r\n", extra.read_bytes(), f"CRLF line ending found in {extra}")


if __name__ == "__main__":
    unittest.main()
