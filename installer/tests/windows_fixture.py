#!/usr/bin/env python3
"""Create a fresh sparse raw QEMU witness file on Linux.

It has valid primary and backup GPTs with a typical Windows partition layout,
plus *synthetic* FAT and NTFS boot sectors. It contains no Windows software or
mountable user data. Check the guest's QMP block counters for actual writes.
"""
import argparse
import os
from pathlib import Path
import struct
import sys
from uuid import UUID, uuid5
import zlib

SECTOR = 512
MIB = 1024**2 // SECTOR
SECTORS = 96 * 1024 * MIB
DISK_ID = UUID("354a54ff-7026-4daf-aa57-39638d56d159")
FIRST = MIB
MSR = FIRST + 260 * MIB
WINDOWS = MSR + 16 * MIB
RECOVERY = SECTORS - 1025 * MIB
LAYOUT = (
    ("c12a7328-f81f-11d2-ba4b-00a0c93ec93b", FIRST, MSR - 1, 0, "EFI system partition"),
    ("e3c9e316-0b5c-4db8-817d-f92df00215ae", MSR, WINDOWS - 1, 0, "Microsoft reserved partition"),
    ("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7", WINDOWS, RECOVERY - 1, 0, "Basic data partition"),
    ("de94bba4-06d1-4d40-a16a-bfd50179d6ac", RECOVERY, SECTORS - MIB - 1,
     0x8000000000000001, "Windows RE tools"),
)


def header(current, backup, table, crc):
    data = bytearray(SECTOR)
    struct.pack_into("<8sIIIIQQQQ16sQIII", data, 0, b"EFI PART", 0x10000, 92, 0, 0,
                     current, backup, 34, SECTORS - 34, DISK_ID.bytes_le, table, 128, 128, crc)
    struct.pack_into("<I", data, 16, zlib.crc32(data[:92]))
    return data


def bootsector(start, end, *, fat=False):
    data = bytearray(SECTOR)
    data[:11] = b"\xeb\x58\x90MSDOS5.0" if fat else b"\xeb\x52\x90NTFS    "
    struct.pack_into("<HBH", data, 11, SECTOR, 1 if fat else 8, 32 if fat else 0)
    data[21] = 0xF8
    struct.pack_into("<HHI", data, 24, 63, 255, start)
    if fat:
        data[16] = 2
        struct.pack_into("<II", data, 32, end - start + 1, 4096)
        struct.pack_into("<IHH", data, 44, 2, 1, 6)
        data[66] = 0x29
        data[71:90] = b"SYSTEM     FAT32   "
    else:
        struct.pack_into("<QQQ", data, 40, end - start, 4, 16)
        data[64] = 0xF6
        data[68] = 1
    data[510:] = b"\x55\xaa"
    return data


def extents():
    mbr = bytearray(SECTOR)
    struct.pack_into("<B3sB3sII", mbr, 446, 0, b"\x00\x02\x00", 0xEE, b"\xff"*3, 1, SECTORS-1)
    mbr[510:] = b"\x55\xaa"
    entries = bytearray(128 * 128)
    for i, (kind, start, end, flags, name) in enumerate(LAYOUT):
        struct.pack_into("<16s16sQQQ72s", entries, i * 128, UUID(kind).bytes_le,
                         uuid5(DISK_ID, name).bytes_le, start, end, flags, name.encode("utf-16le"))
    crc = zlib.crc32(entries)
    yield 0, mbr
    yield 1, header(1, SECTORS - 1, 2, crc)
    yield 2, entries
    yield FIRST, bootsector(FIRST, MSR - 1, fat=True)
    yield WINDOWS, bootsector(WINDOWS, RECOVERY - 1)
    yield RECOVERY, bootsector(RECOVERY, SECTORS - MIB - 1)
    yield SECTORS - 33, entries
    yield SECTORS - 1, header(SECTORS - 1, 1, SECTORS - 33, crc)


def create(path):
    if not sys.platform.startswith("linux"):
        raise SystemExit("Use a sparse-file capable Linux filesystem.")
    if path.suffix != ".img" or "," in str(path) or path.exists() or path.is_symlink():
        raise SystemExit("Supply a new regular .img file in a scratch directory.")
    # Exclusive creation prevents following a pre-existing file or device.
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as disk:
        for sector, data in extents():
            disk.seek(SECTOR * sector)
            disk.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    create(args.path)
    print(f"Attach this synthetic disk with --witness {args.path.absolute()}")
