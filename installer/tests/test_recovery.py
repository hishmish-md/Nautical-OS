"""Exercise the standalone offline audit on disposable files only."""
import json
import os
import errno
from pathlib import Path
import runpy
import struct
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
TOOL = HERE / "diagnostics/nautical-recovery-check"
TEMPLATE = HERE / "overlay/usr/share/nautical-installer/11_nautical_recovery.in"
sys.path.insert(0, str(HERE / "overlay/usr/lib/nautical-installer"))
import target

RECOVERY = runpy.run_path(str(TOOL))
ROOT_ID = "e760ee37-cb3d-401f-b55b-20ac1a6c5916"
BOOT_ID = "17874ed6-117d-4c9f-8db0-3ca11eec8282"
LUKS_ID = "f35384da-7d32-456b-b0d5-f7360ebdff4d"


def pe_binary():
    body = bytearray(1024)
    body[:2] = b"MZ"
    struct.pack_into("<I", body, 60, 128)
    body[128:134] = b"PE\x00\x00\x64\x86"
    body[152:154] = b"\x0b\x02"
    body[220:222] = b"\x0a\x00"
    return bytes(body)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux descriptor-relative file checks")
class AuditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="nautical-recovery-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "target"
        self.root.mkdir()

    def put(self, path, data):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def prepare(self, encrypted=False):
        part = dict(luksUuid=LUKS_ID, luksMapperName="mapped", luksPassphrase="SECRET_PASS") if encrypted else {}
        device = "/dev/mapper/mapped" if encrypted else "UUID=" + ROOT_ID
        self.put("usr/lib/os-release", "ID=arch\n")
        self.put("usr/share/nautical/os-release", 'ID=nautical\nID_LIKE="arch"\n')
        self.put("etc/default/grub-btrfs/config", "# defaults\n")
        self.put("etc/default/grub", 'GRUB_CMDLINE_LINUX=""\n')
        (self.root / "etc/os-release").symlink_to("../usr/share/nautical/os-release")
        self.put("etc/snapper/configs/root", 'SUBVOLUME="/"\nFSTYPE="btrfs"\n')
        self.put("etc/crypttab", "SECRET_NEVER_OPEN\n")
        self.put("etc/shadow", "SECRET_NEVER_OPEN\n")
        self.put("home/SECRET_USER/id_rsa", "SECRET_NEVER_OPEN\n")
        self.put("root/private", "SECRET_NEVER_OPEN\n")
        for directory in (".snapshots/1/snapshot", "etc/grub.d", "var/lib/pacman/local"):
            (self.root / directory).mkdir(parents=True)
        self.put("etc/fstab", "".join(f"{device} {p} btrfs subvol={s},compress=zstd:1 0 0\n"
                for p, s in target.SUBVOLUMES.items()) + "UUID=" + BOOT_ID + " /boot ext4 defaults 0 2\n"
                "UUID=AAAA-BBBB /boot/efi vfat defaults,umask=0077 0 2\n")
        self.put("boot/efi/EFI/Nautical/grubx64.efi", pe_binary())
        self.put("boot/efi/EFI/BOOT/BOOTX64.EFI", pe_binary())
        target.boot_settings(self.root, part)
        with patch.object(target, "output", side_effect=lambda *a: BOOT_ID if a[-1].endswith("/boot") else ROOT_ID):
            target.write_recovery(self.root, part, TEMPLATE)
        recovery = (self.root / "etc/grub.d/11_nautical_recovery").read_text()
        self.assertNotIn("SECRET", recovery)
        self.assertIn("--set=root " + BOOT_ID, recovery)
        config = []
        for name in ("linux", "linux-lts"):
            image = b"MZ" + bytes(512) + b"HdrS" + bytes(800) + name.encode()
            self.put("boot/vmlinuz-" + name, image)
            self.put(f"boot/initramfs-{name}.img", b"070701" + bytes(1024))
            modules = f"usr/lib/modules/7.1.2-arch-{name}"
            self.put(modules + "/pkgbase", name + "\n")
            self.put(modules + "/vmlinuz", image)
            self.put(modules + "/modules.dep", "extramodules/nvidia.ko.zst:\n")
            self.put(modules + "/modules.builtin", "kernel/fs/btrfs/btrfs.ko\n")
            config.append(f"linux /vmlinuz-{name} root={device} rw rootflags=subvol=@ {target.encryption(part)}\n"
                          f"initrd /initramfs-{name}.img\n")
        config.append(recovery.split("<<'NAUTICAL_ENTRY'\n")[1].split("\nNAUTICAL_ENTRY")[0])
        self.put("boot/grub/grub.cfg", "".join(config))
        target.check_boot_files(self.root, part)

    def inspect(self):
        tree = RECOVERY["Tree"](str(self.root))
        try:
            report = RECOVERY["Audit"](tree).run()
        finally:
            os.close(tree.fd)
        safe = json.dumps(report)
        for text in (ROOT_ID, BOOT_ID, LUKS_ID, "SECRET", str(self.root)):
            self.assertNotIn(text, safe)
        return report

    def test_plain_and_public_metadata_only(self):
        self.prepare()
        original = os.open
        accessed = []

        def opened(path, *args, **kwargs):
            accessed.append(str(path))
            return original(path, *args, **kwargs)

        with patch.object(os, "open", side_effect=opened):
            result = self.inspect()
        self.assertEqual(result["result"], "pass", result)
        self.assertFalse({"home", "shadow", "id_rsa", "crypttab", "private", "SECRET_USER"} & set(accessed))

    def test_encrypted_and_wrong_mapping(self):
        self.prepare(encrypted=True)
        result = self.inspect()
        self.assertEqual(result["result"], "pass", result)
        cfg = self.root / "boot/grub/grub.cfg"
        cfg.write_text(cfg.read_text().replace("=mapped", "=wrong", 1))
        result = self.inspect()
        self.assertIn("boot.encryption", [c["id"] for c in result["checks"] if c["status"] == "fail"])

    def test_damaged_kernel_esp_home_and_recovery(self):
        self.prepare()
        self.put("boot/efi/EFI/BOOT/BOOTX64.EFI", b"broken")
        self.put("boot/vmlinuz-linux-lts", b"broken")
        fstab = self.root / "etc/fstab"
        fstab.write_text(fstab.read_text().replace("subvol=/@home", "subvol=/@"))
        cfg = self.root / "boot/grub/grub.cfg"
        cfg.write_text(cfg.read_text().replace("nomodeset", ""))
        bad = {c["id"] for c in self.inspect()["checks"] if c["status"] == "fail"}
        self.assertTrue({"storage.isolation", "boot.uefi", "kernel.linux-lts",
                         "modules.linux-lts", "boot.recovery"} <= bad)

    def test_link_fifo_and_hardlink_refused(self):
        self.prepare()
        outside = self.root.parent / "SECRET"
        outside.write_text((self.root / "etc/fstab").read_text())
        fstab = self.root / "etc/fstab"
        fstab.unlink()
        fstab.symlink_to(outside)
        self.assertEqual(self.inspect()["result"], "fail")
        fstab.unlink()
        os.link(outside, fstab)
        self.assertEqual(self.inspect()["result"], "fail")
        fstab.unlink()
        try:
            os.mkfifo(fstab)
        except OSError as error:
            if error.errno != errno.ENOTSUP:
                raise
            # Some checkout filesystems (such as WSL DrvFS) have no FIFO type.
            # Simulate only that stat result and ensure no read is attempted.
            fstab.write_text("unreadable")
            fifo = os.stat_result((stat.S_IFIFO | 0o600, *fstab.stat()[1:]))
            tree = RECOVERY["Tree"](str(self.root))
            try:
                with patch.object(os, "fstat", return_value=fifo):
                    self.assertEqual(tree.text("etc/fstab"), "")
            finally:
                os.close(tree.fd)
        else:
            self.assertEqual(self.inspect()["result"], "fail")

    def test_cli_no_changes_and_invalid_root(self):
        self.prepare()
        config = self.root / "boot/grub/grub.cfg"
        baseline = config.stat()
        run = subprocess.run([sys.executable, "-ISB", TOOL, "--root", self.root, "--json"],
                             capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(run.stdout)["result"], "pass")
        self.assertNotIn("SECRET", run.stdout)
        after = config.stat()
        self.assertEqual(baseline.st_mtime_ns, after.st_mtime_ns)
        self.assertEqual(baseline.st_size, after.st_size)
        for bad in ("/", "relative", "/sys", "/proc/self/root", "/dev", str(self.root) + "/.."):
            with self.assertRaises(ValueError):
                RECOVERY["Tree"](bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
