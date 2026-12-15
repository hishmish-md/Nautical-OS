#!/usr/bin/python
"""Opt-in, persistent Nautical practice guest on the prepared WSL account."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


BASE = Path("/home/shipyard/nautical-preview")
VARS_TEMPLATE = Path("/usr/share/edk2/x64/OVMF_VARS.4m.fd")
GIB = 1024**3
RESERVE = 4 * GIB
MISSING = 20
MARKER = b"nautical-vm-1\n"
PRACTICE = b"nautical-practice-1\n"


class Refused(Exception):
    """A precondition failed. Never attempt an alternate disk or a reset."""


def validate(item, kind, uid, private):
    # Directories naturally have more than one link. Mutable files must not.
    unsafe = 0o7077 if private else 0o7022
    if (not kind(item.st_mode) or item.st_uid != uid or item.st_mode & unsafe
            or (kind != stat.S_ISDIR and item.st_nlink != 1)):
        raise Refused("Unexpected file type, ownership, permissions or link count.")


def checked(path, kind=stat.S_ISREG, *, private=True, optional=False, owner=None):
    try:
        item = path.lstat()  # A dangling link is an existing, invalid path.
    except FileNotFoundError:
        if optional:
            return None
        raise
    try:
        validate(item, kind, os.geteuid() if owner is None else owner, private)
    except Refused as exc:
        raise Refused(f"{path}: {exc}") from exc
    return item


def check_account():
    import pwd

    uid = os.geteuid()
    if (uid == 0 or uid != os.getuid() or pwd.getpwnam("shipyard").pw_uid != uid
            or Path(__file__).absolute() != BASE / "practice.py"):
        raise Refused("Use the installed launcher as the unprivileged shipyard account.")
    for folder in (Path("/"), Path("/home")):
        checked(folder, stat.S_ISDIR, private=False, owner=0)
    for folder in (BASE.parent, BASE):
        checked(folder, stat.S_ISDIR, private=False)
    for name in ("practice.py", "guest.py"):
        checked(BASE / name, private=False)


@contextmanager
def preview_lock():
    import fcntl

    path = BASE / "preview.lock"
    checked(path, optional=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        item = os.fstat(fd)
        validate(item, stat.S_ISREG, os.geteuid(), True)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refused("Close the open Nautical preview or practice VM first.") from exc
        if not os.path.samestat(item, checked(path)):
            raise Refused("The preview lock changed.")
        yield fd
    finally:
        os.close(fd)


def image_info(*args):
    result = subprocess.check_output(["/usr/bin/qemu-img", *args], timeout=120)
    value = json.loads(result)
    if not isinstance(value, dict):
        raise Refused("Invalid qemu-img response.")
    return value


def standalone(disk):
    checked(disk)
    # Reject backing paths and external data files before invoking QEMU.
    with disk.open("rb") as stream:
        head = stream.read(104)
    version = int.from_bytes(head[4:8], "big")
    if (len(head) != 104 or head[:4] != b"QFI\xfb" or version not in (2, 3)
            or any(head[8:20]) or int.from_bytes(head[24:32], "big") != 128 * GIB
            or (version == 3 and int.from_bytes(head[72:80], "big") & 4)):
        raise Refused("Expected one standalone 128 GiB qcow2 disk.")
    info = image_info("info", "--output=json", "-f", "qcow2", disk)
    details = info.get("format-specific")
    data = details.get("data") if isinstance(details, dict) else None
    if (info.get("format") != "qcow2" or info.get("virtual-size") != 128 * GIB
            or "backing-filename" in info or "full-backing-filename" in info
            or not isinstance(data, dict) or "data-file" in data):
        raise Refused("External, unexpected or dependent guest image.")


def marker(path, expected):
    if checked(path).st_size != len(expected) or path.read_bytes() != expected:
        raise Refused("Unrecognized guest marker. No files will be replaced.")


def firmware_size(folder):
    size = checked(folder / "vars.fd").st_size
    if not 0 < size <= 4 * 1024**2 or size != VARS_TEMPLATE.stat().st_size:
        raise Refused("Unexpected EFI variables file size.")
    return size


def require_space(required):
    free = shutil.disk_usage(BASE).free
    if free < required:
        raise Refused(f"Need {required / GIB:.2f} GiB free in WSL. Only {free / GIB:.2f} GiB available.")


def prepare(source):
    checked(source, stat.S_ISDIR)
    marker(source / ".guest", MARKER)
    size = firmware_size(source)
    disk = source / "empty.qcow2"
    standalone(disk)
    measure = image_info("measure", "--output=json", "-f", "qcow2", "-O", "qcow2", disk)
    needed = measure.get("required")
    if type(needed) is not int or not 0 < needed <= 256 * GIB:
        raise Refused("Cannot estimate the size of the private copy.")
    total = needed + size + RESERVE
    print(f"Allow at least {(total + GIB - 1) // GIB} GiB free in WSL and on its Windows volume.")
    print("This includes a 4 GiB reserve. The WSL virtual disk grows as you save work.")
    print("Check Windows free space separately before creating the copy.", flush=True)
    require_space(total)


def create(source, destination):
    if checked(destination, stat.S_ISDIR, optional=True) is not None:
        raise Refused("A practice folder already exists. It will never be overwritten.")
    prepare(source)
    destination.mkdir(mode=0o700, exist_ok=False)
    print("Copying the installed desktop. Leave this window open until it finishes.", flush=True)
    disk = destination / "empty.qcow2"
    subprocess.run(["/usr/bin/qemu-img", "convert", "-p", "-m", "1", "-f", "qcow2",
                    "-O", "qcow2", source / "empty.qcow2", disk], check=True)
    standalone(disk)
    subprocess.run(["/usr/bin/qemu-img", "check", "-q", "-f", "qcow2", disk], check=True)
    with (source / "vars.fd").open("rb") as src, (destination / "vars.fd").open("xb") as dst:
        shutil.copyfileobj(src, dst)
    firmware_size(destination)
    require_space(RESERVE)
    # Publish the completion marker last. An interrupted copy stays unbootable.
    for name, content in ((".guest", MARKER), (".practice", PRACTICE)):
        with (destination / name).open("xb") as stream:
            stream.write(content)
    print("Practice desktop created. The original preview is unchanged.", flush=True)


def run(folder, lock):
    if not os.environ.get("DISPLAY") or not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise Refused("The prepared WSLg display and KVM access are required.")
    if checked(folder, stat.S_ISDIR, optional=True) is None:
        print("No practice desktop yet. Creation makes an independent copy of the installed VM.")
        prepare(BASE / "workstation")
        return MISSING
    if checked(folder / ".practice", optional=True) is None:
        raise Refused("Incomplete or unrecognized practice folder. Keep it for inspection.")
    marker(folder / ".practice", PRACTICE)
    marker(folder / ".guest", MARKER)
    standalone(folder / "empty.qcow2")
    firmware_size(folder)
    for name in ("serial.log", "guest.pid"):
        checked(folder / name, optional=True)
    checked(folder / "qmp", stat.S_ISSOCK, optional=True)
    require_space(RESERVE)
    print("Persistent offline practice desktop. Shut down inside Nautical to save work.", flush=True)
    command = ["/usr/bin/python", "-IB", BASE / "guest.py", folder, "boot",
               "--window", "--graphics", "virtio", "--ram", "9216"]
    if os.environ.get("PULSE_SERVER") and Path("/mnt/wslg/PulseServer").is_socket():
        command.append("--speakers")
    # Keep the same lock as preview.sh until the foreground guest exits.
    subprocess.run(command, check=True, pass_fds=(lock,))
    return 0


def main(argv):
    if argv not in (["create"], ["run"]) or sys.platform != "linux":
        print("Usage on the prepared WSL system: python -IB ./practice.py create|run", file=sys.stderr)
        return 2
    os.umask(0o077)
    os.environ.update(PATH="/usr/bin", LC_ALL="C.UTF-8", GDK_BACKEND="x11")
    try:
        check_account()
        with preview_lock() as lock:
            if argv == ["create"]:
                create(BASE / "workstation", BASE / "practice")
                return 0
            return run(BASE / "practice", lock)
    except (Refused, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Practice VM unavailable. {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
