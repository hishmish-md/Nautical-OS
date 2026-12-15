"""Tiny synthetic fixtures. No QEMU, guest files, WSL or real system probes."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


HERE = Path(__file__).absolute().parent
spec = importlib.util.spec_from_file_location("practice", HERE / "practice.py")
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


def header():
    data = bytearray(104)
    data[:8] = b"QFI\xfb\x00\x00\x00\x03"
    data[24:32] = (128 * p.GIB).to_bytes(8, "big")
    return data


class PracticeTests(unittest.TestCase):
    def setUp(self):
        ctx = contextlib.ExitStack()
        self.addCleanup(ctx.close)
        ctx.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.base = Path(ctx.enter_context(tempfile.TemporaryDirectory(dir=HERE)))
        old = os.umask(0o077)
        ctx.callback(os.umask, old)
        ctx.enter_context(patch.object(p, "BASE", self.base))
        ctx.enter_context(patch.object(p, "VARS_TEMPLATE", self.base / "template"))
        ctx.enter_context(patch.dict(os.environ, DISPLAY="fixture", PULSE_SERVER=""))
        ctx.enter_context(patch.object(os, "access", return_value=True))
        self.free = SimpleNamespace(free=30 * p.GIB)
        ctx.enter_context(patch.object(p.shutil, "disk_usage", return_value=self.free))
        self.required = 20 * p.GIB
        self.info = {"format": "qcow2", "virtual-size": 128 * p.GIB,
                     "format-specific": {"data": {}}}
        self.probes = ctx.enter_context(patch.object(subprocess, "check_output", side_effect=self.probe))
        self.commands = ctx.enter_context(patch.object(subprocess, "run", side_effect=self.fake_run))
        if os.name == "nt":
            # Windows has no POSIX owner-only mode. Test those bits separately below.
            validate = p.validate

            def simulate(item, kind, uid, private):
                mode = item.st_mode & ~0o077
                validate(SimpleNamespace(st_mode=mode, st_uid=uid, st_nlink=item.st_nlink),
                         kind, uid, private)

            ctx.enter_context(patch.object(os, "geteuid", return_value=1000, create=True))
            ctx.enter_context(patch.object(p, "validate", simulate))
        self.src = self.base / "workstation"
        self.dst = self.base / "practice"
        self.src.mkdir(mode=0o700)
        (self.src / ".guest").write_bytes(p.MARKER)
        (self.src / "empty.qcow2").write_bytes(header())
        p.VARS_TEMPLATE.write_bytes(b"template")
        (self.src / "vars.fd").write_bytes(b"firmware")
        (self.src / "serial.log").write_bytes(b"ignored")

    def probe(self, argv, **kwargs):
        self.assertEqual(argv[0], "/usr/bin/qemu-img")
        self.assertIn(argv[1], ("info", "measure"))
        result = self.info if argv[1] == "info" else {"required": self.required}
        return json.dumps(result).encode()

    def fake_run(self, argv, **kwargs):
        self.assertTrue(kwargs["check"])
        if argv[0] == "/usr/bin/qemu-img" and argv[1] == "convert":
            self.assertEqual(argv[-2:], [self.src / "empty.qcow2", self.dst / "empty.qcow2"])
            self.assertNotIn("-c", argv)
            with argv[-1].open("xb") as out:
                out.write(argv[-2].read_bytes())
        else:
            self.assertIn(argv[1], ("check", "-IB"))

    def test_first_run_only_offers_creation(self):
        self.assertEqual(p.run(self.dst, 7), p.MISSING)
        self.assertFalse(self.dst.exists())
        self.commands.assert_not_called()

    def test_only_copy_required_files_and_run_exact_guest(self):
        p.create(self.src, self.dst)
        self.assertEqual({f.name for f in self.dst.iterdir()},
                         {".guest", ".practice", "vars.fd", "empty.qcow2"})
        for name in ("vars.fd", "empty.qcow2"):
            self.assertFalse((self.src / name).samefile(self.dst / name))
            self.assertEqual((self.src / name).read_bytes(), (self.dst / name).read_bytes())
        (self.dst / "vars.fd").write_bytes(b"changes!")
        self.assertEqual((self.src / "vars.fd").read_bytes(), b"firmware")
        # Later starts do not need the original workstation at all.
        (self.src / ".guest").write_bytes(b"unavailable")
        self.assertEqual(p.run(self.dst, 7), 0)
        self.commands.assert_called_with(
            ["/usr/bin/python", "-IB", self.base / "guest.py", self.dst, "boot",
             "--window", "--graphics", "virtio", "--ram", "9216"], check=True, pass_fds=(7,))

    def test_repeated_launch_keeps_work_and_handles_guest_side_files(self):
        p.create(self.src, self.dst)
        self.commands.reset_mock()
        self.assertEqual(p.run(self.dst, 7), 0)
        for name in ("serial.log", "guest.pid"):
            (self.dst / name).write_bytes(b"synthetic")
        with (self.dst / "empty.qcow2").open("ab") as stream:
            stream.write(b"saved project")
        self.assertEqual(p.run(self.dst, 7), 0)
        self.assertEqual((self.dst / "empty.qcow2").read_bytes(), header() + b"saved project")
        (self.dst / "qmp").write_bytes(b"unexpected regular file")
        with self.assertRaises(p.Refused):
            p.run(self.dst, 7)
        self.assertEqual(self.commands.call_count, 2)

    def test_existing_folder_never_reused_or_replaced(self):
        self.dst.mkdir(mode=0o700)
        keep = self.dst / "empty.qcow2"
        keep.write_bytes(b"existing")
        with self.assertRaises(p.Refused):
            p.create(self.src, self.dst)
        with self.assertRaises(p.Refused):
            p.run(self.dst, 7)
        self.assertEqual(keep.read_bytes(), b"existing")
        self.commands.assert_not_called()

    def test_truncated_copy_cannot_start_or_be_overwritten(self):
        def fail_check(argv, **kwargs):
            if argv[1] == "check":
                raise subprocess.CalledProcessError(1, "synthetic")
            return self.fake_run(argv, **kwargs)

        self.commands.side_effect = fail_check
        with self.assertRaises(subprocess.CalledProcessError):
            p.create(self.src, self.dst)
        self.assertTrue((self.dst / "empty.qcow2").is_file())
        self.assertFalse((self.dst / ".practice").exists())
        with self.assertRaises(p.Refused):
            p.run(self.dst, 7)
        with self.assertRaises(p.Refused):
            p.create(self.src, self.dst)

    def test_reserve_and_invalid_estimate_fail_before_copy(self):
        self.free.free = self.required + p.RESERVE - 1
        for self.required in (self.required, 0, True, -1, None):
            with self.assertRaises(p.Refused):
                p.create(self.src, self.dst)
            self.assertFalse(self.dst.exists())
        self.commands.assert_not_called()

    def test_malformed_or_external_header_fails_before_probe(self):
        for offset in (0, 8, 16, 24, 79):
            image = header()
            image[offset] ^= 4
            (self.src / "empty.qcow2").write_bytes(image)
            with self.assertRaises(p.Refused):
                p.create(self.src, self.dst)
        self.probes.assert_not_called()

    def test_external_image_info_rejected(self):
        for extra in ({"backing-filename": "other"}, {"format-specific": None},
                      {"format-specific": {"data": {"data-file": "other"}}}):
            with patch.dict(self.info, extra), self.assertRaises(p.Refused):
                p.create(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_marker_firmware_and_hardlinks(self):
        for name in (".guest", "vars.fd"):
            file = self.src / name
            data = file.read_bytes()
            file.write_bytes(b"x")
            with self.assertRaises(p.Refused):
                p.create(self.src, self.dst)
            file.write_bytes(data)
        os.link(self.src / "vars.fd", self.base / "alias")
        with self.assertRaises(p.Refused):
            p.create(self.src, self.dst)
        self.commands.assert_not_called()

    def test_refuse_linked_log_and_low_space_on_restart(self):
        p.create(self.src, self.dst)
        self.commands.reset_mock()
        self.free.free = p.RESERVE - 1
        with self.assertRaises(p.Refused):
            p.run(self.dst, 7)
        self.free.free = 30 * p.GIB
        os.link(self.src / "serial.log", self.dst / "serial.log")
        with self.assertRaises(p.Refused):
            p.run(self.dst, 7)
        self.commands.assert_not_called()

    def test_preview_lock_refuses_concurrency(self):
        fcntl = Mock(LOCK_EX=2, LOCK_NB=4)
        fcntl.flock.side_effect = BlockingIOError()
        with (patch.dict(sys.modules, fcntl=fcntl),
              patch.object(os, "O_NOFOLLOW", getattr(os, "O_NOFOLLOW", 0), create=True),
              patch.object(os, "O_NONBLOCK", getattr(os, "O_NONBLOCK", 0), create=True),
              self.assertRaises(p.Refused), p.preview_lock()):
            self.fail("Must not enter while a preview holds the lock")
        fcntl.flock.assert_called_once()
        self.assertEqual(fcntl.flock.call_args.args[1], fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertTrue((self.base / "preview.lock").is_file())


class MetadataTests(unittest.TestCase):
    def test_reject_wrong_owner_links_and_unsafe_modes(self):
        for mode, uid, links in ((stat.S_IFREG | 0o600, 0, 1), (stat.S_IFREG | 0o644, 1000, 1),
                                 (stat.S_IFLNK | 0o600, 1000, 1), (stat.S_IFBLK | 0o600, 1000, 1),
                                 (stat.S_IFREG | 0o600, 1000, 2)):
            item = SimpleNamespace(st_mode=mode, st_uid=uid, st_nlink=links)
            with self.assertRaises(p.Refused):
                p.validate(item, stat.S_ISREG, 1000, True)


if __name__ == "__main__":
    unittest.main()
