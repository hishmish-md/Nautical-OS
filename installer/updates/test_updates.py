#!/usr/bin/python -ISB
"""Disposable signed release and local pacman fixtures. Never installs packages."""
import base64
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import importlib.machinery
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

PROGRAM = Path(__file__).resolve().with_name("nautical-update")
app = types.ModuleType("nautical_update")
sys.modules[app.__name__] = app
importlib.machinery.SourceFileLoader(app.__name__, str(PROGRAM)).exec_module(app)
OLD, NEW = "0.1.0-4", "0.1.0-5"
INSTALLED = ("nautical-identity", "nautical-keyring")
STOCK = ("filesystem", "pacman", "gnupg")


def archive(entries, mode):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode=mode) as tf:
        for name, data in entries:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tf.addfile(member, io.BytesIO(data))
    return out.getvalue()


class Signing:
    def __init__(self, home):
        self.home = home
        home.mkdir(mode=0o700)
        self.gpg("--passphrase", "", "--quick-generate-key", "Fixture <test@nautical.invalid>", "ed25519", "sign", "1d")
        fingerprint = self.gpg("--with-colons", "--list-keys").split(b"fpr:::::::::")[1].split(b":")[0]
        self.keys = {"nautical.gpg": self.gpg("--export"), "nautical-trusted": fingerprint + b":4:\n",
                     "nautical-revoked": b""}

    def gpg(self, *args, data=b""):
        result = subprocess.run(["/usr/bin/gpg", "--homedir", str(self.home), "--batch", "--yes",
                                 "--pinentry-mode", "loopback", *args], input=data,
                                capture_output=True, check=True, timeout=30)
        return result.stdout

    def sign(self, data):
        return self.gpg("--detach-sign", "--output", "-", data=data)

    def package(self, folder, name, version):
        deps = {"nautical-identity": ("filesystem", "nautical-keyring"),
                "nautical-keyring": ("pacman", "gnupg")}.get(name, ())
        if name == "nautical-identity":
            files = {"etc/pacman.d/nautical.conf": app.REPO_CONF,
                     "usr/share/nautical/profile.json": json.dumps({"arch": "x86_64", "packages": INSTALLED}).encode()}
        elif name == "nautical-keyring":
            files = {"usr/share/pacman/keyrings/" + k: v for k, v in self.keys.items()}
        else:
            files = {"usr/share/fixture/live": b"excluded"}
        size = sum(map(len, files.values()))
        directory = name + "-" + version
        filename = directory + "-x86_64.pkg.tar.zst"
        info = (f"pkgname = {name}\npkgbase = {name}\npkgver = {version}\narch = x86_64\nsize = {size}\n" +
                "pkgdesc = Disposable fixture\nbuilddate = 1700000000\n" + "".join(f"depend = {d}\n" for d in deps))
        package = archive([(".PKGINFO", info.encode()), *files.items()], "w:zst")
        signature = self.sign(package)
        (folder / filename).write_bytes(package)
        (folder / (filename + ".sig")).write_bytes(signature)
        fields = dict(NAME=name, BASE=name, VERSION=version, ARCH="x86_64", FILENAME=filename,
                      CSIZE=len(package), ISIZE=size, PGPSIG=base64.b64encode(signature).decode(),
                      SHA256SUM=app.digest(package))
        if deps:
            fields["DEPENDS"] = "\n".join(deps)
        desc = "".join(f"%{key}%\n{value}\n\n" for key, value in fields.items()).encode()
        listing = ("%FILES%\n" + "\n".join(files) + "\n\n").encode()
        return [(directory + "/desc", desc), (directory + "/files", listing)]

    def database(self, folder, entries, aliases=True):
        for kind in (app.DB, app.FILES):
            raw = archive([x for x in entries if kind == app.FILES or x[0].endswith("/desc")], "w:gz")
            (folder / kind).write_bytes(raw)
            (folder / (kind + ".sig")).write_bytes(self.sign(raw))
        if aliases:
            for alias, target in app.ALIASES.items():
                (folder / alias).symlink_to(target)

    def release(self, path, version, cache=None):
        repo = path / "nautical/repo"
        repo.mkdir(parents=True)
        entries = [line for name in INSTALLED for line in self.package(repo, name, version)]
        subset = path / "nautical/x86_64"
        subset.mkdir()
        self.database(subset, entries, aliases=False)
        if cache:
            # Reuse the exact signed package bytes. Re-signing an identical
            # release at a different time would falsely require a cache update.
            shutil.copytree(repo, cache)
            shutil.copytree(subset, cache, dirs_exist_ok=True)
            for alias, target in app.ALIASES.items():
                (cache / alias).symlink_to(target)
        entries.extend(self.package(repo, app.LIVE_ONLY, version))
        self.database(repo, entries)


