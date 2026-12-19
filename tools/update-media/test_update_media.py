#!/usr/bin/python -ISB
"""Pure Python offline synthetic tests for nautical-update-media."""
import base64
import hashlib
import hmac
import importlib.machinery
import io
import json
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

PROGRAM = Path(__file__).resolve().with_name("nautical-update-media")
mod = types.ModuleType("nautical_update_media")
sys.modules[mod.__name__] = mod
importlib.machinery.SourceFileLoader(mod.__name__, str(PROGRAM)).exec_module(mod)

FPR = "A1B2C3D4E5F60718293A4B5C6D7E8F9012345678"
OTHER_FPR = "0123456789ABCDEF0123456789ABCDEF01234567"
VERSION = "0.1.0"
PKGREL = 5
RELVER = f"{VERSION}-{PKGREL}"
INSTALLED = ("nautical-desktop", "nautical-identity", "nautical-keyring")
REV = "a" * 40
HAS_ZST = sys.version_info >= (3, 14)


def make_tar(entries, mode):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, data in entries:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.uid = ti.gid = 0
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class SyntheticSigner:
    """Deterministic offline binary detached signature model for unit tests."""

    def __init__(self, fpr=FPR):
        self.fpr = fpr
        self.key_bytes = b"\x99\x00\x20" + fpr.encode("ascii")

    def sign(self, data):
        mac = hmac.new(self.key_bytes, data, hashlib.sha256).digest()
        return b"\x89\x00" + self.fpr.encode("ascii") + mac

    def verify_cmd(self, argv):
        # Expected: ["/usr/bin/gpgv", "--keyring", key, "--status-fd=1", "--weak-digest", "SHA1", "--", sig, data]
        key = Path(argv[2]).read_bytes()
        sig = Path(argv[7]).read_bytes()
        data = Path(argv[8]).read_bytes()
        if not sig.startswith(b"\x89\x00") or len(sig) != 2 + 40 + 32:
            raise mod.Stop("Signature verification failed.")
        sig_fpr = sig[2:42].decode("ascii", errors="replace")
        expected = hmac.new(key, data, hashlib.sha256).digest()
        if key != b"\x99\x00\x20" + sig_fpr.encode("ascii") or not hmac.compare_digest(sig[42:], expected):
            raise mod.Stop("Signature verification failed.")
        return f"[GNUPG:] VALIDSIG {sig_fpr} 2026-01-01 1767225600 0 4 0 22 8 00 {sig_fpr}\n".encode()


class FakeXorriso:
    """In-process tar-backed ISO9660 pack/extract stand-in for offline tests."""

    def __init__(self, tamper=None):
        self.tamper = tamper
        self.calls = []

    def run(self, argv, reason):
        self.calls.append(argv)
        if argv[0] == "/usr/bin/gpgv":
            raise AssertionError("gpgv should be routed to signer")
        if argv[:3] == ["/usr/bin/xorriso", "-as", "mkisofs"]:
            out_iso = Path(argv[argv.index("-o") + 1])
            src_dir = Path(argv[-1])
            with tarfile.open(out_iso, "w") as tf:
                for p in sorted(src_dir.rglob("*")):
                    if p.is_file():
                        tf.add(p, arcname=p.relative_to(src_dir).as_posix())
            return b""
        if argv[:3] == ["/usr/bin/xorriso", "-osirrox", "on"]:
            in_iso = Path(argv[argv.index("-indev") + 1])
            dst_dir = Path(argv[-1])
            with tarfile.open(in_iso, "r") as tf:
                tf.extractall(dst_dir, filter="data")
            if self.tamper:
                self.tamper(dst_dir)
            return b""
        raise mod.Stop(f"Unexpected command: {argv}")


