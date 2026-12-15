#!/usr/bin/env python3
"""Render Verify Release.cmd for a signed Nautical owner folder. Run with Python 3.11+ -ISB."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

HERE = Path(__file__).resolve().parent
CONTENTS_SCRIPT = HERE / "verify_contents.py"
MEDIA_SCRIPT = HERE.parent / "verify_media.py"
OUTPUT_NAME = "Verify Release.cmd"
DEFAULT_PYTHON_DIR = "Python315"
ISOS = ("nautical-0.1.0-desktop-x86_64.iso", "nautical-0.1.0-complete-x86_64.iso")
FPR_RE = re.compile(r"[0-9A-F]{40}", re.ASCII)
PYTHON_DIR_RE = re.compile(r"Python3(?:1[1-9]|[2-9][0-9])", re.ASCII)
LIMIT = 1024 * 1024
INDIRECT = 0x400 | 0x1000 | 0x40000 | 0x400000


class Invalid(ValueError):
    """Safe diagnostic for display."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def stamp(path, directory=False, cap=LIMIT):
    s = path.lstat()
    require(not stat.S_ISLNK(s.st_mode) and not getattr(s, "st_reparse_tag", 0)
            and not getattr(s, "st_file_attributes", 0) & INDIRECT,
            "Links, reparse points and offline placeholders are unsupported")
    require(stat.S_ISDIR(s.st_mode) if directory else
            stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and 0 < s.st_size <= cap,
            "Expected a regular non-empty file or real directory within the size limit")
    return s.st_size, s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns


def validate_fingerprint(value):
    require(isinstance(value, str) and bool(FPR_RE.fullmatch(value)), "Supply an uppercase 40-hex signing fingerprint")
    return value


def validate_python_dir(value):
    require(isinstance(value, str) and bool(PYTHON_DIR_RE.fullmatch(value)), "Choose a Python 3.11 or later directory such as Python315")
    return value


def validate_output(path_str):
    require(isinstance(path_str, str) and bool(path_str) and not any(c in path_str for c in "\x00\r\n"), "Supply a valid local output path")
    path = Path(path_str)
    require(".." not in path.parts and not path_str.replace("\\", "/").startswith("//") and (not path.drive or path.root),
            "Choose a local output path without parent references")
    require(path.name == OUTPUT_NAME, "Output file name must be exactly Verify Release.cmd")
    target = path.absolute()
    require(not target.drive.startswith("\\"), "Choose a local output path")
    for parent in reversed(target.parents):
        stamp(parent, directory=True)
    require(not os.path.lexists(target), "Output file already exists")
    return target


def hash_checkout_script(path):
    script = Path(path)
    for parent in reversed(script.parents):
        stamp(parent, directory=True)
    before = stamp(script)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(script, flags), "rb") as handle:
        s = os.fstat(handle.fileno())
        require((s.st_size, s.st_dev, s.st_ino) == before[:3], "Checkout script changed while opening")
        data = handle.read(LIMIT + 1)
    require(stamp(script) == before and len(data) == before[0], "Checkout script changed while reading")
    require(b"\r" not in data, "Checkout script must use LF line endings")
    return hashlib.sha256(data).hexdigest()


def render_batch(fingerprint, python_dir=DEFAULT_PYTHON_DIR, *,
                 contents_script=CONTENTS_SCRIPT, media_script=MEDIA_SCRIPT):
    fpr = validate_fingerprint(fingerprint)
    py_dir = validate_python_dir(python_dir)
    contents_sha = hash_checkout_script(contents_script)
    media_sha = hash_checkout_script(media_script)
    guard = (
        f"import hashlib, pathlib, sys; exp = {{'verify_contents.py': '{contents_sha}', 'verify_media.py': '{media_sha}'}}; "
        "sys.exit(0 if sys.version_info >= (3, 11) and all(not pathlib.Path(n).is_symlink() and pathlib.Path(n).is_file() "
        "and pathlib.Path(n).lstat().st_nlink == 1 and pathlib.Path(n).lstat().st_size <= 1048576 "
        "and not (getattr(pathlib.Path(n).lstat(), 'st_file_attributes', 0) & 0x441400) "
        "and hashlib.sha256(pathlib.Path(n).read_bytes()).hexdigest() == h for n, h in exp.items()) else 1)"
    )

    def check(message, cond='not "%ERRORLEVEL%"=="0"'):
        return [f"if {cond} (", f"    echo {message}", "    goto :fail", ")"]

    lines = [
        "@echo off",
        "setlocal EnableExtensions DisableDelayedExpansion",
        'set "ERRORLEVEL="',
        "ver >nul",
        'cd /d "%~dp0"',
        *check("Could not open the release folder."),
        f'set "PY=%ProgramFiles%\\{py_dir}\\python.exe"',
        f'set "FPR={fpr}"',
        "title Nautical - Check the release",
        "echo Nautical 0.1.0   ^|   Offline release verification",
        "echo Compare the full signing fingerprint with your independent record.",
        "echo %FPR%",
        "echo.",
        "echo Checking the local verification programs...",
        *check("Required Python interpreter was not found.", 'not exist "%PY%"'),
        f'"%PY%" -ISB -c "{guard}"',
        *check("Verification scripts did not match expected SHA-256 digests."),
        "echo Part 1 of 2. Checking the signed folder and file sizes.",
        '"%PY%" -ISB verify_contents.py verify --fingerprint %FPR% --quick',
        *check("Folder verification failed."),
        "echo Part 2 of 2. Reading both images and verifying signatures and SHA-256.",
        "echo This can take several minutes.",
        f'"%PY%" -ISB verify_media.py --fingerprint %FPR% {ISOS[0]} {ISOS[1]}',
        *check("Media verification failed."),
        "echo.",
        "echo Both images and all listed support files passed.",
        "echo VM login.txt is deliberately excluded.",
        "if not defined NAUTICAL_BATCH pause",
        "exit /b 0",
        ":fail",
        'set "RC=%ERRORLEVEL%"',
        'if "%RC%"=="0" set "RC=1"',
        "echo.",
        "echo Verification failed.",
        "if not defined NAUTICAL_BATCH pause",
        "exit /b %RC%",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def write_batch(output_path, payload):
    target = validate_output(str(output_path))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(target, flags, 0o600), "wb") as handle:
        handle.write(payload)
    return target


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--fingerprint", required=True, help="Trusted uppercase 40-hex signing fingerprint")
    cli.add_argument("--python-dir", default=DEFAULT_PYTHON_DIR, help="Python 3.11+ directory under ProgramFiles")
    cli.add_argument("--output", required=True, help="New output path ending in Verify Release.cmd")
    args = cli.parse_args(argv)
    try:
        payload = render_batch(args.fingerprint, args.python_dir)
        target = write_batch(args.output, payload)
    except Invalid as error:
        print(f"Failed. {error}", file=sys.stderr)
        return 1
    except OSError as error:
        msg = "Output file already exists." if isinstance(error, FileExistsError) else "Could not read checkout scripts or write output."
        print(f"Failed. {msg}", file=sys.stderr)
        return 1
    print(f"Wrote {target.name} ({len(payload)} bytes).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
