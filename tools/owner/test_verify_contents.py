"""Only synthetic files and a fake gpgv process. No keys or real release media."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).absolute().parent
spec = importlib.util.spec_from_file_location("owner", HERE / "verify_contents.py")
owner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(owner)
FP = "AA" * 20


class OwnerFolder(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=HERE, prefix="release folder ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name in owner.BASE | owner.OPTIONAL | {"VM login.txt"}:
            self.put(name)
            if name in owner.SIGNED | owner.OPTIONAL:
                self.put(name + ".sig")
        self.put("Source/Nautical-source-abcdef0.tar")
        self.put("Source/Revision.txt")
        self.put("Details/Profiles.html")
        self.put("Details/Release notes/v1/full-LICENSE")
        self.put("Details/Release notes/v1/Light model.png")
        self.put("Details/Changes/0001-Local-fix.patch")
        self.images = {}
        for edition in ["desktop", "complete"]:
            name = f"nautical-0.1.0-{edition}-x86_64.iso"
            data = edition.encode()
            digest = hashlib.sha256(data).hexdigest()
            self.put(name, data)
            self.put(name + ".sig")
            self.put(name + ".sha256", f"{digest}  {name}\n".encode())
            self.images[name] = dict(edition=edition, filename=name, bytes=len(data), sha256=digest)
        self.release = dict(version="0.1.0", pkgrel=9, revision="abcdef0" + "0" * 33,
                            fingerprint=FP, images=list(self.images.values()))
        self.put("verified.json", json.dumps(self.release).encode())
        self.approved = {"verified.json": (self.root / "verified.json").read_bytes()}
        self.events = []
        real_read = owner.read

        def guarded(path, *args, **kwargs):
            self.assertNotEqual(path.name, "VM login.txt")
            self.events.append(path.relative_to(self.root).as_posix())
            return real_read(path, *args, **kwargs)

        self.enterContext(patch.object(owner, "read", guarded))
        self.enterContext(patch.object(owner, "verifier", return_value="fake-gpgv"))
        self.enterContext(patch.object(owner.subprocess, "run", side_effect=self.gpgv))
        self.manifest = self.root / owner.CONTENTS

    def put(self, name, data=b"fixture"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def gpgv(self, cmd, **kwargs):
        self.assertEqual(kwargs["cwd"], self.root)
        self.assertEqual(cmd[:3], ["fake-gpgv", "--keyring", "./nautical.gpg"])
        self.assertEqual(cmd[-1], "-")
        name = cmd[-2].removeprefix("./").removesuffix(".sig")
        self.events.append("gpgv " + name)
        valid = self.approved.get(name) == kwargs["input"]
        status = f"[GNUPG:] VALIDSIG {FP} 2026-01-01 0 0 4 0 1 10 00 {FP}\n".encode()
        return SimpleNamespace(returncode=int(not valid), stdout=status)

    def invoke(self, command, *args, success=True, signer=FP):
        argv = [command, "--folder", str(self.root), *args]
        if command == "verify" or "--use-verified" in args:
            argv += ["--fingerprint", signer]
        self.events.clear()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            result = owner.main(argv)
        self.assertEqual(result, 0 if success else 1, out.getvalue())
        return out.getvalue()

    def test_empty_launch_target(self):
        for name in ("Verify Release.cmd", "Nautical Tour.html"):
            self.put(name, b"")
            self.assertIn("empty", self.invoke("create", success=False))
            self.put(name)

    def test_detached_source_signature_is_bound_to_one_archive(self):
        wrong = self.put("Source/Nautical-source-1234567.tar.sig")
        self.assertIn("matching archive", self.invoke("create", success=False))
        wrong.unlink()
        right = self.put("Source/Nautical-source-abcdef0.tar.sig", b"")
        self.assertIn("matching archive", self.invoke("create", success=False))
        self.put("Source/Nautical-source-abcdef0.tar.sig")
        self.invoke("create")
        self.assertIn(right.name, self.manifest.read_text(encoding="ascii"))

    def prepare(self):
        self.invoke("create")
        self.approved[owner.CONTENTS] = self.manifest.read_bytes()
        self.put(owner.CONTENTS + ".sig")

    def test_deterministic_creation_without_opening_exclusions(self):
        self.invoke("create")
        original = self.manifest.read_bytes()
        rows = json.loads(original)["files"]
        names = [r["path"] for r in rows]
        self.assertEqual(names, sorted(self.events))
        self.assertIn("Details/Release notes/v1/full-LICENSE", names)
        self.assertFalse(owner.OMIT.intersection(names))
        self.invoke("create", success=False)
        self.assertEqual(self.manifest.read_bytes(), original)
        self.manifest.unlink()
        self.put("VM login.txt", b"changed excluded fixture")
        self.invoke("create", "--use-verified")
        self.assertNotIn("VM login.txt", self.events)
        self.assertIn("gpgv verified.json", self.events)
        self.assertTrue(self.images.keys().isdisjoint(self.events))
        self.assertEqual(self.manifest.read_bytes(), original)

    def test_hash_each_file_once_and_quick_omits_only_iso_payloads(self):
        self.prepare()
        names = [r["path"] for r in json.loads(self.manifest.read_bytes())["files"]]
        for quick in (False, True):
            log = self.invoke("verify", *(["--quick"] if quick else []))
            self.assertEqual(self.events[:2], [owner.CONTENTS, "gpgv Contents.json"])
            expected = [n for n in names if not (quick and n in self.images)]
            self.assertEqual(Counter(self.events[2:]), Counter(expected))
            self.assertEqual("Both ISO payloads are skipped" in log, quick)
        name = next(iter(self.images))
        self.put(name, b"X" * self.images[name]["bytes"])
        self.invoke("verify", "--quick")
        self.invoke("verify", success=False)
        self.put("Try Nautical.cmd", b"damaged")
        self.invoke("verify", "--quick", success=False)
        self.put("Try Nautical.cmd")
        self.put(name, b"wrong length")
        self.invoke("verify", "--quick", success=False)

    def test_changed_files_or_manifest_after_read_are_rejected(self):
        self.prepare()
        recorded = owner.read
        for target in ("Read Me.txt", owner.CONTENTS):
            def change(path, *args, **kwargs):
                data = recorded(path, *args, **kwargs)
                if path.name == target:
                    path.write_bytes(b"replaced after read")
                return data
            with self.subTest(target=target), patch.object(owner, "read", change):
                self.invoke("verify", "--quick", success=False)
            self.put(target, self.approved.get(target, b"fixture"))

    def test_multiple_signers_or_gpgv_failure_stop_before_hashes(self):
        self.prepare()
        valid = f"[GNUPG:] VALIDSIG {FP} 2026-01-01 0 0 4 0 1 10 00 {FP}\n".encode()
        for rc, status in [(1, valid), (0, valid * 2), (0, b""), (0, valid + b"x" * 16384)]:
            with patch.object(owner.subprocess, "run", return_value=SimpleNamespace(returncode=rc, stdout=status)):
                self.invoke("verify", success=False)
                self.assertEqual(self.events, ["Contents.json"])

    def test_never_hash_before_manifest_and_fingerprint_validation(self):
        self.prepare()
        self.invoke("verify", signer="BB" * 20, success=False)
        self.assertEqual(self.events, ["Contents.json", "gpgv Contents.json"])
        self.manifest.write_bytes(b"{}")
        self.invoke("verify", success=False)
        self.assertEqual(self.events, ["Contents.json", "gpgv Contents.json"])
        data = json.loads(self.approved[owner.CONTENTS])
        data["files"][0]["path"] = "../outside"
        bad = owner.encode(data["files"])
        self.approved[owner.CONTENTS] = bad
        self.manifest.write_bytes(bad)
        self.invoke("verify", success=False)
        self.assertEqual(self.events, ["Contents.json", "gpgv Contents.json"])

    def test_reuse_requires_authentication_correct_size_and_sidecar(self):
        self.invoke("create", "--use-verified", signer="BB" * 20, success=False)
        self.approved.clear()
        self.invoke("create", "--use-verified", success=False)
        self.approved["verified.json"] = (self.root / "verified.json").read_bytes()
        name = next(iter(self.images))
        self.put(name, b"wrong size")
        self.invoke("create", "--use-verified", success=False)
        self.put(name, b"desktop")
        self.put(name + ".sha256", b"malformed")
        self.invoke("create", "--use-verified", success=False)
        self.assertFalse(self.manifest.exists())

    def test_optional_workspace_launcher_pair_and_guide_are_covered(self):
        guide = "Details/Workspace/Practice Guide.md"
        launcher = "Details/Workspace/Practice Nautical.cmd"
        self.put(guide)
        self.assertIn(guide, owner.inventory(self.root, True)[0])
        self.put(launcher)
        self.invoke("create", success=False)
        self.put(launcher + ".sig", b"")
        self.invoke("create", success=False)
        self.put(launcher + ".sig")
        self.prepare()
        self.invoke("verify", "--quick")
        for name in (guide, launcher, launcher + ".sig"):
            self.assertIn(name, self.events)
        self.put(launcher, b"changed")
        self.invoke("verify", "--quick", success=False)

    def test_gpu_console_is_independent_and_signed_with_both_launchers(self):
        gpu = "Details/Workspace/GPU Console.cmd"
        practice = "Details/Workspace/Practice Nautical.cmd"
        self.put(gpu + ".sig")
        self.invoke("create", success=False)
        self.put(gpu, b"")
        self.invoke("create", success=False)
        self.put(gpu)
        files, _ = owner.inventory(self.root, True)
        self.assertIn(gpu, files)
        self.assertNotIn(practice, files)
        self.put(practice)
        self.invoke("create", success=False)
        self.put(practice + ".sig")
        (self.root / (gpu + ".sig")).unlink()
        self.invoke("create", success=False)
        self.put(gpu + ".sig")
        self.prepare()
        for mode in ((), ("--quick",)):
            self.invoke("verify", *mode)
            for path in (gpu, practice):
                self.assertEqual(self.events.count(path), 1)
                self.assertEqual(self.events.count(path + ".sig"), 1)
        self.put(gpu + ".sig", b"changed")
        self.invoke("verify", "--quick", success=False)

    def test_launch_menu_and_icon_are_authenticated(self):
        menu = "Details/Workspace/Launcher.py"
        icon = "Details/Workspace/Nautical.ico"
        self.put(menu)
        self.invoke("create", success=False)
        self.put(menu + ".sig")
        self.put(icon)
        self.invoke("create", success=False)
        self.put(icon + ".sig")
        self.prepare()
        self.invoke("verify", "--quick")
        for name in (menu, menu + ".sig", icon, icon + ".sig"):
            self.assertIn(name, self.events)
        self.put(menu, b"changed")
        self.invoke("verify", "--quick", success=False)

    def test_workspace_exception_requires_the_exact_path_and_pair(self):
        orphan = self.put("Details/Workspace/Practice Nautical.cmd.sig")
        self.invoke("create", success=False)
        orphan.unlink()
        for name in ("Details/Practice Nautical.cmd", "Details/Workspace/Another.cmd",
                     "Details/Workspace/LAUNCHER.py", "Details/Workspace/Other.ico",
                     "Details/GPU Console.cmd", "Details/Workspace/GPU Console.CMD",
                     "Details/Workspace/GPU Console Copy.cmd", "Details/Workspace/GPU Console.cmd.cmd",
                     "Details/Workspace/Practice Nautical.CMD", "Details/Workspace/Other/Practice Nautical.cmd"):
            with self.subTest(name=name):
                launcher = self.put(name)
                signature = self.put(name + ".sig")
                self.invoke("create", success=False)
                self.assertEqual(self.events, [])
                launcher.unlink()
                signature.unlink()

    def test_unexpected_private_missing_or_deep_files(self):
        for name in ("injected.exe", "Details/VM login.txt", "Details/private-key.asc",
                     "Details/LICENSE.exe", "Details/one/two/three/four/five/test.md", "Source/x.py"):
            with self.subTest(name=name):
                path = self.put(name)
                self.invoke("create", success=False)
                self.assertEqual(self.events, [])
                path.unlink()
                parent = path.parent
                while parent != self.root and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
        (self.root / "Start Here.html.sig").unlink()
        self.invoke("create", success=False)

    def test_links_and_reparse_points_rejected(self):
        original = Path.lstat
        for target in ("Contents.json", "nautical.gpg", "Details", "VM login.txt"):
            def fake(path):
                if path == self.root / target:
                    return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
                return original(path)
            with patch.object(Path, "lstat", fake), self.assertRaises(owner.Invalid):
                owner.stamp(self.root / target)
        with self.assertRaises(owner.Invalid):
            owner.root_path(self.root / ".." / self.root.name)
        with self.assertRaises(owner.Invalid):
            owner.root_path("//fixture/remote")
        if os.name == "posix":
            path = self.root / "Details/linked.txt"
            path.symlink_to(self.root / "VM login.txt")
            self.invoke("create", success=False)
            path.unlink()
            os.link(self.root / "VM login.txt", path)
            self.invoke("create", success=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
