"""Windows coexistence. The shared FAT ESP never becomes grub-install's target."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile

from disk_guard import InstallError, check, output, session

MICROSOFT = "EFI/Microsoft/Boot/bootmgfw.efi"
LOADER = "EFI/Nautical/grubx64.efi"
WINDOWS = "Windows Boot Manager"
FAT_ID = re.compile(r"[0-9A-F]{4}-[0-9A-F]{4}")
EFIVARS = Path("/sys/firmware/efi/efivars")
GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
MIB = 1024**2


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def application(path):
    with path.open("rb") as stream:
        header = stream.read(4096)
    check(len(header) >= 512 and header[:2] == b"MZ", "The EFI loader is missing or invalid.")
    pos, = struct.unpack_from("<I", header, 60)
    check(header[pos:pos+6] == b"PE\0\0\x64\x86" and header[pos+24:pos+26] == b"\x0b\x02"
          and header[pos+92:pos+94] == b"\x0a\0", "Expected an x86-64 UEFI application.")


def inventory(folder):
    """Hash every existing file, including BCD, OEM tools and the removable-media fallback."""
    files = {}
    for parent, dirs, names in os.walk(folder, onerror=_raise_walk_error):
        for name in dirs + names:
            path = Path(parent) / name
            key = path.relative_to(folder).as_posix().casefold()
            mode = path.lstat().st_mode
            check(key not in files and (stat.S_ISDIR(mode) or stat.S_ISREG(mode)),
                  "Ambiguous or unexpected EFI filesystem entry.")
            files[key] = None if stat.S_ISDIR(mode) else digest(path)
    return files


def _raise_walk_error(error):
    raise error


def require_space(folder, needed=8*MIB):
    stats = os.statvfs(folder)
    check(stats.f_bavail * stats.f_frsize >= needed + 32*MIB,
          "Not enough free space in the Windows EFI partition. Do not delete Windows boot files.")


def check_original(folder):
    check(not (folder / "EFI/Nautical").exists(),
          "An EFI/Nautical folder already exists. It will not be overwritten.")
    application(folder / MICROSOFT)
    check((folder / "EFI/Microsoft/Boot/BCD").stat().st_size > 0, "Windows boot configuration is missing.")
    require_space(folder)
    files = inventory(folder)
    check("efi/nautical" not in files, "This EFI partition already has a Nautical directory.")
    return files


def boot_order(text):
    orders = re.findall(r"^BootOrder:\s*([0-9A-Fa-f]{4}(?:,[0-9A-Fa-f]{4})*)[ \t]*$", text, re.M)
    check(len(orders) == 1, "Cannot read the UEFI boot order.")
    order = orders[0].upper().split(",")
    check(len(order) == len(set(order)), "Duplicate UEFI boot numbers.")
    return order


def matches(text, label, loader, esp):
    # efibootmgr prints either /File(\EFI\...) or /\EFI\... followed by optional data.
    path = re.escape("\\" + loader.replace("/", "\\"))
    pattern = (r"^Boot([0-9a-f]{4})\*\s+" + re.escape(label) + r"\s+.*?HD\("
               + str(esp["number"]) + r",GPT," + re.escape(esp["guid"])
               + r",(0x[0-9a-f]+),(0x[0-9a-f]+)\)/(?:File\()?" + path + r"(?=\)|\s|$|WINDOWS)")
    return [number.upper() for number, start, size in re.findall(pattern, text, re.I | re.M)
            if int(start, 16) == esp["start"] and int(size, 16) == esp["size"]]


def firmware_snapshot(text, esp):
    order = boot_order(text)
    win = matches(text, WINDOWS, MICROSOFT, esp)
    check(len(win) == 1 and win[0] in order,
          "Cannot verify an active Windows Boot Manager entry on this EFI partition.")
    check(not re.search(r"(?mi)^Boot[0-9a-f]{4}\*?\s+Nautical(?:\s|$)", text),
          "A Nautical firmware entry already exists. No boot entry will be replaced.")
    check(not re.search(r"(?m)^BootNext:", text), "Finish the pending one-time firmware boot first.")
    return {"windows": win[0], "order": order}


def windows_record(number):
    check(re.fullmatch(r"[0-9A-F]{4}", number), "Invalid boot number.")
    return digest(EFIVARS / f"Boot{number}-{GLOBAL}")


def read_firmware(esp):
    state = firmware_snapshot(output("efibootmgr"), esp)
    state["record"] = windows_record(state["windows"])
    return state


def register(disk, esp):
    """Create a distinct record, then append only that number to the unchanged order."""
    before = esp["firmware"]
    check(read_firmware(esp) == before, "The firmware settings changed. Windows remains independently bootable.")
    output("efibootmgr", "--create-only", "--disk", disk, "--part", str(esp["number"]),
           "--label", "Nautical", "--loader", r"\EFI\Nautical\grubx64.efi")
    after = output("efibootmgr")
    added = matches(after, "Nautical", LOADER, esp)
    check(len(added) == 1 and added[0] not in before["order"] and boot_order(after) == before["order"]
          and matches(after, WINDOWS, MICROSOFT, esp) == [before["windows"]]
          and windows_record(before["windows"]) == before["record"],
          "Could not safely append Nautical to the existing firmware boot order.")
    wanted = before["order"] + added
    output("efibootmgr", "--bootorder", ",".join(wanted))
    final = output("efibootmgr")
    check(boot_order(final) == wanted and matches(final, "Nautical", LOADER, esp) == added
          and matches(final, WINDOWS, MICROSOFT, esp) == [before["windows"]]
          and windows_record(before["windows"]) == before["record"],
          "The firmware did not retain the expected boot entries. Check the firmware menu.")


def check_device(esp):
    path = esp["device"]
    info = os.lstat(path)
    check(stat.S_ISBLK(info.st_mode) and info.st_rdev == esp["devnum"],
          "The EFI block device changed outside the expected partition rescan.")
    check(output("blkid", "-p", "-s", "PART_ENTRY_UUID", "-o", "value", path).lower() == esp["guid"],
          "The GPT identifier of the EFI partition changed.")
    check(output("blkid", "-p", "-s", "UUID", "-o", "value", path).upper() == esp["uuid"],
          "The FAT filesystem identifier of the EFI partition changed.")
    result = subprocess.run(["fsck.fat", "-n", path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    check(result.returncode == 0, "The EFI filesystem is not clean. Restart into Windows and check it there.")


@contextmanager
def mounted(esp, *, write=False):
    check_device(esp)
    folder = Path(tempfile.mkdtemp(dir=session(), prefix="efi-"))
    mode = "rw" if write else "ro"
    subprocess.run(["mount", "-t", "vfat", "-o", mode + ",noatime,nodev,nosuid,noexec,umask=0077",
                    esp["device"], folder], check=True)
    try:
        actual = output("findmnt", "-n", "-o", "SOURCE", "--mountpoint", str(folder))
        opts = output("findmnt", "-n", "-o", "OPTIONS", "--mountpoint", str(folder)).split(",")
        check(os.path.samefile(esp["device"], actual) and folder.stat().st_dev == esp["devnum"]
              and mode in opts, "Unexpected EFI mount.")
        yield folder
    finally:
        subprocess.run(["umount", folder], check=True)
        folder.rmdir()


def probe(device, part):
    fs = output("blkid", "-p", "-s", "TYPE", "-o", "value", device)
    version = output("blkid", "-p", "-s", "VERSION", "-o", "value", device)
    volume = output("blkid", "-p", "-s", "UUID", "-o", "value", device).upper()
    check(fs == "vfat" and version == "FAT32" and FAT_ID.fullmatch(volume) and volume != "0000-0000",
          "Windows needs a valid FAT32 EFI partition with a unique volume ID.")
    check(output("lsblk", "-nr", "-o", "UUID").upper().split().count(volume) == 1,
          "Duplicate or unavailable EFI volume ID. Disconnect cloned drives.")
    esp = dict(device=device, number=part.number, guid=part.guid, start=part.start, size=part.size,
               devnum=os.lstat(device).st_rdev, uuid=volume)
    esp["firmware"] = read_firmware(esp)
    with mounted(esp) as folder:
        esp["files"] = check_original(folder)
    return esp


def create_only(folder, loader, files):
    check(check_original(folder) == files, "EFI files changed during installation.")
    application(loader)
    require_space(folder, loader.stat().st_size)
    dest = folder / LOADER
    dest.parent.mkdir(exist_ok=False)
    with loader.open("rb") as source, dest.open("xb") as target:
        shutil.copyfileobj(source, target)
        target.flush()
        os.fsync(target.fileno())
    check(digest(dest) == digest(loader), "Could not verify Nautical's EFI loader.")


def finish(root, disk, esp):
    """No Windows file is a destination. Publish only after all system checks pass."""
    check(read_firmware(esp) == esp["firmware"], "Firmware settings changed during installation.")
    loader = root / "boot/efi" / LOADER
    with mounted(esp, write=True) as folder:
        create_only(folder, loader, esp["files"])
    with mounted(esp) as folder:
        expected = {**esp["files"], "efi/nautical": None, LOADER.casefold(): digest(loader)}
        check(inventory(folder) == expected, "Windows EFI contents could not be verified after installation.")
    register(disk, esp)


@contextmanager
def staging(root):
    """Give grub-install an empty FAT volume. The real ESP stays outside the chroot."""
    scratch = session() / "stage.fat"
    point = root / "boot/efi"
    point.mkdir(exist_ok=True)
    check(point.resolve() == point and not os.path.ismount(point) and not any(point.iterdir()),
          "Expected an empty EFI staging directory on the new boot filesystem.")
    with scratch.open("xb") as fp:
        fp.truncate(96*MIB)
    subprocess.run(["mkfs.fat", "-F", "32", scratch], check=True)
    subprocess.run(["mount", "-t", "vfat", "-o", "loop,nosuid,nodev,noexec,umask=0077", scratch, point],
                   check=True)
    try:
        yield
    finally:
        subprocess.run(["umount", point], check=True)
        scratch.unlink()


def configure_menu(root, esp):
    (root / "boot/grub").mkdir(parents=True, exist_ok=True)
    volume = esp["uuid"]
    check(FAT_ID.fullmatch(volume), "Invalid Windows FAT volume ID.")
    path = root / "etc/grub.d/10_windows_nautical"
    with path.open("x") as f:
        f.write("""#!/bin/sh
