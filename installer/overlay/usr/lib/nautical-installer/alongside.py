"""Create only the reviewed partitions in Windows-prepared unallocated space."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

import alongside_gpt as gpt
import alongside_efi as efi
from disk_guard import DRIVE, GIB, InstallError, check, check_firmware, identity, output, session

BLOCK = Path("/sys/class/block")


def part_node(node, number):
    check(DRIVE.fullmatch(node) and 1 <= number <= 128, "Invalid partition identity.")
    return node + ("p" if node[-1].isdigit() else "") + str(number)


def check_disk(disk):
    node = disk["node"]
    info = os.lstat(node)
    block = BLOCK / Path(node).name
    check(DRIVE.fullmatch(node) and stat.S_ISBLK(info.st_mode) and info.st_rdev == disk["devnum"]
          and int((block / "diskseq").read_text()) == disk["diskseq"]
          and int((block / "size").read_text()) * 512 == disk["size"]
          and int((block / "queue/logical_block_size").read_text()) == disk["sector"],
          "The selected physical disk has changed.")


@contextmanager
def disk_handle(disk, *, writing=False):
    import fcntl
    check_disk(disk)
    fd = os.open(disk["node"], (os.O_RDWR if writing else os.O_RDONLY) | os.O_NOFOLLOW)
    try:
        check(os.fstat(fd).st_rdev == disk["devnum"], "The device changed while opening the disk.")
        if writing:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_disk(disk)
        table = gpt.read_gpt(fd, disk["size"], disk["sector"])
        check(table.guid == disk["ptuuid"].lower(), "Disk GUID mismatch.")
        yield fd, table
    finally:
        os.close(fd)


def verify_partition(disk, part):
    node = part_node(disk["node"], part.number)
    block = BLOCK / Path(node).name
    parent = BLOCK / Path(disk["node"]).name
    info = os.lstat(node)
    check(stat.S_ISBLK(info.st_mode) and block.resolve().parent == parent.resolve()
          and (block / "dev").read_text().strip() == f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
          and int((block / "partition").read_text()) == part.number
          and int((block / "start").read_text()) * 512 == part.start * disk["sector"]
          and int((block / "size").read_text()) * 512 == part.size * disk["sector"]
          and output("lsblk", "-dnro", "PARTUUID", node).lower() == part.guid,
          "Kernel partition information does not match the reviewed GPT.")
    return node


def check_unused(fd, sector, additions):
    for item in additions:
        result = subprocess.run(["blkid", "-p", "-O", str(item["start"] * sector),
                                 "-S", str(item["size"] * sector), f"/proc/self/fd/{fd}"],
                                pass_fds=(fd,), capture_output=True, timeout=20)
        check(result.returncode == 2 and not result.stdout and not result.stderr,
              "A disk signature or read error was found inside the proposed space. Nothing was formatted.")


def inspect(disk):
    check_firmware()
    for tool in ("sfdisk", "blkid", "efibootmgr", "fsck.fat", "mount", "umount", "mkfs.fat",
                 "mkfs.ext4", "mkfs.btrfs", "udevadm", "zenity"):
        check(shutil.which(tool), "A required tool is missing: " + tool)
    check(disk["pttype"] == "gpt" and disk["windows_protected"], "A Windows UEFI/GPT disk is required.")
    check(disk["serial"] or disk["wwn"], "Cannot identify this drive by hardware ID.")
    with disk_handle(disk) as (_, table):
        first, capacity = gpt.available(table)
        esp, data = gpt.windows_layout(table)
        for part in table.parts:
            verify_partition(disk, part)
        for part in data:
            fs = output("lsblk", "-dnro", "FSTYPE", part_node(disk["node"], part.number))
            check(fs.lower() in ("ntfs", "bitlocker", "bitlocker2"),
                  "Unrecognized Windows data partition. No partitions will be changed.")
        info = efi.probe(part_node(disk["node"], esp.number), esp)
        return dict(disk=disk, capacity=capacity, first=first, original=table.digest(), esp=info)


def prepare(review, gib):
    disk = review["disk"]
    with disk_handle(disk) as (fd, table):
        check(table.digest() == review["original"], "The partition table changed during review.")
        additions = gpt.plan(table, gib)
        check_unused(fd, table.sector, additions)
        edited = gpt.rehearse(table, additions)
    return dict(review=review, gib=gib, additions=additions, expected=edited.digest())


def verify_new(state):
    """Repeat the full partition-table and device checks after each device rescan."""
    disk = state["review"]["disk"]
    with disk_handle(disk) as (_, table):
        check(table.digest() == state["expected"], "The GPT differs from the tested installation plan.")
        for part in table.parts:
            verify_partition(disk, part)
        return table.parts[-2:]


def refresh_esp(state):
    """Allow only the kernel partition number mapping to change during GPT rescan.

    An NVMe rescan can assign a new minor to the *same* partition. Bind to
    that number once, before formatting, while the reviewed disk is pinned.
    Retain the original review in alongside.json for comparison.
    """
    review = state["review"]
    disk, previous = review["disk"], review["esp"]
    with disk_handle(disk) as (_, table):
        check(table.digest() == state["expected"], "Unexpected partition table after the disk rescan.")
        candidates = [p for p in table.parts if p.kind == gpt.ESP]
        check(len(candidates) == 1, "Expected exactly one original EFI partition.")
        part = candidates[0]
        check((part.number, part.guid, part.start, part.size) ==
              (previous["number"], previous["guid"], previous["start"], previous["size"]),
              "The EFI partition no longer matches the reviewed GPT.")
        node = verify_partition(disk, part)
        check(node == previous["device"], "The selected EFI device path changed.")
        fresh = efi.probe(node, part)
        check(fresh == dict(previous, devnum=fresh["devnum"]),
              "The Windows EFI files, volume, or firmware entry changed during partitioning.")
        check_disk(disk)
        return fresh


def settle():
    subprocess.run(["udevadm", "settle", "--timeout=30"], check=True, timeout=35)


def create_filesystems(state):
    disk = state["review"]["disk"]
    entries = []
    for i, (mount, fs, cmd) in enumerate((
        ("/boot", "ext4", ["mkfs.ext4", "-q", "-E", "nodiscard", "-L", "NauticalBoot"]),
        ("/", "btrfs", ["mkfs.btrfs", "-q", "-K", "-L", "Nautical"]),
    )):
        settle()
        # Reject mounted devices or any active holder before formatting. No force flags.
        current = identity(disk["node"], gpt.MIN_GIB)
        check(current["diskseq"] == disk["diskseq"], "The disk was replaced.")
        part = verify_new(state)[i]
        check(part.kind == gpt.LINUX and part.guid == state["additions"][i]["guid"],
              "Only newly appended Linux partitions may be formatted.")
        node = verify_partition(disk, part)
        with os.fdopen(os.open(node, os.O_RDONLY | os.O_NOFOLLOW), "rb") as pinned:
            fd = pinned.fileno()
            check(os.fstat(fd).st_rdev == os.stat(verify_partition(disk, part)).st_rdev,
                  "The partition was replaced.")
            path = f"/proc/self/fd/{fd}"
            probe = subprocess.run(["blkid", "-p", "-s", "TYPE", "-s", "PTTYPE", "-o", "value", path], pass_fds=(fd,), capture_output=True, timeout=20)
            check(probe.returncode in (0, 2) and not probe.stdout and not probe.stderr,
                  "The new partition is not blank. Refusing to format it.")
            subprocess.run([*cmd, path], pass_fds=(fd,), check=True, timeout=180)
        settle()
        check(output("blkid", "-p", "-s", "TYPE", "-o", "value", node) == fs,
              "Could not verify a new filesystem.")
        uid = output("blkid", "-p", "-s", "UUID", "-o", "value", node)
        entries.append(dict(device=node, mountPoint=mount, claimed=True, fs=fs, fsName=fs, uuid=uid))
    verify_new(state)
    return entries


def apply(storage, progress):
    folder = session()
    state = json.loads((folder / "alongside.json").read_text())
    review = state["review"]
    disk = review["disk"]
    profile = json.loads((folder / "verified.json").read_text())["profile"]
    check(profile == "none", "Alongside mode accepts the Desktop image with on-demand models only.")
    check(not storage.value("partitions") and not json.loads((folder / "disks.json").read_text()),
          "The whole-disk partitioner must be disabled.")
    from alongside_ui import confirm
    confirm(state)
    settle()
    current = identity(disk["node"], gpt.MIN_GIB)
    check(current == disk and inspect(current) == review, "Windows, firmware or disk layout changed. Restart setup.")
    progress(0.1)
    with disk_handle(disk, writing=True) as (fd, table):
        check(table.digest() == review["original"], "Disk layout changed. Restart setup.")
        additions = state["additions"]
        check_unused(fd, table.sector, additions)
        check(gpt.rehearse(table, additions).digest() == state["expected"], "Partition rehearsal differs.")
        # Claim exactly one attempt, then recheck all busy/live conditions before the first write.
        (folder / "append.started").touch(exist_ok=False)
        check(identity(disk["node"], gpt.MIN_GIB) == disk, "Target disk is no longer idle.")
        edited = gpt.append(fd, table, additions)
        check(edited.digest() == state["expected"], "Unexpected GPT after append. No formatting attempted.")
    settle()
    review["esp"] = refresh_esp(state)
    progress(0.4)
    entries = create_filesystems(state)
    with (folder / "confirmed.json").open("x") as stream:
        json.dump(dict(node=disk["node"], alongside=state, partitions=entries), stream)
    storage.insert("partitions", entries)
    storage.insert("partitionChoices", {"swap": "none"})
    storage.insert("firmwareType", "efi")
    storage.insert("efiSystemPartition", "/boot/efi")
    progress(1.0)


def volumes(confirmed, partitions):
    state = confirmed["alongside"]
    disk = state["review"]["disk"]
    parts = verify_new(state)
    check(len(partitions) == len(confirmed["partitions"]) == 2 and confirmed["node"] == disk["node"],
          "Unexpected partition selection in alongside mode.")
    selected = {}
    for actual, wanted, part, point, fs in zip(partitions, confirmed["partitions"], parts,
                                              ("/boot", "/"), ("ext4", "btrfs")):
        node = verify_partition(disk, part)
        check(actual == wanted and actual["claimed"] and actual["device"] == node
              and actual["mountPoint"] == point and actual["fs"] == fs
              and not any(k.startswith("luks") for k in actual)
              and output("blkid", "-p", "-s", "UUID", "-o", "value", node) == actual["uuid"],
              "Refusing an unexpected Nautical mount.")
        selected[point] = dict(actual)
    return selected
