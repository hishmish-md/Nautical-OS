"""Read-only checks shared by the Nautical launcher and its Calamares patch."""
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

SESSION_BASE = Path("/run/nautical-installer")
DRIVE = re.compile(r"/dev/(?:sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+)")
GIB = 1024**3
MINIMUM_GIB = {"none": 35, "light": 80, "full": 80}


class InstallError(RuntimeError):
    """A failed precondition or operation that should stop installation."""


def check(condition, message):
    if not condition:
        raise InstallError(message)


def session():
    path = Path(os.environ.get("NAUTICAL_INSTALL_SESSION", ""))
    check(path.parent == SESSION_BASE and path.resolve() == path,
          "Open the installer from the Nautical live desktop.")
    info = path.stat()
    check(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == 0,
          "Unsafe installer session directory.")
    return path


def check_firmware(efi=Path("/sys/firmware/efi")):
    check(efi.is_dir() and (efi / "fw_platform_size").read_text().strip() == "64",
          "Nautical needs 64-bit UEFI. Boot the live image in UEFI mode.")
    flag = efi / "efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
    # Some virtual UEFI implementations have no Secure Boot variables at all.
    check((efi / "efivars").is_dir(), "The UEFI variable interface is unavailable.")
    if flag.exists():
        data = flag.read_bytes()
        check(len(data) == 5 and data[4] == 0,
              "This image does not support Secure Boot. Firmware settings were left unchanged.")


def output(*args):
    return subprocess.check_output(args, text=True, timeout=15, stderr=subprocess.PIPE).strip()


def validate_record(node, record, minimum):
    check(DRIVE.fullmatch(node) and record["path"] == node and record["type"] == "disk",
          "Only a whole, dedicated internal disk is supported.")
    check(record["ro"] in (False, 0) and record["rm"] in (False, 0)
          and record["tran"] in (None, "", "ata", "sata", "sas", "nvme", "virtio", "scsi"),
          "Removable or read-only drives cannot be installation targets.")
    check(not record.get("children") and not record["fstype"] and not record["pttype"]
          and not any(record["mountpoints"]), "The target must be unused and have no partition table.")
    check(int(record["size"]) >= minimum * GIB,
          f"The selected profile requires a dedicated disk of at least {minimum} GiB.")


def identity(node, minimum):
    """Refuse partition tables, signatures, mounts, holders and nonzero disk edges."""
    check(DRIVE.fullmatch(node), "Unsupported device node.")
    path = Path(node)
    sysdev = Path("/sys/class/block") / path.name
    info = path.lstat()
    check(stat.S_ISBLK(info.st_mode), "An actual block device is required.")
    seq = int((sysdev / "diskseq").read_text().strip())
    check(not any(sysdev.glob("*/partition")) and not any((sysdev / "holders").iterdir()),
          "This disk is partitioned or in use.")
    columns = "NAME,PATH,TYPE,SIZE,RO,RM,TRAN,FSTYPE,PTTYPE,MOUNTPOINTS,MODEL,SERIAL,WWN,MAJ:MIN"
    records = json.loads(output("lsblk", "--json", "--bytes", "--tree", "--output", columns,
                                "--", node))["blockdevices"]
    check(len(records) == 1, "Could not identify the disk uniquely.")
    record = records[0]
    validate_record(node, record, minimum)
    check(record["maj:min"] == f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}",
          "The disk changed during inspection.")
    check(not output("wipefs", "--no-act", "--noheadings", "--output", "TYPE", "--", node),
          "The disk contains an existing filesystem or partition signature.")
    edge = bytes(1024**2)
    with path.open("rb", buffering=0) as disk:
        check(disk.read(len(edge)) == edge, "The start of this disk contains data.")
        disk.seek(int(record["size"]) - len(edge))
        check(disk.read(len(edge)) == edge, "The end of this disk contains data.")
    check(seq == int((sysdev / "diskseq").read_text().strip()),
          "The disk was replaced during inspection.")
    # Keep identifiers in memory. Only a session-local fingerprint is written.
    digest = hashlib.sha256(json.dumps([seq, record], sort_keys=True).encode()).hexdigest()
    return {"node": node, "fingerprint": digest, "size": int(record["size"])}


def candidates():
    for device in sorted(Path("/sys/class/block").iterdir()):
        node = "/dev/" + device.name
        if not DRIVE.fullmatch(node):
            continue
        try:
            yield identity(node, MINIMUM_GIB["none"])
        except (OSError, KeyError, ValueError, TypeError, InstallError, subprocess.SubprocessError):
            continue  # Unknown or ambiguous devices are never offered.


def authorize(mode, node):
    check(mode in ("scan", "confirm"), "Unexpected disk check.")
    state = session()
    minimum = MINIMUM_GIB["none"]
    if mode == "confirm":
        check_firmware()
        selection = json.loads((state / "verified.json").read_text())
        minimum = MINIMUM_GIB[selection["profile"]]
    record = identity(node, minimum)
    check(record in json.loads((state / "disks.json").read_text()),
          "The selected disk was replaced. Restart the installer.")
    if mode == "confirm":
        # At most one whole drive may be changed in an installer session.
        with (state / "confirmed.json").open("x") as target:
            json.dump(record, target)
