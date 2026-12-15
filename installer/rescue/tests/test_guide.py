"""Read-only guide fixtures. Every device, mount and udev record is synthetic."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOL = Path(__file__).resolve().parents[1] / "nautical-rescue"
loader = importlib.machinery.SourceFileLoader("rescue_guide", str(TOOL))
app = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(app)

BOOT = "c89fe694-7ad9-4b86-9805-dae7ffb53ac6"
ROOT = "98e3c636-9a9e-4692-96de-bd3d09aab86c"
LIVE = app.Mount("1", "/", "/run/archiso/bootmnt", frozenset(["ro"]), "iso9660", "/dev/sr0")


class Guide(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="nt-guide-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.block = base / "sys"
        self.data = base / "data"
        self.mnt = base / "mnt"
        self.swaps = base / "swaps"
        self.swaps.write_text("Filename Type Size Used Priority\n")
        self.disk = base / "virtio2/block/vdb"
        for folder in (self.disk, self.data, self.block, self.mnt):
            folder.mkdir(parents=True)
        for name in ("loop0", "sr0", "ram0"):
            (self.block / name).mkdir()
        (self.disk / "serial").write_text("NAUTICAL-SCRATCH-01\n")
        (self.disk / "diskseq").write_text("51\n")
        (self.disk / "removable").write_text("0\n")
        starts = (0, 1, 513, 2561)
        sizes = (131072, 512, 2048, 131072 - 2562)
        for n in range(4):
            node = self.disk / f"vdb{n}" if n else self.disk
            node.mkdir(exist_ok=True)
            (self.block / node.name).symlink_to(node)
            (node / "size").write_text(str(sizes[n] * 2048))
            (node / "ro").write_text("0\n")
            (node / "dev").write_text(f"254:{n}\n")
            (node / "holders").mkdir()
            entries = {"PART_TABLE_TYPE": "gpt"}
            if n:
                (node / "partition").write_text(str(n))
                (node / "start").write_text(str(starts[n] * 2048))
                entries = {"PART_ENTRY_NUMBER": n, "PART_ENTRY_DISK": "254:0", "PART_ENTRY_SCHEME": "gpt",
                           "PART_ENTRY_SIZE": sizes[n] * 2048, "PART_ENTRY_OFFSET": starts[n] * 2048,
                           "PART_ENTRY_TYPE": app.ESP_TYPE if n == 1 else app.LINUX_TYPE,
                           "FS_UUID": ("", "ABCD-EF01", BOOT, ROOT)[n], "FS_USAGE": "filesystem",
                           "FS_TYPE": ("", "vfat", "ext4", "btrfs")[n], "FS_VERSION": ("", "FAT32", "1.0", "")[n],
                           "FS_LABEL": "$(false) malicious label \x1b[2J"}
            self.record(n).write_text("".join(f"E:ID_{key}={val}\n" for key, val in entries.items()))
        self.rows = [LIVE]
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        for key, value in dict(SYS_BLOCK=self.block, UDEV_DATA=self.data, GUIDE_MNT=self.mnt,
                              GUIDE_SWAPS=self.swaps, mounts=lambda: self.rows, live=lambda rows: None).items():
            ctx.enter_context(patch.object(app, key, value))
        self.original_number = app.guide_number
        ctx.enter_context(patch.object(app, "guide_number", side_effect=lambda n: (n / "dev").read_text().strip()))
        self.run = ctx.enter_context(patch.object(app, "run", side_effect=AssertionError("non-guide action")))
        ctx.enter_context(patch.object(app, "create_snapshot", side_effect=AssertionError("unexpected write")))

    def record(self, number):
        return self.data / f"b254:{number}"

    def encrypted(self):
        path = self.record(3)
        path.write_text(path.read_text().replace("=btrfs", "=crypto_LUKS").replace("=filesystem", "=crypto")
                        .replace("FS_VERSION=\n", "FS_VERSION=2\n"))

    def invoke(self, success=True):
        with patch.object(app.sys, "argv", ["nautical-rescue", "guide"]), \
                redirect_stderr(io.StringIO()) as errors, redirect_stdout(io.StringIO()) as out:
            result = app.main()
        self.run.assert_not_called()
        self.assertEqual(result, 0 if success else 1, errors.getvalue())
        self.assertNotIn("malicious", out.getvalue() + errors.getvalue())
        self.assertNotIn("\x1b", out.getvalue() + errors.getvalue())
        if not success:
            self.assertFalse(out.getvalue())
            self.assertIn("stopped", errors.getvalue())
        return out.getvalue()

    def test_plain_guide_is_specific_and_passive(self):
        text = self.invoke()
        self.assertIn("rootdev=/dev/vdb3", text)
        self.assertNotIn("/dev/vda", text)
        self.assertNotIn("cryptsetup", text)
        self.assertIn("cannot prove identity", text)
        self.assertIn("ro,rescue=nologreplay", text)
        self.assertIn("ro,noload /dev/vdb2", text)
        self.assertIn("ro,umask=0077 /dev/vdb1", text)
        self.assertLess(text.index("nautical-recovery-check"), text.index("nautical-rescue plan"))
        self.assertLess(text.index("umount /mnt/pool"), text.index("nautical-rescue clone"))
        self.assertIn("Nautical Linux LTS - Text recovery", text)
        self.assertEqual(list(self.mnt.iterdir()), [])

    def test_encrypted_guide_separates_unlock_modes(self):
        self.encrypted()
        text = self.invoke()
        self.assertIn("contents unknown", text)
        self.assertIn("mapper=luks-" + ROOT, text)
        self.assertIn('cryptsetup open --type luks2 --readonly /dev/vdb3 "$mapper"', text)
        self.assertLess(text.index("cryptsetup close"), text.index('cryptsetup open --type luks2 /dev/vdb3'))
        self.assertIn('rootdev="/dev/mapper/$mapper"', text)
        self.assertNotIn("rootdev=/dev/vdb3", text)

    def test_ambiguous_partial_and_unknown(self):
        for name in ("vda", "sdc", "nvme0n1", "dm-0", "vdc;echo-malicious"):
            other = self.block / name
            other.mkdir()
            self.invoke(False)
            other.rmdir()
        (self.block / "vdb2").unlink()
        self.invoke(False)

    def test_refuse_mounted_held_mapped_or_active_swap(self):
        for path, source, fs in (("/mnt/pool", "tmpfs", "tmpfs"), ("/boot", "/dev/vdb2", "ext4"),
                                 ("/selected", "alias", "btrfs")):
            self.rows.append(app.Mount("5", "/", path, frozenset(["ro"]), fs, source))
            self.invoke(False)
            self.rows.pop()
        holder = self.disk / "vdb3/holders/dm-0"
        holder.touch()
        self.invoke(False)
        holder.unlink()
        self.swaps.write_text("Filename\n/dev/vdb3 partition 4000 0 0\n")
        self.invoke(False)

    def test_refuse_stale_mountpoints_or_symlink(self):
        (self.mnt / "pool").symlink_to(self.disk)
        self.invoke(False)

    def test_udev_conflicts_and_bad_identity(self):
        for n, old, bad in ((0, "gpt", "dos"), (1, "vfat", "ntfs"), (2, "ext4", "xfs"),
                             (2, "PART_ENTRY_DISK=254:0", "PART_ENTRY_DISK=253:0"),
                             (3, "PART_ENTRY_NUMBER=3", "PART_ENTRY_NUMBER=2"),
                             (3, "PART_ENTRY_OFFSET=", "PART_ENTRY_OFFSET=1"),
                             (3, ROOT, "injected;echo-malicious"), (3, ROOT, BOOT)):
            with self.subTest(n=n, field=old):
                path = self.record(n)
                content = path.read_text()
                path.write_text(content.replace(old, bad))
                self.invoke(False)
                path.write_text(content)
        with self.record(2).open("a") as data:
            data.write("E:ID_FS_TYPE=ext4\n")
        self.invoke(False)

    def test_refuse_other_encryption_versions(self):
        self.encrypted()
        self.record(3).write_text(self.record(3).read_text().replace("FS_VERSION=2", "FS_VERSION=1"))
        self.invoke(False)

    def test_refuse_removable_foreign_or_read_only(self):
        for key, value in (("removable", "1"), ("serial", "unknown"), ("ro", "1"),
                           ("vdb2/ro", "1"), ("vdb1/size", "4096"), ("size", "0")):
            path = self.disk / key
            original = path.read_text()
            path.write_text(value)
            self.invoke(False)
            path.write_text(original)

    def test_no_guide_if_live_validation_or_recheck_fails(self):
        with patch.object(app, "live", side_effect=app.Refusal("live checks failed")):
            self.invoke(False)
        case = app.guide_candidate()
        with patch.object(app, "guide_candidate", side_effect=[case, case._replace(sequence=99)]):
            self.invoke(False)

    def test_no_guessed_paths_or_substitution(self):
        case = app.guide_candidate()
        with self.assertRaises(app.Refusal):
            app.guide_steps(case._replace(disk="vdb;echo-malicious"))
        with self.assertRaises(app.Refusal):
            app.guide_steps(case._replace(identities=("fake", "fake", "$(false)")))
        for mode, device in ((stat.S_IFLNK, 0), (stat.S_IFBLK, os.makedev(8, 9))):
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_rdev=device)), \
                    self.assertRaises(app.Refusal):
                self.original_number(self.disk)

    def test_guide_rejects_targets_and_clone_flags(self):
        for args in (["guide", "--pool", "/mnt/pool"], ["guide", "--snapshot", "1"], ["plan"], ["clone"]):
            with patch.object(app.sys, "argv", ["nautical-rescue", *args]), redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                app.main()
            self.assertEqual(caught.exception.code, 2)
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
