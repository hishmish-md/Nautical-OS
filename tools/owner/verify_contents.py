#!/usr/bin/env python3
"""Create or verify a signed Nautical owner folder. Run with Python 3.11+ -ISB."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

CONTENTS = "Contents.json"
KEY = "nautical.gpg"
OMIT = {CONTENTS, CONTENTS + ".sig", "VM login.txt"}
SIGNED = {"verified.json", "Start Here.html", "verify_media.py", "verify_contents.py"}
BASE = SIGNED | {KEY, "nautical-builder.asc", "signing-fingerprint.txt",
                 "Try Nautical.cmd", "Open Installer.cmd"}
OPTIONAL = {"Nautical Tour.html", "Build Results.html", "Verify Release.cmd", "Read Me.txt"}
LAUNCHERS = {"Details/Workspace/Practice Nautical.cmd", "Details/Workspace/GPU Console.cmd",
             "Details/Workspace/Launcher.py", "Details/Workspace/Nautical.ico"}
ISO = re.compile(r"nautical-([0-9]+\.[0-9]+\.[0-9]+)-(desktop|complete)-x86_64\.iso")
SHA = re.compile(r"[a-f0-9]{64}")
TAR = re.compile(r"Source/Nautical-source-([0-9a-f]{7})\.tar")
DETAIL = re.compile(r".+\.(?:txt|md|pdf|json|html|csv|asc|sig|sha256|py|toml|png|patch|diff)"
                    r"|(?:.+-)?licen[sc]e(?:-[a-z0-9-]+)?", re.I)
PRIVATE = re.compile(r"(?:^|[ ._-])(?:login|passwords?|passphrase|secrets?|tokens?|cookies?|"
                     r"credentials?|private[ ._-]?key|api[ ._-]?key)(?:[ ._-]|$)", re.I)
LIMIT = 1024 * 1024
# Windows reparse points, offline files and files recalled on open or data access.
INDIRECT = 0x400 | 0x1000 | 0x40000 | 0x400000


class Invalid(ValueError):
    """Safe diagnostic for display."""


def require(ok, message="Invalid release metadata"):
    if not ok:
        raise Invalid(message)


def stamp(path, directory=False, cap=128 * 1024**3):
    s = path.lstat()
    require(not stat.S_ISLNK(s.st_mode) and not getattr(s, "st_reparse_tag", 0)
            and not getattr(s, "st_file_attributes", 0) & INDIRECT,
            "Links, reparse points and offline placeholders are unsupported")
    require(stat.S_ISDIR(s.st_mode) if directory else
            stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and 0 <= s.st_size <= cap,
            "Expected a regular file without hard links or a real directory within the size limit")
    return s.st_size, s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns


def root_path(folder):
    path = Path(folder)
    require(".." not in path.parts and not str(folder).replace("\\", "/").startswith("//")
            and (not path.drive or path.root), "Choose a local directory without parent references")
    root = path.absolute()
    require(root.name and not root.drive.startswith("\\"), "Choose a local release directory")
    for parent in reversed(root.parents):
        stamp(parent, True)
    stamp(root, True)
    return root


def read(path, cap=None):
    """Return small bounded bytes or a streaming SHA-256, through one checked handle."""
    for parent in reversed(path.parents):
        stamp(parent, True)
    before = stamp(path, cap=cap or 128 * 1024**3)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        s = os.fstat(handle.fileno())
        require((s.st_size, s.st_dev, s.st_ino) == before[:3], "File changed while opening")
        value = handle.read(cap + 1) if cap else hashlib.file_digest(handle, "sha256").hexdigest()
        require(stamp(path) == before and (not cap or len(value) == before[0]), "File changed while reading")
        return value


def verifier(root):
    program = None
    if os.name == "nt":
        git = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/usr/bin/gpgv.exe"
        if git.is_file():
            program = git
    program = program or shutil.which("gpgv.exe" if os.name == "nt" else "gpgv")
    require(program and Path(program).is_absolute() and not Path(program).is_relative_to(root),
            "Install gpgv or Git for Windows outside the release folder")
    binary = Path(program).resolve(strict=True)
    require(not binary.is_relative_to(root), "Verifier must be outside the release folder")
    return binary


def authenticate(root, name, fingerprint):
    fp = (fingerprint or "").replace(" ", "").upper()
    require(re.fullmatch("[0-9A-F]{40}", fp), "Supply a trusted, independent 40-digit signing fingerprint")
    payload = read(root / name, LIMIT)
    key, sig = root / KEY, root / (name + ".sig")
    stamps = stamp(key, cap=65536), stamp(sig, cap=4096)
    # Relative keyring and signature paths also work with Git for Windows.
    # Authenticate precisely the in-memory bytes parsed below.
    cmd = [verifier(root), "--keyring", "./" + KEY, "--status-fd", "1",
           "--weak-digest", "SHA1", "--", "./" + sig.name, "-"]
    check = subprocess.run(cmd, cwd=root, input=payload, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=30, check=False)
    valid = re.findall(rb"^\[GNUPG:\] VALIDSIG ([A-F0-9]{40}) ", check.stdout, re.M)
    require(check.returncode == 0 and len(check.stdout) <= 16384 and valid == [fp.encode()]
            and (stamp(key), stamp(sig)) == stamps, f"Signature or signer mismatch for {name}")
    return payload, fp


def inventory(root, creating):
    files, names = {}, set()

    def visit(folder, depth):
        stamp(folder, True)
        with os.scandir(folder) as entries:
            for item in entries:
                path, leaf = folder / item.name, item.name
                name = path.relative_to(root).as_posix()
                require(len(names) < 4096 and len(name) <= 225 and name.lower() not in names
                        and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_ .()+@,-]{0,95}", leaf)
                        and leaf.rstrip(" .") == leaf and not re.fullmatch(
                            r"(?i)(con|nul|aux|prn|com[0-9]|lpt[0-9])", leaf.split(".")[0].rstrip()),
                        "Unexpected, ambiguous or oversized file name")
                names.add(name.lower())
                if name in OMIT:
                    require(not creating or name == "VM login.txt", "A manifest or signature already exists")
                    stamp(path)
                    continue
                require(not PRIVATE.search(leaf), "Possible private file in the release folder")
                if stat.S_ISDIR(path.lstat().st_mode):
                    require(name in ("Source", "Details") or name.startswith("Details/") and depth < 5,
                            "Unexpected or overly deep directory")
                    visit(path, depth + 1)
                    continue
                files[name] = stamp(path)
                require(len(files) <= 2048, "Too many files")
                if name.startswith("Details/"):
                    require(name in LAUNCHERS or DETAIL.fullmatch(leaf), "Unsupported Details file")

    visit(root, 0)
    # A shortcut on Windows is outside this inventory. Require canonical
    # names even if the local filesystem itself ignores case.
    exact = {n.lower(): n for entry in LAUNCHERS for n in (entry, entry + ".sig")}
    for name in files:
        require(exact.get(name.lower(), name) == name, "Unexpected workspace file casing")
    for launcher in LAUNCHERS:
        pair = {launcher, launcher + ".sig"}
        if pair & files.keys():
            require(pair <= files.keys() and all(files[n][0] > 0 for n in pair),
                    "Workspace launchers and their icon require detached signatures")
    images = {name for name in files if ISO.fullmatch(name)}
    require(len(images) == 2 and len({ISO.fullmatch(n)[1] for n in images}) == 1,
            "Expected one matching Desktop and Complete pair")
    required = BASE | {s + ".sig" for s in SIGNED} | {n + ext for n in images for ext in (".sig", ".sha256")}
    require(required <= files.keys(), "A required release file is missing")
    require(all(files[name][0] > 0 for name in required | images | (OPTIONAL & files.keys())),
            "A release file is empty")
    for name in files:
        if name.startswith("Details/") or name in required | images | OPTIONAL:
            continue
        if name.endswith(".sig") and name[:-4] in (BASE | OPTIONAL) & files.keys():
            continue
        if name.endswith(".tar.sig") and TAR.fullmatch(name[:-4]):
            require(name[:-4] in files and 0 < files[name][0] <= 1024,
                    "Source signature needs its matching archive")
            continue
        require(name == "Source/Revision.txt" or TAR.fullmatch(name), "Unexpected file in release folder")
        require(files[name][0] > 0, "Source archive and revision must be nonempty")
    require(sum(bool(TAR.fullmatch(n)) for n in files) == int("Source/Revision.txt" in files),
            "Source archive and revision must be paired")
    return files, images


def parse(payload):
    def unique(pairs):
        values = dict(pairs)
        require(len(pairs) == len(values), "Duplicate release metadata key")
        return values

    data = json.loads(payload.decode("utf-8-sig"), object_pairs_hook=unique)
    require(type(data) is dict)
    return data


def reuse(root, files, images, fingerprint):
    payload, fp = authenticate(root, "verified.json", fingerprint)
    release = parse(payload)
    require(release["fingerprint"] == fp and type(release["pkgrel"]) is int and release["pkgrel"] > 0
            and re.fullmatch("[0-9a-f]{40}", release["revision"])
            and type(release["images"]) is list and len(release["images"]) == 2)
    digests = {}
    for row in release["images"]:
        name, digest = row["filename"], row["sha256"]
        require(name in images and name not in digests and SHA.fullmatch(digest)
                and (release["version"], row["edition"]) == ISO.fullmatch(name).groups()
                and type(row["bytes"]) is int and row["bytes"] == files[name][0],
                "Signed image metadata and release files disagree")
        sidecar = read(root / (name + ".sha256"), 300).decode("ascii").strip()
        require(sidecar == f"{digest}  {name}", "Image checksum and signed release metadata disagree")
        digests[name] = digest
    return digests


def encode(rows):
    return (json.dumps({"schema": 1, "files": rows}, sort_keys=True, indent=2) + "\n").encode("ascii")


def create(root, use_verified=False, fingerprint=None):
    files, images = inventory(root, True)
    saved = reuse(root, files, images, fingerprint) if use_verified else {}
    rows = []
    for name, meta in sorted(files.items()):
        digest = saved.get(name) or read(root / name)
        rows.append({"path": name, "bytes": meta[0], "sha256": digest})
    payload = encode(rows)
    require(len(payload) <= LIMIT and inventory(root, True)[0] == files, "Release folder changed")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(root / CONTENTS, flags, 0o600), "wb") as out:
        out.write(payload)
    print(f"Created {CONTENTS} for {len(rows)} files. Sign it separately before delivery.")
    if saved:
        print("Both ISO digests came from signed verified.json. The ISO payloads were not read.")


def verify(root, fingerprint, quick=False):
    controls = [root / name for name in (CONTENTS, CONTENTS + ".sig", KEY)]
    before = [stamp(path) for path in controls]
    payload, signer = authenticate(root, CONTENTS, fingerprint)
    rows = parse(payload)["files"]
    require(type(rows) is list and len(rows) <= 2048 and encode(rows) == payload,
            "Expected a canonical schema 1 Contents.json")
    files, images = inventory(root, False)
    require(len(files) == len(rows), "File count differs from the signed manifest")
    # Paths come only from the inspected tree. Never open a path supplied by JSON.
    for row, (name, meta) in zip(rows, sorted(files.items())):
        require(type(row) is dict and row.keys() == {"path", "bytes", "sha256"}
                and row["path"] == name and type(row["bytes"]) is int and row["bytes"] == meta[0]
                and SHA.fullmatch(row["sha256"]), "Signed file names or sizes disagree")
    print(f"Authenticated {CONTENTS} with signer {signer}.", flush=True)
    if quick:
        print("QUICK CHECK. Both ISO payloads are skipped. Their contents remain unverified.", flush=True)
    for row, name in zip(rows, sorted(files)):
        if name in images:
            if quick:
                continue
            print(f"Checking {name} ({row['bytes']:,} bytes)", flush=True)
        require(read(root / name) == row["sha256"], f"SHA-256 mismatch for {name}")
    require(inventory(root, False)[0] == files and [stamp(path) for path in controls] == before,
            "Release folder changed during verification")
    print(f"Verified {len(rows) - (2 if quick else 0)} file hashes. VM login.txt is always excluded.")
    print("Use verify_media.py separately for the detached ISO signatures.")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = cli.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create", help="Write a new unsigned manifest", allow_abbrev=False)
    check = commands.add_parser("verify", help="Authenticate and check the folder", allow_abbrev=False)
    for parser in (make, check):
        parser.add_argument("--folder", default=".", help="Local release directory (default current directory)")
        parser.add_argument("--fingerprint", required=parser is check, help="Independent 40-digit signing fingerprint")
    make.add_argument("--use-verified", action="store_true", help="Reuse signed verified.json ISO hashes with --fingerprint")
    check.add_argument("--quick", action="store_true", help="Skip both ISO payloads only")
    args = cli.parse_args(argv)
    try:
        root = root_path(args.folder)
        if args.command == "verify":
            verify(root, args.fingerprint, args.quick)
        else:
            create(root, args.use_verified, args.fingerprint)
    except Invalid as error:
        print(f"Failed. {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
        print("Failed. Check the local folder, signed metadata and gpgv.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