class RootTests(unittest.TestCase):
    def test_updates_require_the_writable_installed_root(self):
        target = "27 1 0:63 /@ / rw,noatime shared:1 - btrfs /dev/mapper/luks-test rw,subvol=/@\n"
        home = "38 27 0:63 /@home /home rw - btrfs /dev/mapper/luks-test rw,subvol=/@home\n"
        app.require_installed_root(target + home)
        app.require_installed_root(target.replace("/dev/mapper/luks-test", "/dev/vda3"))
        overlay = "62 1 0:92 / / rw - overlay overlay rw,upperdir=/run/systemd/overlay-sysroot/upper\n"
        for bad in (home, overlay, target + overlay, target.replace(" / rw", " / ro"),
                    target.replace("/@ ", "/@rescue-5 "), target.replace("/@ ", "/@/.snapshots/1/snapshot ")):
            with self.subTest(record=bad), self.assertRaisesRegex(app.Stop, "snapshot"):
                app.require_installed_root(bad)


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() == 0:
            raise RuntimeError("Run the fixtures as an ordinary user.")
        cls.tmp = tempfile.TemporaryDirectory(prefix="nt-update-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.base = Path(cls.tmp.name).resolve()
        cls.signer = Signing(cls.base / "keys")
        cls.addClassCleanup(subprocess.run, ["gpgconf", "--homedir", str(cls.signer.home),
                                             "--kill", "gpg-agent"], check=False)
        cls.signer.release(cls.base / "older", OLD, cache=cls.base / "old")
        cls.signer.release(cls.base / "release", NEW)

    def setUp(self):
        t = tempfile.TemporaryDirectory(dir=self.base)
        self.addCleanup(t.cleanup)
        self.path = Path(t.name)
        self.iso = self.path / "iso"
        shutil.copytree(self.base / "release", self.iso, symlinks=True)
        self.repo = self.iso / "nautical/repo"
        self.subset = self.iso / "nautical/x86_64"
        self.root = self.path / "root"
        self.db = self.root / "db"
        self.cache = self.root / "repo"
        self.work = self.root / ".staged"
        self.stage = self.work / "repo"
        self.stage.mkdir(parents=True)
        shutil.copytree(self.base / "old", self.cache, symlinks=True)
        (self.db / "local").mkdir(parents=True)
        (self.db / "local/ALPM_DB_VERSION").write_text("9\n")
        for name in STOCK:
            self.add_installed(name, "1.0-1")
        for name in INSTALLED:
            self.add_installed(name, OLD)
        config = (app.OPTIONS + f"RootDir = {self.root}\nDBPath = {self.db}\n"
                  f"GPGDir = {self.signer.home}\nLogFile = {self.root}/pacman.log\n")
        self.context = ExitStack()
        self.addCleanup(self.context.close)
        for name, val in dict(ROOT=self.root, CACHE=self.cache, SYSTEM_UID=os.geteuid(), LOCK=self.db / "db.lck",
                              OPTIONS=config, keys=lambda: self.signer.keys, check_iso=lambda fd, path: None,
                              protected=lambda *a, **k: None, check_policy=lambda names: None).items():
            self.context.enter_context(patch.object(app, name, val))
        self.install = self.context.enter_context(patch.object(app, "run_transaction",
                                                               side_effect=AssertionError("real upgrade blocked")))

    def add_installed(self, name, version):
        d = self.db / "local" / (name + "-" + version)
        d.mkdir()
        (d / "desc").write_text(f"%NAME%\n{name}\n\n%VERSION%\n{version}\n\n%ARCH%\nx86_64\n\n")
        (d / "files").write_text("%FILES%\n\n")

    def simulate_upgrade(self, args):
        self.assertEqual(args[:6], ["/usr/bin/pacman", "--config", str(self.work / "pacman.conf"),
                                    "-U", "--confirm", "--"])
        self.assertEqual(args[6:], [str(self.stage / f"{name}-{NEW}-x86_64.pkg.tar.zst") for name in INSTALLED])
        self.guard(INSTALLED, True)
        self.guard((*INSTALLED, "other"), False)
        self.guard(INSTALLED[:1], False)
        self.set_new()
        self.guard(INSTALLED, False)

    def set_new(self):
        for name in INSTALLED:
            path = self.db / "local" / (name + "-" + OLD)
            path.rename(self.root / ("previous-" + name))
            self.add_installed(name, NEW)

    def guard(self, names, success):
        result = subprocess.run([sys.executable, "-ISB", self.work / "guard.py"],
                                input="".join(n + "\n" for n in names), capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr[:200])

    def test_verified_preflight_and_atomic_exchange(self):
        plan = app.build_plan(self.iso)
        self.assertEqual(plan.updates, dict.fromkeys(INSTALLED, NEW))
        self.assertNotIn(app.LIVE_ONLY, plan.packages)
        old_inode, new_inode = self.cache.stat().st_ino, self.stage.stat().st_ino
        self.install.side_effect = self.simulate_upgrade
        app.commit(self.iso, plan, self.stage, self.work)
        self.install.assert_called_once()
        self.assertEqual((self.cache.stat().st_ino, self.stage.stat().st_ino), (new_inode, old_inode))
        self.assertEqual(app.cache_state(self.stage, plan.trust), plan.old)
        same = app.build_plan(self.iso)
        self.assertFalse(same.refresh or same.updates)
        with self.assertRaisesRegex(app.Stop, "older"):
            app.build_plan(self.base / "older")

    def test_cache_only_retry_after_package_success(self):
        self.set_new()
        plan = app.build_plan(self.iso)
        self.assertTrue(plan.refresh)
        self.assertFalse(plan.updates)
        app.commit(self.iso, plan, self.stage, self.work)
        self.install.assert_not_called()

    def test_guard_against_stale_snapshot(self):
        plan = app.build_plan(self.iso)
        self.add_installed("stock-new", "2.1-1")
        with self.assertRaisesRegex(app.Stop, "changed"):
            app.commit(self.iso, plan, self.stage, self.work)
        self.install.assert_not_called()

    def test_failure_preserves_source_and_cache(self):
        plan = app.build_plan(self.iso)
        self.install.side_effect = app.Stop("simulated cancellation")
        with self.assertRaisesRegex(app.Stop, "cancellation"):
            app.commit(self.iso, plan, self.stage, self.work)
        self.assertEqual(app.cache_state(self.cache, plan.trust), plan.old)
        self.assertEqual(app.build_plan(self.iso), plan)

    def test_postcondition_before_exchange(self):
        plan = app.build_plan(self.iso)
        self.install.side_effect = lambda args: None
        with self.assertRaisesRegex(app.Stop, "postcondition"):
            app.commit(self.iso, plan, self.stage, self.work)
        self.assertEqual(app.cache_state(self.cache, plan.trust), plan.old)

    def test_no_noninteractive_install(self):
        with self.assertRaisesRegex(app.Stop, "interactive"):
            app.apply(self.iso, None)
        self.install.assert_not_called()

    def test_typed_plan_must_match_before_any_staging(self):
        plan = app.build_plan(self.iso)
        initial = set(self.root.iterdir())
        with patch.object(app.os, "geteuid", return_value=0), patch.object(app, "free_space"), \
                patch.object(app.sys.stdin, "isatty", return_value=True), \
                patch.object(app.sys.stdout, "isatty", return_value=True), \
                patch("builtins.input", return_value="UPDATE wrong"), \
                self.assertRaisesRegex(app.Stop, "Cancelled"):
            app.apply(self.iso, plan)
        self.assertEqual(initial, set(self.root.iterdir()))
        self.install.assert_not_called()

    def test_refuse_different_pacman_transaction(self):
        plan = app.build_plan(self.iso)
        with patch.object(app, "command", return_value=b"nautical-identity 0.1.0-5\nother 1-1\n"), \
                self.assertRaisesRegex(app.Stop, "different transaction"):
            app.pacman_transaction(self.work, self.stage, plan)
        self.install.assert_not_called()

    def test_no_network_namespace_fallback(self):
        with patch.object(app.os, "unshare", side_effect=PermissionError) as isolate, \
                self.assertRaisesRegex(app.Stop, "network namespaces"):
            app.isolate_network()
        isolate.assert_called_once_with(os.CLONE_NEWNET)
        self.install.assert_not_called()

    def test_cache_exchange_failure_preserves_both_repositories(self):
        plan = app.build_plan(self.iso)
        self.install.side_effect = self.simulate_upgrade
        with patch.object(app, "exchange", side_effect=OSError("unsupported")), self.assertRaises(OSError):
            app.commit(self.iso, plan, self.stage, self.work)
        self.assertEqual(app.cache_state(self.cache, plan.trust), plan.old)
        self.assertEqual(app.cache_state(self.stage, plan.trust), (plan.packages, plan.raw))
        self.assertFalse(app.build_plan(self.iso).updates)

    def test_read_only_status_and_legacy_media(self):
        for name in app.ALIASES.values():
            (self.subset / name).unlink()
        with redirect_stdout(io.StringIO()) as output:
            app.status(self.iso)
        self.assertIn("older ISO", output.getvalue())
        with self.assertRaisesRegex(app.Stop, "Incomplete"):
            app.build_plan(self.iso)
        self.install.assert_not_called()

    def json_cli(self, action, *args, code=0):
        with patch.object(sys, "argv", ["nautical-update", action, "--json", *map(str, args)]), \
                redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            if code:
                with self.assertRaises(SystemExit) as result:
                    app.main()
                self.assertEqual(result.exception.code, code)
            else:
                app.main()
        self.install.assert_not_called()
        if code == 2:
            self.assertIn("--json", stderr.getvalue())
            self.assertFalse(stdout.getvalue())
            return
        self.assertFalse(stderr.getvalue())
        doc = json.loads(stdout.getvalue())
        self.assertEqual(doc["schema"], "nautical-update-v1")
        self.assertEqual(doc["action"], action)
        return doc

    def test_json_unverified_mount_candidates_are_never_opened(self):
        record = r"20 10 11:0 / /mnt/z\040iso ro,noexec - iso9660 /dev/sr0 ro"
        rows = [record, record.replace("20 ", "21 "), record.replace(r"z\040iso", "a"),
                record.replace("ro,noexec", "rw,noexec"), record.replace("iso9660", "ext4"),
                record.replace("/mnt/", "/proc/"), record.replace(r"\040", r"\012"),
                record.replace(" / ", " /sub "), record.replace("/mnt/", "/mnt/../")]
        with patch.object(Path, "read_text", return_value="\n".join(rows)) as reader, \
                patch.object(app, "media", side_effect=AssertionError("unrequested mount access")):
            report = self.json_cli("status")
        reader.assert_called_once()
        self.assertEqual(report["mounts"], ["/mnt/a", "/mnt/z iso"])
        self.assertEqual(report["installed"], dict.fromkeys(INSTALLED, OLD))
        self.assertNotIn("signer", report)

    def test_json_status_with_and_without_subset(self):
        with patch.object(app, "mounted_candidates", return_value=[]):
            doc = self.json_cli("status", "--media", self.iso)
            self.assertEqual(doc["available"], dict.fromkeys(INSTALLED, NEW))
            for name in app.ALIASES.values():
                (self.subset / name).unlink()
            doc = self.json_cli("status", "--media", self.iso)
            self.assertIsNone(doc["available"])
            self.assertIn("older ISO", doc["notice"])

    def test_json_verified_preview_and_current(self):
        for path, change in ((self.iso, True), (self.base / "older", False)):
            report = self.json_cli("preview", "--media", path)
            self.assertEqual(report["installed"], dict.fromkeys(INSTALLED, OLD))
            self.assertEqual(report["updates"], dict.fromkeys(INSTALLED, NEW) if change else {})
            self.assertIs(report["refresh"], change)
            self.assertRegex(report["plan"], "^[0-9a-f]{12}$")
            self.assertEqual(report["signer"], self.signer.keys["nautical-trusted"][:40].decode())
            self.assertEqual(report["stage_bytes"] > 0, change)

    def test_json_preview_failure_and_no_apply(self):
        (self.subset / app.DB).write_bytes(b"modified")
        report = self.json_cli("preview", "--media", self.iso, code=1)
        self.assertEqual(set(report), {"schema", "action", "error"})
        self.assertIn("Signature verification failed", report["error"])
        report = self.json_cli("preview", "--media", self.iso / "missing", code=1)
        self.assertNotIn(str(self.iso), report["error"])
        self.json_cli("apply", "--media", self.iso, code=2)

    def test_unsupported_local_components_and_lock(self):
        for name in (app.LIVE_ONLY, "nautical-guard", "nautical-surprise"):
            with patch.object(app, "query", return_value=[n + " " + OLD for n in (*INSTALLED, name)]):
                self.assertRaises(app.Stop, app.installed)
        app.LOCK.touch()
        self.assertRaises(app.Stop, app.installed)

    def test_package_and_database_tampering(self):
        pkg = next(self.repo.glob("nautical-keyring*.zst"))
        for file in (self.repo / app.DB, self.subset / app.DB, self.subset / (app.FILES + ".sig"),
                     pkg, pkg.with_name(pkg.name + ".sig"), self.cache / app.DB):
            with self.subTest(name=file.name):
                previous = file.read_bytes()
                file.write_bytes(previous[:-1] + bytes([previous[-1] ^ 1]))
                with self.assertRaises(app.Stop):
                    app.build_plan(self.iso)
                file.write_bytes(previous)
        self.install.assert_not_called()

    def test_mount_and_alias_rejection(self):
        line = r"20 10 11:0 / /mnt/test\040iso ro,noexec - iso9660 /dev/sr0 ro"
        self.assertTrue(app.iso_mount(line, "20", "/mnt/test iso"))
        for bad in (line.replace("ro", "rw"), line.replace("iso9660", "ext4"), line.replace(" / ", " /sub ")):
            self.assertFalse(app.iso_mount(bad, "20", "/mnt/test iso"))
        link = self.path / "redirect"
        link.symlink_to(self.iso)
        self.assertRaises(OSError, app.build_plan, link)
        alias = self.repo / "nautical.db"
        alias.unlink()
        alias.symlink_to("../x86_64/" + app.DB)
        self.assertRaises(app.Stop, app.build_plan, self.iso)

    def test_canonical_symlink_and_hardlink_rejection(self):
        source = self.subset / app.DB
        target = self.path / "external"
        source.rename(target)
        source.symlink_to(target)
        self.assertRaises(app.Stop, app.build_plan, self.iso)
        source.unlink()
        source.hardlink_to(target)
        self.assertRaises(app.Stop, app.build_plan, self.iso)

    def test_space_check_stops_before_stage(self):
        plan = app.build_plan(self.iso)
        full = types.SimpleNamespace(f_flag=0, f_bavail=32, f_frsize=4096)
        with patch.object(app.os, "statvfs", return_value=full), self.assertRaisesRegex(app.Stop, "MiB"):
            app.free_space(plan)
        self.install.assert_not_called()

    def test_ownership_and_unexpected_files(self):
        (self.cache / app.DB).chmod(0o666)
        self.assertRaises(app.Stop, app.build_plan, self.iso)
        (self.cache / app.DB).chmod(0o644)
        (self.cache / "operator-note").write_bytes(b"preserve")
        self.assertRaises(app.Stop, app.build_plan, self.iso)
        self.assertEqual((self.cache / "operator-note").read_bytes(), b"preserve")

    def test_signed_index_invalid_metadata(self):
        with tarfile.open(self.subset / app.DB) as tf:
            entry = next(iter(tf))
            data = tf.extractfile(entry).read()
        for replacement in (b"any", b"../x86_64", b"arm64"):
            self.assertRaises(app.Stop, app.description, data.replace(b"x86_64", replacement),
                              entry.name.split("/")[0], False)
        self.assertRaises(app.Stop, app.description, data + b"%CONFLICTS%\npacman\n\n",
                          entry.name.split("/")[0], False)
        self.assertRaises(app.Stop, app.description, data.replace(b"nautical-identity", b"nautical-unknown"),
                          "nautical-unknown-" + NEW, False)

    def test_missing_dependency_and_profile(self):
        (self.db / "local/filesystem-1.0-1").rename(self.root / "gone")
        with self.assertRaisesRegex(app.Stop, "dependency"):
            app.build_plan(self.iso)
        self.add_installed("filesystem", "1.0-1")
        self.add_installed("nautical-handbook", OLD)
        self.assertRaises(app.Stop, app.build_plan, self.iso)

    def test_reject_wrong_key_and_duplicate_signature(self):
        data = (self.repo / app.DB).read_bytes()
        sig = (self.repo / (app.DB + ".sig")).read_bytes()
        for wrong, key in [(sig * 2, self.signer.keys),
                           (sig, self.signer.keys | {"nautical-trusted": b"F" * 40 + b":4:\n"})]:
            with self.assertRaises(app.Stop), app.verified(data, wrong, key):
                pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
