"""Local Windows/cross-platform unit tests for Nautical Live Welcome.

Runs using only the Python standard library (no GTK, WSL, network, or host changes).
"""

from __future__ import annotations

import json
from pathlib import Path
import py_compile
import re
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


class LauncherAndSafeguardTests(unittest.TestCase):
    def test_installer_exit_formatting(self) -> None:
        ok = launcher.format_installer_exit(0, "", "")
        self.assertTrue(ok.ok)

        err = launcher.format_installer_exit(
            1,
            "",
            "Could not launch Nautical: No suitable empty disk was found. No disk was changed.",
        )
        self.assertFalse(err.ok)
        self.assertIn("No suitable empty disk", err.message)

        sudo_err = launcher.format_installer_exit(1, "", "sudo: a password is required")
        self.assertFalse(sudo_err.ok)
        self.assertIn("No disks were changed", sudo_err.message)

    def test_launch_installer_zero_args_and_error_callback(self) -> None:
        done = threading.Event()
        captured: list[launcher.LaunchResult] = []

        class _FakeProc:
            returncode = 1

            def communicate(self) -> tuple[str, str]:
                return ("", "Could not launch Nautical: Nautical needs 64-bit UEFI.")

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

        self.assertTrue(done.wait(timeout=3.0))
        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0].ok)
        self.assertIn("64-bit UEFI", captured[0].message)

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
            py_compile.compile(str(f), doraise=True)
            self.assertNotIn(b"\r\n", f.read_bytes(), f"CRLF line ending found in {f}")

        for svg in (LIVE_ROOT / "overlay").rglob("*.svg"):
            ET.parse(svg)
            self.assertNotIn(b"\r\n", svg.read_bytes(), f"CRLF line ending found in {svg}")


if __name__ == "__main__":
    unittest.main()
