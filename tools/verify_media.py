#!/usr/bin/env python3
"""Check a Nautical ISO against an explicit trusted fingerprint on Linux or Windows."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ISO = re.compile(r"nautical-\d+\.\d+\.\d+-(desktop|complete)-x86_64\.iso", re.ASCII)
FPR = re.compile(r"[0-9A-F]{40}", re.ASCII)


def file_path(path, limit=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected regular file {path.name}")
    if not 0 < path.stat().st_size <= (limit or 128 * 1024**3):
        raise ValueError(f"Unexpected size for {path.name}")
    return path.resolve(strict=True)


def verifier():
    if os.name == "nt":
        git = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/usr/bin/gpgv.exe"
        if git.is_file():
            return git
    binary = shutil.which("gpgv")
    if not binary:
        raise ValueError("Install GnuPG with gpgv, or Git for Windows with bundled GnuPG.")
    return Path(binary).resolve(strict=True)


def verify(iso, fingerprint, keyring=None):
    iso = file_path(iso)
    if not ISO.fullmatch(iso.name):
        raise ValueError("Expected an original Nautical ISO filename")
    key = file_path(keyring or iso.with_name("nautical.gpg"), 32 * 1024)
    sig = file_path(Path(str(iso) + ".sig"), 1024)
    sums = file_path(Path(str(iso) + ".sha256"), 300).read_text("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{64}  " + re.escape(iso.name), sums):
        raise ValueError("Malformed ISO checksum or wrong file name")
    expected = fingerprint.replace(" ", "").upper()
    if not FPR.fullmatch(expected):
        raise ValueError("Compare with the complete 40-digit trusted fingerprint")
    # Feed identical bytes to both checks. One disk read, no key import, no network.
    print(f"Verifying {iso.name} ({iso.stat().st_size:,} bytes)", flush=True)
    sha = hashlib.sha256()
    # An explicit relative keyring also works with Git for Windows, whose gpgv
    # interprets a drive letter followed by a colon as a key server URL.
    cmd = [verifier(), "--keyring", "./" + key.name, "--status-fd", "1", "--weak-digest", "SHA1",
           "--", sig, "-"]
    with tempfile.TemporaryFile() as status, iso.open("rb") as payload, subprocess.Popen(
        cmd, cwd=key.parent, stdin=subprocess.PIPE, stdout=status, stderr=subprocess.DEVNULL
    ) as child:
        try:
            for block in iter(lambda: payload.read(4 * 1024**2), b""):
                sha.update(block)
                child.stdin.write(block)
            child.stdin.close()
            rc = child.wait(timeout=120)
            status.seek(0)
            output = status.read(16385)
        except BaseException:
            child.kill()
            raise
    valid = re.findall(rb"^\[GNUPG:\] VALIDSIG ([A-F0-9]{40}) ", output, flags=re.M)
    if rc != 0 or len(output) > 16384 or valid != [expected.encode("ascii")]:
        raise ValueError("Signature or trusted signing fingerprint did not match")
    if sha.hexdigest() != sums[:64]:
        raise ValueError("The SHA-256 checksum did not match")
    print(f"Verified signer {expected}\nSHA-256 {sha.hexdigest()}", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fingerprint", required=True, help="Trusted full signing fingerprint")
    cli.add_argument("--keyring", type=Path, help="Binary keyring (default nautical.gpg beside ISO)")
    cli.add_argument("iso", type=Path, nargs="+")
    args = cli.parse_args()
    try:
        for item in args.iso:
            verify(item, args.fingerprint, args.keyring)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"Verification failed. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
