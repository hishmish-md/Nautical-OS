#!/usr/bin/python -ISB
"""Build or verify an isolated, bootable EFI second-disk witness for Nautical QA."""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

MIB = 1024**2
SECTOR = 512
SIZE = 96 * 1024 * MIB
IMAGE = "witness.img"
MANIFEST = "fingerprint.json"
DISK_ID = uuid.uuid5(uuid.NAMESPACE_URL, "urn:nautical:qa:uefi-witness:v1")
EFI = "EFI/BOOT/BOOTX64.EFI"
MARKER = "EFI/Microsoft/Boot/bootmgfw.efi"
MESSAGE = "NAUTICAL QA - SECOND VIRTUAL DISK BOOTED"
# Byte offsets use half-open intervals. Both the Windows-style partitions
# and the fixed GPT disk identifier are synthetic.
ESP_END = 261 * MIB
DATA = ESP_END + 16 * MIB
RECOVERY = SIZE - 1025 * MIB
LAYOUT = (
    ("c12a7328-f81f-11d2-ba4b-00a0c93ec93b", MIB, ESP_END, "EFI System (QA)", 0),
    ("e3c9e316-0b5c-4db8-817d-f92df00215ae", ESP_END, DATA, "Microsoft reserved (MSR)", 0),
    ("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7", DATA, RECOVERY, "Synthetic NTFS placeholder", 0),
    ("de94bba4-06d1-4d40-a16a-bfd50179d6ac", RECOVERY, SIZE - MIB, "Recovery (QA)", (1 << 63) | 1),
)
RANGES = (
    ("protective-mbr-and-primary-gpt", 0, MIB),
    ("fat32-efi", MIB, ESP_END),
    ("msr", ESP_END, DATA),
    ("data-start", DATA, DATA + MIB),
    ("data-end", RECOVERY - MIB, RECOVERY),
    ("recovery-start", RECOVERY, RECOVERY + MIB),
    ("recovery-end", SIZE - 2 * MIB, SIZE - MIB),
    ("backup-gpt", SIZE - MIB, SIZE),
)
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def check(ok, message):
    if not ok:
        raise ValueError(message)


def enter(path, create):
    """Pin each directory, refusing symlink parents and every pre-existing build destination."""
    check(os.geteuid() != 0, "Run as an ordinary user.")
    path = Path.cwd() / path
    check(path.anchor == "/" and len(path.parts) >= 3 and ".." not in path.parts
          and path.parts[1] not in ("proc", "sys", "dev") and "," not in str(path)
          and str(path).isprintable(), "Use a dedicated directory under an existing scratch parent.")
    fd = os.open("/", DIR)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        if create:
            os.mkdir(path.name, 0o700, dir_fd=fd)
        selected = os.open(path.name, DIR, dir_fd=fd)
        try:
            info = os.fstat(selected)
            check(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
                  "Use the private, user-owned fixture directory created by this tool.")
            os.fchdir(selected)
        finally:
            os.close(selected)
    finally:
        os.close(fd)
    return path


def regular(name):
    probe = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(probe)
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
              and not info.st_mode & 0o022, "Expected an ordinary, private, single-link file.")
        return info
    finally:
        os.close(probe)


def run(*args, data=None, descriptors=()):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "TMPDIR": os.getcwd(), "LC_ALL": "C", "TZ": "UTC"}
    result = subprocess.run(args, input=data or b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=env, pass_fds=descriptors, timeout=120)
    check(result.returncode == 0, f"{args[0]} failed. {result.stderr.decode(errors='replace')[-300:]}")
    return result.stdout


def gpt():
    lines = ["label: gpt", "label-id: " + str(DISK_ID), "unit: sectors", ""]
    for kind, start, end, name, flags in LAYOUT:
        attr = ', attrs="RequiredPartition GUID:63"' if flags else ""
        lines.append(f'start={start // SECTOR}, size={(end-start) // SECTOR}, type={kind}, '
                     f'uuid={uuid.uuid5(DISK_ID, name)}, name="{name}"{attr}')
    regular(IMAGE)
    run("sfdisk", "--quiet", "--no-reread", "--no-tell-kernel", "--wipe", "never",
        "--wipe-partitions", "never", IMAGE, data=("\n".join(lines) + "\n").encode())
    run("sfdisk", "--verify", IMAGE)


