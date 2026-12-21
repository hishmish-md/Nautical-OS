"""Inspect and rehearse an append-only GPT edit. No filesystem resize operations."""
import hashlib
import os
import struct
import subprocess
import uuid
import zlib
from dataclasses import dataclass

from disk_guard import GIB, MINIMUM_GIB, InstallError, check

MIB = 1024**2
ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
MSR = "e3c9e316-0b5c-4db8-817d-f92df00215ae"
DATA = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
WINRE = "de94bba4-06d1-4d40-a16a-bfd50179d6ac"
LINUX = "0fc63daf-8483-4772-8e79-3d69d8477de4"
MIN_GIB = MINIMUM_GIB["none"]
BOOT_BYTES = 2 * GIB
HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")
ENTRY = struct.Struct("<16s16sQQQ72s")


@dataclass(frozen=True)
class Part:
    number: int
    start: int
    size: int
    kind: str
    guid: str
    raw: bytes


@dataclass(frozen=True)
class Table:
    size: int
    sector: int
    guid: str
    first: int
    last: int
    parts: tuple
    primary: bytes
    backup: bytes

    def digest(self):
        return hashlib.sha256(self.primary + self.backup).hexdigest()


def read_gpt(fd, size, sector):
    """Accept only an intact, standard Windows GPT with two consistent copies."""
    check(sector in (512, 4096) and size >= MIN_GIB * GIB and size % sector == 0,
          "Unsupported disk geometry.")
    end = size // sector - 1
    count = 128
    area = count * ENTRY.size // sector

    def read(lba, blocks=1):
        raw = os.pread(fd, blocks * sector, lba * sector)
        check(len(raw) == blocks * sector, "Could not read the complete partition table.")
        return raw

    mbr = read(0)
    check(mbr[510:512] == b"\x55\xaa" and mbr[446] == 0 and mbr[450] == 0xee
          and struct.unpack_from("<II", mbr, 454) == (1, min(end, 0xffffffff))
          and not any(mbr[462:510]), "A standard protective MBR is required. No hybrid disks.")

    def header(current, other, pos):
        raw = read(current)
        magic, rev, n, crc, reserved, this, peer, lo, hi, guid, lba, slots, stride, checksum = HEADER.unpack_from(raw)
        check((magic, rev, n, reserved, this, peer, lba, slots, stride)
              == (b"EFI PART", 0x10000, HEADER.size, 0, current, other, pos, count, ENTRY.size)
              and 2 + area <= lo <= hi < end - area and any(guid)
              and zlib.crc32(raw[:16] + bytes(4) + raw[20:n]) == crc,
              "Invalid or unsupported GPT header. Repair it in Windows before installing.")
        entries = read(pos, area)
        check(zlib.crc32(entries) == checksum, "Damaged GPT partition array.")
        return raw, (lo, hi, guid, entries)

    primary, main = header(1, end, 2)
    backup, mirror = header(end, 1, end - area)
    check(main == mirror, "The primary and backup partition tables disagree.")
    lo, hi, guid, entries = main
    parts = []
    seen = {guid}
    for i in range(count):
        raw = entries[i*ENTRY.size:(i+1)*ENTRY.size]
        if not any(raw):
            continue
        kind, ident, start, stop, _, _ = ENTRY.unpack(raw)
        check(any(kind) and any(ident) and ident not in seen and lo <= start <= stop <= hi,
              "Invalid, stale or duplicate GPT entry.")
        seen.add(ident)
        parts.append(Part(i + 1, start, stop - start + 1, str(uuid.UUID(bytes_le=kind)),
                          str(uuid.UUID(bytes_le=ident)), raw))
    ordered = sorted(parts, key=lambda p: p.start)
    check(all(a.start + a.size <= b.start for a, b in zip(ordered, ordered[1:])),
          "Overlapping partitions cannot be used.")
    return Table(size, sector, str(uuid.UUID(bytes_le=guid)), lo, hi, tuple(parts),
                 mbr + primary + entries, entries + backup)


