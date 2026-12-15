"""Signed addon fixtures. No mounts, block devices or system installation paths."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.machinery
import importlib.util
import io
import mmap
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
TOOL = HERE / "addons/nautical-media"
sys.path.insert(0, str(HERE / "overlay/usr/lib/nautical-installer"))
import media as live_media


def load_tool():
    loader = importlib.machinery.SourceFileLoader("media_tool", str(TOOL))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("gpg") and shutil.which("gpgv"),
                     "Linux with gnupg required")
class AddonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()
        home = tempfile.TemporaryDirectory(prefix="nautical-addon-key-")
        cls.addClassCleanup(home.cleanup)
        cls.env = dict(PATH="/usr/bin", HOME=home.name, GNUPGHOME=home.name, LANG="C")
        cls.addClassCleanup(subprocess.run, ["gpgconf", "--kill", "gpg-agent"], env=cls.env)
        cls.gpg = ["/usr/bin/gpg", "--batch", "--no-auto-key-retrieve", "--pinentry-mode",
                   "loopback", "--passphrase", ""]
        cls.invoke(["--quick-generate-key", "Disposable fixture <test@example.invalid>", "ed25519", "sign", "1d"])
        cls.keyring = Path(home.name) / "fixture.gpg"
        cls.keyring.write_bytes(cls.invoke(["--export"]))

    @classmethod
    def invoke(cls, args, data=b""):
        return subprocess.run(cls.gpg + args, env=cls.env, input=data, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="nautical-addon-")
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.media = self.base / "disc/nautical"
        self.media.mkdir(parents=True)
        self.models = self.base / "system/models"
        self.runtime = self.base / "system/opt/runtime"
        self.models.mkdir(parents=True)
        self.runtime.parent.mkdir(parents=True)
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(redirect_stderr(self.output))
        self.enterContext(patch.object(self.tool, "MODELS", self.models))
        self.enterContext(patch.object(self.tool, "RUNTIME", self.runtime))
        self.enterContext(patch.object(self.tool, "trusted_key", return_value=self.keyring))
        # Only the read-only mount test is simulated. File descriptors, hashes,
        # GnuPG verification, extraction and publication all use real tools.
        with patch.object(self.tool, "check_mount"):
            self.disc = self.tool.Medium(self.media.parent)
        self.addCleanup(os.close, self.disc.fd)

    def signed(self, rel, entries):
        manifest = self.media / rel
        text = "".join(f"{hashlib.sha256((manifest.parent / p).read_bytes()).hexdigest()}  {p}\n"
                       for p in entries).encode()
        manifest.write_bytes(text)
        sig = self.invoke(["--detach-sign"], text)
        Path(str(manifest) + ".sig").write_bytes(sig)
        return text, sig

    def make_model(self, role):
        directory = self.media / "models" / role
        directory.mkdir(parents=True)
        (directory / "weights.safetensors").write_bytes(b"weights")
        (directory / "nautical-model.json").write_text('{"fine_tuned":false}')
        (directory.parent / (role + ".gguf")).write_bytes(b"alternate")
        return self.signed(f"models/{role}.sha256",
                           [role + "/weights.safetensors", role + "/nautical-model.json", role + ".gguf"])

    def fixture_directory(self, path, create=False):
        self.assertTrue(path.is_relative_to(self.base / "system"))
        if create:
            path.mkdir(parents=True, exist_ok=True)
        while not path.exists():
            path = path.parent
        return path

    def install(self, role):
        # DrvFS and unprivileged CI do not provide root-owned system directories.
        with patch.object(self.tool, "checked_directory", side_effect=self.fixture_directory), \
                patch.object(self.tool, "confirm") as confirm:
            self.tool.add(self.disc, role)
            confirm.assert_called_once_with(role)

    def test_only_authenticated_requested_profile_published(self):
        self.make_model("light")
        self.make_model("full")
        self.assertEqual(self.tool.listing(self.disc), 0)
        self.assertIn("not fine-tuned", self.output.getvalue())
        preference = self.base / "system/model-profile"
        preference.write_text("none\n")
        self.install("light")
        self.assertEqual((self.models / "light/weights.safetensors").read_bytes(), b"weights")
        self.assertTrue((self.models / "light.gguf").exists())
        self.assertFalse((self.models / "full").exists())
        self.assertFalse(self.runtime.exists())
        self.assertEqual(preference.read_text(), "none\n")
        with self.assertRaises(FileExistsError):
            self.tool.publish(self.models / "light.gguf", self.models / "light/weights.safetensors")
        self.assertEqual((self.models / "light/weights.safetensors").read_bytes(), b"weights")

    def removal_fixture(self, choice="light"):
        self.make_model("light")
        self.install("light")
        self.marker = self.base / "system/etc/nautical/model-profile"
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text(choice + "\n")
        self.marker.chmod(0o644)
        fake_groups = self.base / "cgroup"
        fake_groups.mkdir()
        (fake_groups / "cgroup.controllers").touch()
        self.events = fake_groups / "user.slice/user-123.slice/app.slice/nautical-model.service/cgroup.events"
        self.events.parent.mkdir(parents=True)
        self.events.write_text("populated 0\n")
        self.enterContext(patch.object(self.tool, "CGROUPS", fake_groups))
        self.enterContext(patch.object(self.tool, "PROFILE", self.marker))
        self.enterContext(patch.object(self.tool, "checked_directory", side_effect=self.fixture_directory))
        self.choice = self.enterContext(patch.object(self.tool, "remove_confirm"))
        # Emulate the installed mounts and ownership in an unprivileged temporary tree.
        # The real kernel provides exclusive file leases, rename and fsync.
        fd = os.open(self.marker.parent, self.tool.DIR_FLAGS)
        self.addCleanup(os.close, fd)
        self.root_mount = self.tool.mount_id(fd)
        self.enterContext(patch.object(self.tool, "removal_mounts", return_value=self.root_mount))
        real_stat = os.fstat
        real_object = self.tool.trusted_object

        def owned(fd):
            attributes = list(real_stat(fd))
            attributes[4:6] = [0, 0]
            return os.stat_result(attributes)

        def validate(path, mount, mode):
            self.assertTrue(path.is_relative_to(self.base / "system"))
            if path == self.marker:
                mount = (mount[0], self.marker.parent.stat().st_dev)
            return real_object(path, mount, mode)

        self.enterContext(patch.object(os, "fstat", side_effect=owned))
        self.enterContext(patch.object(self.tool, "trusted_object", side_effect=validate))

    def test_remove_signed_profile_only(self):
        self.removal_fixture()
        self.make_model("full")
        self.install("full")
        self.runtime.mkdir()
        (self.runtime / "binary").write_text("runtime")
        custom = self.models / "custom"
        custom.mkdir()
        (custom / "named.gguf").write_text("owned by the user")
        self.tool.remove(self.disc, "light")
        self.choice.assert_called_once_with("REMOVE", "light")
        self.assertEqual(self.marker.read_text(), "none\n")
        self.assertFalse((self.models / "light").exists())
        self.assertFalse((self.models / "light.gguf").exists())
        self.assertEqual((self.models / "full.gguf").read_bytes(), b"alternate")
        self.assertEqual((self.models / "full/weights.safetensors").read_bytes(), b"weights")
        self.assertEqual((custom / "named.gguf").read_text(), "owned by the user")
        self.assertEqual((self.runtime / "binary").read_text(), "runtime")
        self.assertEqual(self.tool.transaction_names(), [])
        self.install("light")
        self.assertEqual(self.marker.read_text(), "none\n")

    def test_remove_decouples_install_choice(self):
        self.removal_fixture("full")
        before = self.marker.stat()
        self.tool.remove(self.disc, "light")
        self.assertEqual(self.marker.read_text(), "full\n")
        self.assertEqual(self.marker.stat().st_ino, before.st_ino)
        with self.assertRaises(self.tool.Stop):
            self.tool.remove(self.disc, "runtime")

    def test_remove_full_without_changing_light(self):
        self.removal_fixture("full")
        self.make_model("full")
        self.install("full")
        self.tool.remove(self.disc, "full")
        self.choice.assert_called_once_with("REMOVE", "full")
        self.assertFalse((self.models / "full.gguf").exists())
        self.assertFalse((self.models / "full").exists())
        self.assertEqual(self.marker.read_text(), "none\n")
        self.assertEqual((self.models / "light.gguf").read_bytes(), b"alternate")
        self.assertTrue((self.models / "light/weights.safetensors").is_file())

    def test_remove_refuses_in_use_profile_and_unknown_files(self):
        self.removal_fixture()
        weights = self.models / "light/weights.safetensors"
        self.events.write_text("populated 1\n")
        with self.assertRaisesRegex(self.tool.Stop, "Stop all local"):
            self.tool.remove(self.disc, "light")
        self.events.write_text("populated 0\n")
        extra = self.models / "light/custom"
        extra.write_text("user")
        with self.assertRaisesRegex(self.tool.Stop, "extra item"):
            self.tool.remove(self.disc, "light")
        self.assertEqual(extra.read_text(), "user")
        extra.unlink()
        self.choice.assert_not_called()
        with weights.open("rb"), self.assertRaisesRegex(self.tool.Stop, "in use"):
            self.tool.remove(self.disc, "light")
        with weights.open("rb") as reader:
            mapped = mmap.mmap(reader.fileno(), 0, access=mmap.ACCESS_READ)
        with mapped, self.assertRaisesRegex(self.tool.Stop, "in use"):
            self.tool.remove(self.disc, "light")
        self.assertEqual(self.marker.read_text(), "light\n")
        self.assertEqual(weights.read_bytes(), b"weights")
        self.assertEqual(self.tool.transaction_names(), [])

    def test_refuse_wrong_signature_or_owner_and_cannot_change_another_profile(self):
        self.removal_fixture()
        signature = self.media / "models/light.sha256.sig"
        original = signature.read_bytes()
        signature.write_bytes(original + original)
        with self.assertRaisesRegex(self.tool.Stop, "Signature verification failed"):
            self.tool.remove(self.disc, "light")
        signature.write_bytes(original)
        wrong = self.models / "light.gguf"
        inode = wrong.stat().st_ino
        owned = os.fstat

        def nonroot(fd):
            entry = owned(fd)
            if entry.st_ino != inode:
                return entry
            updated = list(entry)
            updated[4] = 123
            return os.stat_result(updated)

        with patch.object(os, "fstat", side_effect=nonroot), self.assertRaisesRegex(self.tool.Stop, "ownership"):
            self.tool.remove(self.disc, "light")
        self.choice.assert_not_called()
        self.assertEqual(wrong.read_bytes(), b"alternate")
        self.assertEqual(self.marker.read_text(), "light\n")

    def test_remove_refuses_changes_links_and_untrusted_modes(self):
        self.removal_fixture()
        weights = self.models / "light/weights.safetensors"
        weights.chmod(0o666)
        with self.assertRaises(self.tool.Stop):
            self.tool.remove(self.disc, "light")
        weights.chmod(0o644)
        other = self.base / "outside"
        os.link(weights, other)
        with self.assertRaises(self.tool.Stop):
            self.tool.remove(self.disc, "light")
        weights.unlink()
        weights.symlink_to(other)
        with self.assertRaises(self.tool.Stop):
            self.tool.remove(self.disc, "light")
        self.assertEqual(other.read_bytes(), b"weights")
        weights.unlink()
        weights.write_bytes(b"altered")
        with self.assertRaisesRegex(self.tool.Stop, "contents changed"):
            self.tool.remove(self.disc, "light")
        self.choice.assert_not_called()
        self.assertEqual(self.marker.read_text(), "light\n")

    def test_remove_confirmation_and_recheck(self):
        self.removal_fixture()
        self.choice.side_effect = self.tool.Stop("cancel")
        with self.assertRaises(self.tool.Stop):
            self.tool.remove(self.disc, "light")
        self.choice.side_effect = lambda *_: (self.models / "light.gguf").write_bytes(b"mutated")
        with self.assertRaises(self.tool.Stop):
            self.tool.remove(self.disc, "light")
        self.assertEqual(self.marker.read_text(), "light\n")
        self.assertEqual(self.tool.transaction_names(), [])

    def test_failed_second_move_restores_profile_and_both_locations(self):
        self.removal_fixture()
        original = self.tool.publish

        def interpose(path, target):
            if path == self.models / "light.gguf":
                raise OSError("failed second move")
            original(path, target)

        with patch.object(self.tool, "publish", side_effect=interpose), self.assertRaises(OSError):
            self.tool.remove(self.disc, "light")
        self.assertEqual(self.tool.transaction_names(), [])
        self.assertEqual(self.marker.read_text(), "light\n")
        self.assertEqual((self.models / "light.gguf").read_bytes(), b"alternate")
        self.assertEqual((self.models / "light/weights.safetensors").read_bytes(), b"weights")

    def test_interrupted_private_cleanup_requires_explicit_finish(self):
        self.removal_fixture()
        original = Path.unlink

        def interpose(path, *args, **kwargs):
            if path.name == "weights.safetensors" and ".committed" in str(path):
                raise OSError("simulated interruption")
            return original(path, *args, **kwargs)

        with patch.object(Path, "unlink", new=interpose), self.assertRaises(OSError):
            self.tool.remove(self.disc, "light")
        transaction, = self.tool.transaction_names()
        self.assertTrue(transaction.endswith(".committed"))
        self.assertFalse((self.models / "light").exists())
        self.assertFalse((self.models / "light.gguf").exists())
        self.assertEqual(self.marker.read_text(), "none\n")
        self.tool.remove(self.disc, "light")
        self.choice.assert_called_with("FINISH", "light")
        self.assertEqual(self.tool.transaction_names(), [])

    def test_interrupted_prepare_requires_explicit_restore(self):
        self.removal_fixture()
        _, entries = self.tool.description(self.disc, "light")
        _, _, stage = self.tool.removal_state(entries, "light", "light", None)
        stage.mkdir(mode=0o700)
        self.marker.write_text("none\n")
        self.tool.publish(self.models / "light", stage / "light")
        self.tool.remove(self.disc, "light")
        self.choice.assert_called_once_with("RESTORE", "light")
        self.assertEqual(self.marker.read_text(), "light\n")
        self.assertTrue((self.models / "light").is_dir())
        self.assertTrue((self.models / "light.gguf").is_file())
        self.assertEqual(self.tool.transaction_names(), [])

    def test_remove_mounts_require_original_model_subvolume(self):
        records = ("15 1 0:42 /@ / rw - btrfs /dev/vda3 rw\n"
                   f"19 15 0:43 /@models {self.models} rw - btrfs /dev/vda3 rw\n")
        with patch.object(self.tool, "mount_id", return_value="19"), \
                patch.object(Path, "read_text", return_value=records) as read:
            self.assertEqual(self.tool.removal_mounts(10), "15")
            for bad in (records.replace("/@models", "/@docker"), records.replace("rw", "ro"),
                        records.replace("vda3", "vdb3", 1), records.replace("/@ ", "/@recovery "),
                        records + f"20 19 0:10 / {self.models}/light rw - tmpfs tmpfs rw\n"):
                read.return_value = bad
                with self.assertRaises(self.tool.Stop):
                    self.tool.removal_mounts(10)

    def test_bad_signature_and_different_payload_rejected(self):
        text, signature = self.make_model("light")
        with self.assertRaises(self.tool.Stop):
            self.tool.verify_signature(text + b"extra", signature)
        with self.assertRaises(self.tool.Stop):
            self.tool.verify_signature(text, signature + signature)
        (self.media / "models/light.gguf").write_bytes(b"mutated")
        with self.assertRaises(self.tool.Stop):
            self.install("light")
        self.assertEqual(list(self.models.iterdir()), [])
        (self.media / "models/light.sha256.sig").write_bytes(b"bad")
        with self.assertRaises(self.tool.Stop):
            self.tool.description(self.disc, "light")

    def test_partial_matching_install_skips_identical_files_and_refuses_conflicts(self):
        self.make_model("light")
        existing = self.models / "light/weights.safetensors"
        existing.parent.mkdir()
        existing.write_bytes(b"weights")
        existing.chmod(0o644)
        inode = existing.stat().st_ino
        # Only emulate the root ownership bit on our fixture files.
        real_stat = Path.lstat

        def owned(path):
            info = real_stat(path)
            if path.is_relative_to(self.models):
                return SimpleNamespace(st_mode=info.st_mode, st_uid=0,
                                       st_size=info.st_size, st_nlink=info.st_nlink)
            return info

        with patch.object(Path, "lstat", new=owned):
            self.install("light")
            self.assertEqual(existing.stat().st_ino, inode)
            self.assertEqual((self.models / "light.gguf").read_bytes(), b"alternate")
            with patch.object(self.tool, "checked_directory", side_effect=self.fixture_directory), \
                    patch.object(self.tool, "confirm") as confirm:
                self.tool.add(self.disc, "light")
                existing.write_bytes(b"altered")
                with self.assertRaisesRegex(self.tool.Stop, "differs"):
                    self.tool.add(self.disc, "light")
                confirm.assert_not_called()
            self.assertEqual(existing.read_bytes(), b"altered")

    def test_refuse_untrusted_nested_mount_before_reading_payload(self):
        self.make_model("light")
        with patch.object(self.tool, "mount_id", return_value="different"), \
                self.assertRaisesRegex(self.tool.Stop, "nested mount"):
            self.tool.description(self.disc, "light")

    def test_installer_checks_only_selected_signatures_before_hashing(self):
        self.make_model("light")
        for image in ("x86_64/target.sfs", "runtime/runtime.sfs"):
            path = self.media / image
            path.parent.mkdir()
            path.write_bytes(b"test image")
            self.signed(image + ".sha256", [path.name])
        with patch.object(live_media, "trusted_key", return_value=self.keyring):
            plan = live_media.describe(self.media, "light")
            self.assertEqual(len(plan["files"]), 5)
            signature = self.media / "models/light.sha256.sig"
            signature.write_bytes(signature.read_bytes() * 2)
            with self.assertRaisesRegex(live_media.InstallError, "Signature verification failed"):
                live_media.verify(self.media, "light", lambda _: self.fail("hashing began"))
            signature.unlink()
            with self.assertRaisesRegex(live_media.InstallError, "Missing or invalid signature"):
                live_media.describe(self.media, "light")
            live_media.describe(self.media, "none")
            unsigned = self.media / "x86_64/target.sfs.sha256"
            unsigned.write_bytes(unsigned.read_bytes().replace(b"  ", b" *"))
            with self.assertRaisesRegex(live_media.InstallError, "Signature verification failed"):
                live_media.describe(self.media, "none")

    def test_bad_paths_and_links_rejected(self):
        for path in ("../escape", "full/t", "light/../escape", "/light/file", "light//bad", r"light\bad"):
            with self.subTest(path=path), self.assertRaises(self.tool.Stop):
                self.tool.parse_manifest(("f"*64 + "  " + path + "\n").encode(), "light")
        outside = self.base / "outside"
        outside.write_text("untouched")
        (self.media / "redirect").symlink_to(outside)
        with self.assertRaises(self.tool.Stop):
            self.disc.small("redirect", 1024)
        for link in ("../outside", "missing", "cycle"):
            with self.subTest(link=link), self.assertRaises(self.tool.Stop):
                self.tool.check_links({("cycle",): ("l", len(link), link)})
        with self.assertRaises(self.tool.Stop):
            self.tool.checked_directory(self.media / "redirect")

    def test_readonly_mount_and_capacity_rules(self):
        record = r"76 60 11:0 / /media/Complete\040ISO ro,relatime - iso9660 /dev/sr0 ro"
        location = Path("/media/Complete ISO")
        self.assertTrue(self.tool.iso_mount(record, "76", location))
        for bad in (record.replace("iso9660", "ext4"), record.replace(" ro,", " rw,"),
                    record.removesuffix(" ro") + " rw", record.replace(" / ", " /subdir ")):
            self.assertFalse(self.tool.iso_mount(bad, "76", location))
        self.assertFalse(self.tool.iso_mount(record, "77", location))
        self.assertFalse(self.tool.iso_mount(record, "76", location / "subdirectory"))
        fs = SimpleNamespace(f_flag=0, f_frsize=4096, f_bavail=8, f_files=1024, f_favail=1000)
        with patch.object(os, "statvfs", return_value=fs):
            with self.assertRaises(self.tool.Stop):
                self.tool.capacity(self.models, [4096], 1)
            fs.f_bavail = 1048576
            fs.f_favail = 1
            with self.assertRaises(self.tool.Stop):
                self.tool.capacity(self.models, [4096], 1)

    def test_confirmation_is_exact(self):
        with patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(sys.stdout, "isatty", return_value=True):
            with patch("builtins.input", return_value="ADD full"), self.assertRaises(self.tool.Stop):
                self.tool.confirm("light")
            with patch("builtins.input", return_value="ADD light"):
                self.tool.confirm("light")
            for verb in ("REMOVE", "RESTORE", "FINISH"):
                with patch("builtins.input", return_value=verb + " full"), self.assertRaises(self.tool.Stop):
                    self.tool.remove_confirm(verb, "light")
                with patch("builtins.input", return_value=verb + " light"):
                    self.tool.remove_confirm(verb, "light")

    @unittest.skipUnless(shutil.which("mksquashfs") and shutil.which("unsquashfs"), "Linux squashfs-tools")
    def test_runtime_internal_links_and_no_overwrite(self):
        source = self.base / "source/bin"
        source.mkdir(parents=True)
        (source / "python").write_bytes(b"fixture, never executed")
        (source / "python3").symlink_to("python")
        runtime = self.media / "runtime/runtime.sfs"
        runtime.parent.mkdir()
        args = ["mksquashfs", source.parent, runtime, "-quiet", "-no-progress",
                "-noappend", "-processors", "1"]
        subprocess.run(args, check=True)
        self.signed("runtime/runtime.sfs.sha256", ["runtime.sfs"])
        with patch.object(os, "chown"):
            self.install("runtime")
        self.assertEqual(os.readlink(self.runtime / "bin/python3"), "python")
        self.assertFalse(list(self.models.iterdir()))
        with self.assertRaises(self.tool.Stop):
            self.install("runtime")
        (source / "bad").symlink_to("../../outside")
        subprocess.run(args, check=True)
        with self.assertRaises(self.tool.Stop):
            self.tool.runtime_layout(runtime)


if __name__ == "__main__":
    unittest.main(verbosity=2)
