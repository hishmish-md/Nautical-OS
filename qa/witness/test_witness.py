"""Exercise the standalone witness builder on disposable regular files only."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).with_name("witness.py")
MIB = 1024**2
SIZE = 96 * 1024**3


def cli(action, folder, *extra, ok=True):
    result = subprocess.run([sys.executable, "-ISB", SCRIPT, action, folder, *extra],
                            capture_output=True, text=True, timeout=180)
    if (result.returncode == 0) != ok:
        raise AssertionError(result.stderr or result.stdout)
    return json.loads(result.stdout if ok else result.stderr)


class WitnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() == 0:
            raise RuntimeError("Use an unprivileged Linux test account.")
        scratch = tempfile.TemporaryDirectory(prefix="nautical-witness-")
        cls.addClassCleanup(scratch.cleanup)
        cls.base = Path(scratch.name)
        cls.fixture = cls.base / "disk"
        cls.image = cls.fixture / "witness.img"
        cls.result = cli("build", cls.fixture)
        cls.expected = cls.result["fingerprint_sha256"]

    def verify(self):
        self.assertTrue(cli("verify", self.fixture, "--expect", self.expected)["ok"])

    def test_fingerprint_and_structure(self):
        self.verify()
        self.assertEqual(self.image.stat().st_size, SIZE)
        self.assertLess(self.result["allocated_bytes"], 512 * MIB)
        self.assertEqual(self.result["hashed_bytes"], 282 * MIB)
        report = json.loads((self.fixture / "fingerprint.json").read_text())
        self.assertEqual(len(report["partitions"]), 4)
        self.assertEqual(len(set(report["efi_sha256"].values())), 2)
        cli("verify", self.fixture, "--expect", "0" * 64, ok=False)

    def test_refuses_preexisting_destinations_and_links(self):
        cli("build", self.fixture, ok=False)
        cli("build", self.image, ok=False)
        link = self.base / "redirect"
        link.symlink_to(self.fixture)
        cli("build", link, ok=False)
        cli("build", link / "new", ok=False)
        cli("verify", link, ok=False)
        self.assertFalse((self.fixture / "new").exists())
        original = self.base / "original"
        self.image.rename(original)
        try:
            self.image.symlink_to(original)
            cli("verify", self.fixture, ok=False)
        finally:
            if self.image.is_symlink():
                self.image.unlink()
            original.rename(self.image)
        self.verify()

    def test_detects_changes_to_gpt_esp_msr_data_recovery_and_holes(self):
        with self.image.open("r+b", buffering=0) as stream:
            for offset in (1400, 250 * MIB, 261 * MIB, 277 * MIB, 32 * 1024**3,
                           SIZE - 1025 * MIB, SIZE - 512):
                with self.subTest(offset=offset):
                    previous = os.pread(stream.fileno(), 1, offset)
                    try:
                        os.pwrite(stream.fileno(), bytes([previous[0] ^ 1]), offset)
                        cli("verify", self.fixture, ok=False)
                    finally:
                        os.pwrite(stream.fileno(), previous, offset)
        self.verify()

    @unittest.skipUnless(os.environ.get("NAUTICAL_WITNESS_BOOT") == "1", "Optional isolated TCG boot")
    def test_boot(self):
        firmware = Path("/usr/share/edk2/x64")
        for piece in ("CODE", "VARS"):
            shutil.copyfile(firmware / f"OVMF_{piece}.4m.fd", self.base / f"{piece}.fd")
        argv = ["qemu-system-x86_64", "-nodefaults", "-machine", "q35,accel=tcg", "-cpu", "max",
                "-m", "512M", "-smp", "1", "-nic", "none", "-no-reboot", "-display", "none",
                "-vga", "std", "-serial", "file:boot.log", "-monitor", "none",
                "-drive", "if=pflash,format=raw,readonly=on,file=CODE.fd",
                "-drive", "if=pflash,format=raw,file=VARS.fd",
                "-drive", "file=disk/witness.img,if=none,id=witness,format=raw,snapshot=on",
                "-device", "virtio-blk-pci,drive=witness,serial=NAUTICAL-WITNESS-02,bootindex=1"]
        log = self.base / "boot.log"
        with subprocess.Popen(argv, cwd=self.base, stdin=subprocess.DEVNULL,
                              env={"PATH": "/usr/bin:/bin", "HOME": str(self.base), "TMPDIR": str(self.base)}) as vm:
            try:
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline and vm.poll() is None:
                    if log.exists() and b"EFI/BOOT/BOOTX64.EFI" in log.read_bytes():
                        break
                    time.sleep(0.2)
                self.assertIn(b"NAUTICAL QA - SECOND VIRTUAL DISK BOOTED", log.read_bytes())
                self.assertIn(b"EFI/BOOT/BOOTX64.EFI", log.read_bytes())
            finally:
                if vm.poll() is None:
                    vm.terminate()
                    try:
                        vm.wait(5)
                    except subprocess.TimeoutExpired:
                        vm.kill()
        self.verify()


if __name__ == "__main__":
    unittest.main(verbosity=2)