def windows_layout(table):
    parts = table.parts
    check(len(parts) <= 126 and all(p.number == n for n, p in enumerate(parts, 1)),
          "This partition numbering cannot be safely extended.")
    check(all(p.kind in (ESP, MSR, DATA, WINRE) for p in parts),
          "Only a standard Windows GPT layout is supported. Other systems or OEM partitions were found.")
    esps = [p for p in parts if p.kind == ESP]
    data = [p for p in parts if p.kind == DATA]
    check(len(esps) == 1 and len(data) >= 1 and sum(p.kind == MSR for p in parts) == 1,
          "A Windows disk with one EFI partition, one Microsoft reserved partition and Windows data is required.")
    check(64 * MIB <= esps[0].size * table.sector <= 2 * GIB, "Unsupported Windows EFI partition size.")
    return esps[0], data


def available(table):
    """Never count space inside a partition. Allow Windows Recovery after C:."""
    _, data = windows_layout(table)
    align = MIB // table.sector
    gaps = []
    for part in data:
        first = ((part.start + part.size + align - 1) // align) * align
        limit = min([p.start for p in table.parts if p.start > part.start] + [table.last + 1])
        gib = (limit - first) * table.sector // GIB
        if gib >= MIN_GIB:
            gaps.append((first, gib))
    check(gaps, f"No suitable unallocated space. In Windows Disk Management shrink C: by at least "
          f"{MIN_GIB * 1024} MB and leave the space unallocated. Free space inside C: does not count.")
    check(len(gaps) == 1, "Multiple suitable free areas found. Cannot safely identify the intended one.")
    return gaps[0]


def plan(table, gib):
    start, capacity = available(table)
    check(type(gib) is int and MIN_GIB <= gib <= capacity, "The selected size is outside the free area.")
    boot = BOOT_BYTES // table.sector
    return [
        dict(number=len(table.parts) + 1, start=start, size=boot, guid=str(uuid.uuid4()), name="Nautical boot"),
        dict(number=len(table.parts) + 2, start=start + boot, size=gib * GIB // table.sector - boot,
             guid=str(uuid.uuid4()), name="Nautical root"),
    ]


def validate_plan(table, additions):
    check(isinstance(additions, list) and len(additions) == 2, "Incomplete storage plan.")
    total = sum(p["size"] for p in additions) * table.sector
    expected = plan(table, total // GIB)
    used = {p.guid for p in table.parts} | {table.guid}
    for actual, required in zip(additions, expected):
        key = actual["guid"]
        check(str(uuid.UUID(key)) == key and uuid.UUID(key).version == 4 and key not in used,
              "Invalid new partition ID.")
        used.add(key)
        check(actual == dict(required, guid=key) and all(type(actual[k]) is int for k in ("start", "size", "number")),
              "The requested partitions do not match the free space.")


def check_result(before, after, additions):
    validate_plan(before, additions)
    check((before.size, before.sector, before.guid, before.first, before.last, before.primary[:446])
          == (after.size, after.sector, after.guid, after.first, after.last, after.primary[:446])
          and after.parts[:len(before.parts)] == before.parts and len(after.parts) == len(before.parts) + 2,
          "The partition editor did not preserve the disk and every original GPT entry.")
    for part, item in zip(after.parts[-2:], additions):
        check((part.number, part.start, part.size, part.kind, part.guid)
              == (item["number"], item["start"], item["size"], LINUX, item["guid"]),
              "The partition editor returned an unexpected partition.")


def append(fd, table, additions):
    """Use an already pinned descriptor. Never run sfdisk without --append."""
    validate_plan(table, additions)
    check(read_gpt(fd, table.size, table.sector) == table, "The GPT changed before writing.")
    script = "".join(f'start={a["start"]},size={a["size"]},type={LINUX},uuid={a["guid"]},name="{a["name"]}"\n'
                     for a in additions)
    result = subprocess.run(["sfdisk", "--append", "--wipe=never", "--wipe-partitions=never",
                             "--sector-size", str(table.sector), "--lock=no", f"/proc/self/fd/{fd}"],
                            pass_fds=(fd,), input=script, capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise InstallError("Could not append the two Nautical partitions. No formatting was attempted.\n"
                           + result.stderr[-500:])
    os.fsync(fd)
    after = read_gpt(fd, table.size, table.sector)
    check_result(table, after, additions)
    return after


def rehearse(table, additions):
    """Run the exact edit on a sparse memory file with both original GPTs first."""
    with os.fdopen(os.memfd_create("nautical-gpt-check"), "r+b") as stream:
        fd = stream.fileno()
        os.ftruncate(fd, table.size)
        os.pwrite(fd, table.primary, 0)
        os.pwrite(fd, table.backup, table.size - len(table.backup))
        return append(fd, table, additions)