def build_pkg(signer, name, version, installed=INSTALLED, bad_profile=False, bad_trust=False):
    deps = {"nautical-identity": ("filesystem", "nautical-keyring"),
            "nautical-keyring": ("pacman", "gnupg")}.get(name, ())
    if name == "nautical-identity":
        prof_pkgs = list(installed[:-1]) if bad_profile else list(installed)
        files = {
            "etc/pacman.d/nautical.conf": mod.REPO_CONF,
            "usr/share/nautical/profile.json": json.dumps({"arch": "x86_64", "packages": prof_pkgs}).encode(),
        }
    elif name == "nautical-keyring":
        trust_fpr = OTHER_FPR if bad_trust else signer.fpr
        files = {
            "usr/share/pacman/keyrings/nautical.gpg": signer.key_bytes,
            "usr/share/pacman/keyrings/nautical-trusted": f"{trust_fpr}:4:\n".encode("ascii"),
            "usr/share/pacman/keyrings/nautical-revoked": b"",
        }
    elif name == mod.LIVE_ONLY:
        files = {"usr/lib/calamares/nautical-disk-guard": b"dedicated-disk-v3\n"}
    else:
        files = {"usr/share/nautical/desktop.txt": b"desktop-payload\n"}

    unpacked = sum(len(v) for v in files.values())
    directory = f"{name}-{version}"
    filename = f"{directory}-x86_64.pkg.tar.zst"
    info = (f"pkgname = {name}\npkgbase = {name}\npkgver = {version}\narch = x86_64\n"
            f"size = {unpacked}\npkgdesc = Synthetic\nbuilddate = 1700000000\n"
            + "".join(f"depend = {d}\n" for d in deps))
    mode = "w:zst" if HAS_ZST else "w:gz"
    pkg_bytes = make_tar([(".PKGINFO", info.encode()), *sorted(files.items())], mode)
    sig_bytes = signer.sign(pkg_bytes)
    fields = dict(NAME=name, BASE=name, VERSION=version, ARCH="x86_64", FILENAME=filename,
                  CSIZE=len(pkg_bytes), ISIZE=unpacked,
                  PGPSIG=base64.b64encode(sig_bytes).decode("ascii"),
                  SHA256SUM=mod.sha256_hex(pkg_bytes))
    if deps:
        fields["DEPENDS"] = "\n".join(deps)
    desc = "".join(f"%{k}%\n{v}\n\n" for k, v in fields.items()).encode()
    listing = ("%FILES%\n" + "\n".join(sorted(files)) + "\n\n").encode()
    return filename, pkg_bytes, sig_bytes, [(f"{directory}/desc", desc), (f"{directory}/files", listing)]


def write_db(signer, folder, entries):
    for kind in (mod.DB, mod.FILES):
        raw = make_tar([e for e in entries if kind == mod.FILES or e[0].endswith("/desc")], "w:gz")
        (folder / kind).write_bytes(raw)
        (folder / (kind + ".sig")).write_bytes(signer.sign(raw))


def make_work(root, signer, *, version=VERSION, pkgrel=PKGREL, include_live=True,
              bad_profile=False, bad_trust=False, receipt_override=None):
    work = root / "work"
    repo = work / "repo"
    sub = work / "payload" / "nautical" / "x86_64"
    out = work / "out"
    keyring = work / "keyring"
    for d in (repo, sub, out, keyring, work / "payload" / "nautical" / "models", work / "private" / "signing"):
        d.mkdir(parents=True)
    (keyring / "nautical.gpg").write_bytes(signer.key_bytes)
    # Decoy non-carrier files that must never leak into the ISO
    (sub / "target.sfs").write_bytes(b"squashfs-decoy")
    (sub / "profile.json").write_bytes(b'{"arch":"x86_64"}')
    (sub / "packages.txt").write_bytes(b"nautical-identity 0.1.0-5\n")
    (work / "payload" / "nautical" / "models" / "full.gguf").write_bytes(b"model-decoy")
    (work / "private" / "signing" / "secret.key").write_bytes(b"private-decoy")

    sub_entries = []
    for name in INSTALLED:
        fn, data, sig, entries = build_pkg(signer, name, f"{version}-{pkgrel}",
                                           bad_profile=bad_profile, bad_trust=bad_trust)
        (repo / fn).write_bytes(data)
        (repo / (fn + ".sig")).write_bytes(sig)
        sub_entries.extend(entries)
    write_db(signer, sub, sub_entries)

    full_entries = list(sub_entries)
    if include_live:
        # Calamares intentionally uses an earlier pkgrel to verify reused NAUTICAL_CALAMARES works.
        fn, data, sig, entries = build_pkg(signer, mod.LIVE_ONLY, f"{version}-4")
        (repo / fn).write_bytes(data)
        (repo / (fn + ".sig")).write_bytes(sig)
        full_entries.extend(entries)
    write_db(signer, repo, full_entries)

    receipt = {
        "version": version,
        "pkgrel": pkgrel,
        "revision": REV,
        "fingerprint": signer.fpr,
        "images": [
            {"edition": "desktop", "filename": f"nautical-{version}-desktop-x86_64.iso",
             "bytes": 123456, "sha256": "0" * 64},
            {"edition": "complete", "filename": f"nautical-{version}-complete-x86_64.iso",
             "bytes": 987654, "sha256": "1" * 64},
        ],
    }
    if receipt_override:
        receipt.update(receipt_override)
    rdata = json.dumps(receipt).encode()
    (out / "verified.json").write_bytes(rdata)
    (out / "verified.json.sig").write_bytes(signer.sign(rdata))
    return work


class UpdateMediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="nt-media-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.signer = SyntheticSigner(FPR)
        self.out_dir = self.root / "publish"
        self.out_dir.mkdir()
        self.output = self.out_dir / f"nautical-{RELVER}-update-x86_64.iso"

    def run_builder(self, work, output=None, fpr=FPR, tamper=None):
        xorriso = FakeXorriso(tamper=tamper)

        def fake_cmd(argv, reason):
            if argv[0] == "/usr/bin/gpgv":
                return self.signer.verify_cmd(argv)
            return xorriso.run(argv, reason)

        patches = [patch.object(mod, "run_cmd", side_effect=fake_cmd)]
        if not HAS_ZST:
            # Allow offline tests to run on <3.14 hosts by substituting gz for zst in test-only mode.
            real_open = tarfile.open

            def compat_open(*a, **kw):
                if kw.get("mode") == "r:zst":
                    kw["mode"] = "r:gz"
                return real_open(*a, **kw)

            patches.append(patch.object(mod.sys, "version_info", (3, 14, 0)))
            patches.append(patch.object(mod.tarfile, "open", side_effect=compat_open))
        with patches[0]:
            if len(patches) == 1:
                return mod.build_carrier(work, output or self.output, fpr), xorriso
            with patches[1], patches[2]:
                return mod.build_carrier(work, output or self.output, fpr), xorriso

    def test_valid_build_and_strict_iso_inventory(self):
        work = make_work(self.root, self.signer)
        before_work = sorted(p.relative_to(work).as_posix() for p in work.rglob("*"))
        res, xorriso = self.run_builder(work)
        self.assertEqual(res[:3], (RELVER, 3, 4))
        self.assertTrue(self.output.is_file())
        self.assertEqual(sorted(p.relative_to(work).as_posix() for p in work.rglob("*")), before_work)
        # Inspect resulting ISO contents
        with tarfile.open(self.output, "r") as tf:
            names = set(tf.getnames())
        expected = {
            "nautical/x86_64/nautical.db.tar.gz",
            "nautical/x86_64/nautical.db.tar.gz.sig",
            "nautical/x86_64/nautical.files.tar.gz",
            "nautical/x86_64/nautical.files.tar.gz.sig",
            "nautical/repo/nautical.db.tar.gz",
            "nautical/repo/nautical.db.tar.gz.sig",
            "nautical/repo/nautical.files.tar.gz",
            "nautical/repo/nautical.files.tar.gz.sig",
        }
        for name in INSTALLED:
            fn = f"{name}-{RELVER}-x86_64.pkg.tar.zst"
            expected.update({f"nautical/repo/{fn}", f"nautical/repo/{fn}.sig"})
        cal = f"nautical-calamares-{VERSION}-4-x86_64.pkg.tar.zst"
        expected.update({f"nautical/repo/{cal}", f"nautical/repo/{cal}.sig"})
        self.assertEqual(names, expected)
        # Verify xorriso invoked with -as mkisofs -R
        self.assertEqual(xorriso.calls[0][:4], ["/usr/bin/xorriso", "-as", "mkisofs", "-R"])

    def test_hardlinked_inputs_from_cp_al_allowed(self):
        work = make_work(self.root, self.signer)
        hard_dir = self.root / "image-staging"
        hard_dir.mkdir()
        for src in list((work / "repo").iterdir()) + [work / "payload/nautical/x86_64/nautical.db.tar.gz"]:
            os.link(src, hard_dir / (src.parent.name + "-" + src.name))
        self.assertGreaterEqual((work / "repo/nautical.db.tar.gz").lstat().st_nlink, 2)
        res, _ = self.run_builder(work)
        self.assertEqual(res[0], RELVER)

    def test_reject_overwrite_existing_output(self):
        work = make_work(self.root, self.signer)
        self.output.write_bytes(b"existing-iso")
        with self.assertRaisesRegex(mod.Stop, "overwrite"):
            self.run_builder(work)
        self.assertEqual(self.output.read_bytes(), b"existing-iso")

    def test_reject_output_inside_work(self):
        work = make_work(self.root, self.signer)
        with self.assertRaisesRegex(mod.Stop, "inside WORK"):
            self.run_builder(work, output=work / "out" / "bad.iso")

    def test_reject_invalid_fingerprint_format(self):
        work = make_work(self.root, self.signer)
        with self.assertRaisesRegex(mod.Stop, "fingerprint"):
            self.run_builder(work, fpr=FPR.lower())

    def test_reject_wrong_trusted_fingerprint(self):
        work = make_work(self.root, self.signer)
        with self.assertRaisesRegex(mod.Stop, "fingerprint"):
            self.run_builder(work, fpr=OTHER_FPR)

    def test_reject_tampered_receipt_sig(self):
        work = make_work(self.root, self.signer)
        sig = work / "out" / "verified.json.sig"
        raw = bytearray(sig.read_bytes())
        raw[-1] ^= 0xFF
        sig.write_bytes(bytes(raw))
        with self.assertRaisesRegex(mod.Stop, "Signature"):
            self.run_builder(work)

    def test_reject_ascii_armored_signature(self):
        work = make_work(self.root, self.signer)
        (work / "out" / "verified.json.sig").write_bytes(b"-----BEGIN PGP SIGNATURE-----\n")
        with self.assertRaisesRegex(mod.Stop, "binary detached"):
            self.run_builder(work)

    def test_reject_receipt_pkgrel_mismatch(self):
        work = make_work(self.root, self.signer, receipt_override={"pkgrel": 6})
        with self.assertRaisesRegex(mod.Stop, "disagree"):
            self.run_builder(work)

    def test_reject_malformed_receipt_bool_pkgrel(self):
        work = make_work(self.root, self.signer, receipt_override={"pkgrel": True})
        with self.assertRaisesRegex(mod.Stop, "Invalid version or pkgrel"):
            self.run_builder(work)

    def test_reject_unpinned_source(self):
        work = make_work(self.root, self.signer, receipt_override={"revision": "unversioned"})
        with self.assertRaisesRegex(mod.Stop, "Invalid revision"):
            self.run_builder(work)

    def test_reject_duplicate_image(self):
        image = {"edition": "desktop", "filename": "nautical-0.1.0-desktop-x86_64.iso",
                 "bytes": 123456, "sha256": "0" * 64}
        work = make_work(self.root, self.signer, receipt_override={"images": [image, image]})
        with self.assertRaisesRegex(mod.Stop, "Duplicate image edition"):
            self.run_builder(work)

    def test_reject_extra_arbitrary_archive_in_repo(self):
        work = make_work(self.root, self.signer)
        (work / "repo" / "arbitrary.tar.gz").write_bytes(b"not-allowed")
        with self.assertRaisesRegex(mod.Stop, "Missing or extra"):
            self.run_builder(work)

    def test_reject_missing_package_signature(self):
        work = make_work(self.root, self.signer)
        (work / "repo" / f"nautical-desktop-{RELVER}-x86_64.pkg.tar.zst.sig").unlink()
        with self.assertRaisesRegex(mod.Stop, "Missing or extra"):
            self.run_builder(work)

    def test_reject_tampered_package_bytes(self):
        work = make_work(self.root, self.signer)
        pkg = work / "repo" / f"nautical-desktop-{RELVER}-x86_64.pkg.tar.zst"
        raw = bytearray(pkg.read_bytes())
        raw[-1] ^= 0x01
        pkg.write_bytes(bytes(raw))
        with self.assertRaisesRegex(mod.Stop, "Package bytes"):
            self.run_builder(work)

    def test_reject_live_only_in_installed_subset(self):
        work = make_work(self.root, self.signer)
        # Copy full repo indexes (containing nautical-calamares) into x86_64/
        for name in (mod.DB, mod.DB + ".sig", mod.FILES, mod.FILES + ".sig"):
            (work / "payload/nautical/x86_64" / name).write_bytes((work / "repo" / name).read_bytes())
        with self.assertRaisesRegex(mod.Stop, "Unexpected package"):
            self.run_builder(work)

    def test_reject_profile_json_mismatch(self):
        work = make_work(self.root, self.signer, bad_profile=True)
        with self.assertRaisesRegex(mod.Stop, "profile.json"):
            self.run_builder(work)

    def test_reject_keyring_package_mismatch(self):
        work = make_work(self.root, self.signer, bad_trust=True)
        with self.assertRaisesRegex(mod.Stop, "key or repository config mismatch"):
            self.run_builder(work)

    def test_reject_symlinked_source_file(self):
        work = make_work(self.root, self.signer)
        target = work / "keyring" / "nautical.gpg"
        real_lstat = Path.lstat

        def fake_lstat(p):
            st = real_lstat(p)
            if p == target:
                vals = list(st)
                vals[0] = stat.S_IFLNK | 0o777
                return os.stat_result(vals)
            return st

        with patch.object(Path, "lstat", fake_lstat):
            with self.assertRaisesRegex(mod.Stop, "no symlinks"):
                self.run_builder(work)

    def test_reject_symlinked_work_parent(self):
        work = make_work(self.root, self.signer)
        real_lstat = Path.lstat

        def fake_lstat(p):
            st = real_lstat(p)
            if p == work:
                vals = list(st)
                vals[0] = stat.S_IFLNK | 0o777
                return os.stat_result(vals)
            return st

        with patch.object(Path, "lstat", fake_lstat):
            with self.assertRaisesRegex(mod.Stop, "without symlinks"):
                self.run_builder(work)

    def test_reject_roundtrip_corruption_and_never_publishes(self):
        work = make_work(self.root, self.signer)

        def corrupt(extract_dir):
            f = extract_dir / "nautical/x86_64/nautical.db.tar.gz"
            f.write_bytes(f.read_bytes() + b"x")

        with self.assertRaisesRegex(mod.Stop, "Roundtrip"):
            self.run_builder(work, tamper=corrupt)
        self.assertFalse(self.output.exists())

    def test_reject_roundtrip_extra_file_and_never_publishes(self):
        work = make_work(self.root, self.signer)

        def inject(extract_dir):
            (extract_dir / "nautical/repo/extra.bin").write_bytes(b"extra")

        with self.assertRaisesRegex(mod.Stop, "Roundtrip"):
            self.run_builder(work, tamper=inject)
        self.assertFalse(self.output.exists())


    def test_reject_subset_repo_disagreement(self):
        work = make_work(self.root, self.signer)
        # Drop nautical-desktop from installed-only subset so subset != profile.json / full mismatch
        sub_entries = []
        for name in ("nautical-identity", "nautical-keyring"):
            _, _, _, entries = build_pkg(self.signer, name, RELVER)
            sub_entries.extend(entries)
        write_db(self.signer, work / "payload/nautical/x86_64", sub_entries)
        with self.assertRaisesRegex(mod.Stop, "disagree"):
            self.run_builder(work)

    def test_cli_main_smoke(self):
        work = make_work(self.root, self.signer)
        xorriso = FakeXorriso()

        def fake_cmd(argv, reason):
            return self.signer.verify_cmd(argv) if argv[0] == "/usr/bin/gpgv" else xorriso.run(argv, reason)

        argv = ["nautical-update-media", "--work", str(work), "--output", str(self.output), "--fingerprint", FPR]
        buf = io.StringIO()
        with patch.object(mod, "run_cmd", side_effect=fake_cmd), \
                patch.object(sys, "argv", argv), \
                patch.object(sys, "stdout", buf):
            mod.main()
        self.assertIn(f"for release {RELVER}", buf.getvalue())
        self.assertTrue(self.output.is_file())


if __name__ == "__main__":
    unittest.main()