cat <<'END_WINDOWS'
menuentry 'Windows Boot Manager' --class windows --id nautical-windows {
    insmod part_gpt
    insmod fat
    insmod chain
    if search --no-floppy --fs-uuid --set=win """ + volume + """; then
        chainloader ($win)/EFI/Microsoft/Boot/bootmgfw.efi
    else
        echo 'Windows EFI volume unavailable. Select Windows Boot Manager in the firmware menu.'
        sleep 8
    fi
}
END_WINDOWS
""")
    path.chmod(0o755)
    with (root / "etc/default/grub").open("a") as f:
        f.write("\nGRUB_TIMEOUT_STYLE=menu\nGRUB_TIMEOUT=12\n")
    with (root / "etc/fstab").open("a") as f:
        f.write(f"\nUUID={volume} /boot/efi vfat ro,nosuid,nodev,noexec,umask=0077 0 0\n")


def verify_menu(root, esp):
    cfg = (root / "boot/grub/grub.cfg").read_text()
    check(cfg.count("menuentry 'Windows Boot Manager' --class windows --id nautical-windows {") == 1
          and f'--set=win {esp["uuid"]}; then' in cfg and "chainloader ($win)/" + MICROSOFT in cfg,
          "GRUB did not include Windows Boot Manager.")
    mounts = [line.split() for line in (root / "etc/fstab").read_text().splitlines()
              if line and not line.startswith("#")]
    check([row for row in mounts if len(row) >= 2 and row[1] == "/boot/efi"]
          == [["UUID=" + esp["uuid"], "/boot/efi", "vfat", "ro,nosuid,nodev,noexec,umask=0077", "0", "0"]],
          "The shared EFI filesystem must remain read-only on Nautical.")