def placeholder(start, end, name):
    """NTFS-shaped sector with geometry and a label. No filesystem or Windows code."""
    data = bytearray(SECTOR)
    data[:11] = b"\xeb\x52\x90NTFS    "
    struct.pack_into("<HB", data, 11, SECTOR, 8)
    data[21] = 0xF8
    struct.pack_into("<HHI", data, 24, 63, 255, start // SECTOR)
    struct.pack_into("<QQQ", data, 40, (end-start) // SECTOR - 1, 4, 16)
    data[64], data[68] = 0xF6, 1
    data[72:80] = uuid.uuid5(DISK_ID, name).bytes[:8]
    mark = ("NAUTICAL QA ONLY - " + name).encode()
    data[256:256 + len(mark)] = mark
    data[510:] = b"\x55\xaa"
    return data


def image_digest(data):
    start = int.from_bytes(data[60:64], "little")
    check(data[:2] == b"MZ" and data[start:start+6] == b"PE\0\0\x64\x86"
          and data[start+24:start+26] == b"\x0b\x02" and data[start+92:start+94] == b"\x0a\x00",
          "Expected a GRUB x86-64 EFI application.")
    return hashlib.sha256(data).hexdigest()


def make_esp():
    with open("esp.img", "xb") as esp:
        esp.truncate(ESP_END - MIB)
    regular("esp.img")
    run("mkfs.fat", "--invariant", "-F", "32", "-h", str(MIB // SECTOR),
        "-n", "WITNESS", "-i", "4E415554", "esp.img")
    run("mmd", "-i", "esp.img", "::/EFI", "::/EFI/BOOT", "::/EFI/Microsoft", "::/EFI/Microsoft/Boot")
    hashes = {}
    for stem, route in (("fallback", EFI), ("marker", MARKER)):
        config = f"""set pager=0
if serial --unit=0 --speed=115200; then
    terminal_output console serial
fi
set color_normal=white/blue
clear
echo
echo '  ================================================================'
echo '     {MESSAGE}'
echo '  ================================================================'
echo
echo '     Disk     NAUTICAL-WITNESS-02'
echo '     Path     {route}'
echo
echo '     Synthetic fixture only. No operating system loaded.'
echo '     Capture this screen or COM1, then power off the test VM.'
echo
sleep 3600
halt
"""
        cfg, binary = stem + ".cfg", stem + ".efi"
        with open(cfg, "x", encoding="ascii") as source:
            source.write(config)
        modules = "normal echo sleep halt serial terminal"
        run("grub-mkstandalone", "-O", "x86_64-efi", "--fonts=", "--themes=", "--locales=",
            "--modules=" + modules, "--install-modules=" + modules + " memdisk tar configfile",
            "-o", binary, "boot/grub/grub.cfg=" + cfg)
        regular(binary)
        hashes[route] = image_digest(Path(binary).read_bytes())
        run("mcopy", "-i", "esp.img", binary, "::/" + route)
    return hashes


def put(fd, offset, data):
    check(0 <= offset <= SIZE - len(data) and os.pwrite(fd, data, offset) == len(data), "Short image write.")


def build():
    with open(IMAGE, "xb") as disk:
        fd = disk.fileno()
        disk.truncate(SIZE)
        check(os.fstat(fd).st_blocks * 512 < MIB, "Use a filesystem supporting sparse files.")
        gpt()
        expected = make_esp()
        with open("esp.img", "rb") as esp:
            zeros = bytes(MIB)
            for offset in range(MIB, ESP_END, MIB):
                chunk = esp.read(MIB)
                check(len(chunk) == MIB, "Short FAT32 read.")
                if chunk != zeros:
                    put(fd, offset, chunk)
        for _, start, end, name, _ in LAYOUT[2:]:
            sector = placeholder(start, end, name)
            put(fd, start, sector)
            put(fd, end - SECTOR, sector)
        os.fsync(fd)
    return expected


def check_gpt(fd):
    mbr = os.pread(fd, SECTOR, 0)
    check(mbr[450] == 0xEE and mbr[510:] == b"\x55\xaa", "Invalid protective MBR.")
    last = SIZE // SECTOR - 1
    expected = bytearray(128 * 128)
    for index, (kind, start, end, name, flags) in enumerate(LAYOUT):
        struct.pack_into("<16s16sQQQ72s", expected, 128 * index, uuid.UUID(kind).bytes_le,
                         uuid.uuid5(DISK_ID, name).bytes_le, start // SECTOR, end // SECTOR - 1,
                         flags, name.encode("utf-16le"))
    for current, alternate, position in ((1, last, 2), (last, 1, last - 32)):
        header = bytearray(os.pread(fd, 92, current * SECTOR))
        crc, = struct.unpack_from("<I", header, 16)
        struct.pack_into("<I", header, 16, 0)
        check(header[:8] == b"EFI PART" and zlib.crc32(header) == crc
              and struct.unpack_from("<QQ", header, 24) == (current, alternate)
              and header[56:72] == DISK_ID.bytes_le
              and struct.unpack_from("<QIII", header, 72) == (position, 128, 128, zlib.crc32(expected))
              and os.pread(fd, len(expected), position * SECTOR) == expected,
              "Primary or backup GPT checksum or layout mismatch.")


def gap(fd, start, end):
    """The only un-hashed ranges are zero-filled holes. Catch new writes there too."""
    while start < end:
        try:
            first = os.lseek(fd, start, os.SEEK_DATA)
        except OSError as error:
            if error.errno == errno.ENXIO:
                return
            raise
        if first >= end:
            break
        stop = min(end, os.lseek(fd, first, os.SEEK_HOLE))
        check(first < stop <= first + 16 * MIB and os.pread(fd, stop-first, first) == bytes(stop-first),
              "Unexpected data or unsupported sparse extent in a placeholder partition.")
        start = stop


def fingerprint():
    original = regular(IMAGE)
    check(original.st_size == SIZE and original.st_blocks * 512 < 512 * MIB,
          "Expected the sparse 96 GiB witness image.")
    ranges = {}
    fd = os.open(IMAGE, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        check(os.path.samestat(original, os.fstat(fd)), "The selected image changed.")
        check_gpt(fd)
        previous = 0
        for name, start, end in RANGES:
            gap(fd, previous, start)
            digest = hashlib.sha256()
            for offset in range(start, end, MIB):
                chunk = os.pread(fd, MIB, offset)
                check(len(chunk) == MIB, "Unexpected end of disk.")
                digest.update(chunk)
            ranges[name] = {"offset": start, "bytes": end - start, "sha256": digest.hexdigest()}
            previous = end
        # Point mtools at the already checked regular file descriptor. Never
        # make it re-resolve an operator-supplied path while inspecting the ESP.
        efi = {route: image_digest(run("mcopy", "-i", f"/proc/self/fd/{fd}@@{MIB}",
                                      "::/" + route, "-", descriptors=(fd,)))
               for route in (EFI, MARKER)}
    finally:
        os.close(fd)
    final = regular(IMAGE)
    check(os.path.samestat(original, final) and original.st_ctime_ns == final.st_ctime_ns
          and original.st_mtime_ns == final.st_mtime_ns, "Witness image changed during verification.")
    result = {"schema": "nautical-efi-witness-v1", "image": IMAGE, "logical_bytes": SIZE,
              "sector_bytes": SECTOR, "disk_guid": str(DISK_ID), "efi_sha256": efi,
              "partitions": [{"name": name, "type": kind, "offset": start, "bytes": end-start}
                             for kind, start, end, name, _ in LAYOUT],
              "zero_checked_sparse_gaps": True, "ranges": ranges}
    payload = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    result["fingerprint_sha256"] = hashlib.sha256(payload).hexdigest()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("build", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--expect", help="Require a previously recorded fingerprint SHA-256")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        creating = args.action == "build"
        check(not creating or args.expect is None, "--expect is for verify only.")
        root = enter(args.directory, creating)
        if creating:
            with tempfile.TemporaryDirectory(dir=".", prefix=".work-") as temporary:
                destination = os.open(".", DIR)
                try:
                    os.chdir(temporary)
                    expected = build()
                    result = fingerprint()
                    check(result["efi_sha256"] == expected, "FAT32 boot marker copy mismatch.")
                    with open(MANIFEST, "x", encoding="ascii") as output:
                        json.dump(result, output, sort_keys=True, indent=2)
                        output.write("\n")
                        output.flush()
                        os.fsync(output.fileno())
                    for name in (IMAGE, MANIFEST):
                        os.link(name, name, dst_dir_fd=destination, follow_symlinks=False)
                    os.fsync(destination)
                finally:
                    os.fchdir(destination)
                    os.close(destination)
        else:
            info = regular(MANIFEST)
            check(info.st_size <= 65536, "Invalid fingerprint size.")
            with os.fdopen(os.open(MANIFEST, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
                check(os.path.samestat(info, os.fstat(source.fileno())), "Manifest changed during validation.")
                saved = json.loads(source.read(65537))
            result = fingerprint()
            check(saved == result, "Witness fingerprint mismatch.")
            check(args.expect is None or args.expect == result["fingerprint_sha256"],
                  "The externally recorded fingerprint differs.")
        print(json.dumps({"ok": True, "action": args.action, "image": str(root / IMAGE),
                          "fingerprint_sha256": result["fingerprint_sha256"],
                          "allocated_bytes": regular(IMAGE).st_blocks * 512,
                          "hashed_bytes": sum(r["bytes"] for r in result["ranges"].values())}))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError, struct.error) as error:
        print(json.dumps({"ok": False, "error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
