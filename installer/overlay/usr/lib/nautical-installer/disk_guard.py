"""Read-only disk eligibility, live-media protection, and disk-ID metadata."""
import hashlib
import html
import json
import os
import re
import stat
import subprocess
from pathlib import Path

SESSION_BASE = Path("/run/nautical-installer")
ALONGSIDE_ONLY = Path("/usr/share/nautical-installer/alongside-only")
DRIVE = re.compile(r"/dev/(?:sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+)")
PCI_BDF = re.compile(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-9a-fA-F]")
BIDI_CONTROL = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
ALLOWED_TRANSPORTS = frozenset((None, "", "ata", "sata", "sas", "nvme", "virtio", "scsi"))
LIVE_MOUNT_PREFIXES = ("/run/archiso", "/lib/live", "/run/nautical-installer")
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


def _clean_text(value, limit=120):
    if value is None:
        return ""
    cleaned = BIDI_CONTROL.sub("", str(value))
    cleaned = "".join(ch if ch.isprintable() else " " for ch in cleaned)
    return " ".join(cleaned.split())[:limit]


def _whole_disk_name(name):
    match = re.fullmatch(r"(nvme[0-9]+n[0-9]+)p[0-9]+", name)
    if match:
        return match.group(1)
    match = re.fullmatch(r"((?:sd|vd|xvd)[a-z]+)[0-9]+", name)
    if match:
        return match.group(1)
    return name


def _resolve_backing_disks(dev_name, sys_block, seen, result):
    if not dev_name or dev_name in seen:
        return
    seen.add(dev_name)
    entry = sys_block / dev_name
    slaves_dir = entry / "slaves"
    if slaves_dir.is_dir():
        try:
            slaves = list(slaves_dir.iterdir())
        except OSError:
            slaves = []
        if slaves:
            for slave in slaves:
                _resolve_backing_disks(slave.name, sys_block, seen, result)
            return
    if (entry / "partition").is_file():
        parent_name = ""
        try:
            candidate = entry.resolve().parent.name
            if candidate != sys_block.name and (sys_block / candidate).exists():
                parent_name = candidate
        except OSError:
            pass
        _resolve_backing_disks(parent_name or _whole_disk_name(dev_name), sys_block, seen, result)
        return
    whole = _whole_disk_name(dev_name)
    if DRIVE.fullmatch("/dev/" + whole):
        result.add("/dev/" + whole)


def protected_live_disks(
    mountinfo=Path("/proc/self/mountinfo"),
    sys_block=Path("/sys/class/block"),
    sys_dev_block=Path("/sys/dev/block"),
):
    """Return whole-disk /dev paths backing live boot media or live filesystems."""
    protected = set()
    try:
        lines = mountinfo.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError:
        return frozenset()
    seen = set()
    for line in lines:
        head, sep, tail = line.partition(" - ")
        if not sep:
            continue
        fields = head.split()
        details = tail.split()
        if len(fields) < 5 or len(details) < 2:
            continue
        maj_min = fields[2]
        mountpoint = fields[4].replace("\\040", " ")
        fstype = details[0].lower()
        source = details[1]
        is_live = (
            mountpoint == "/"
            or fstype == "iso9660"
            or any(mountpoint == prefix or mountpoint.startswith(prefix + "/")
                   for prefix in LIVE_MOUNT_PREFIXES)
        )
        if not is_live:
            continue
        major = maj_min.partition(":")[0]
        if major.isdigit() and int(major) > 0:
            dev_link = sys_dev_block / maj_min
            if dev_link.exists():
                try:
                    _resolve_backing_disks(dev_link.resolve().name, sys_block, seen, protected)
                except OSError:
                    pass
        if source.startswith("/dev/"):
            try:
                resolved = Path(source).resolve()
                name = resolved.name if resolved.exists() else Path(source).name
            except OSError:
                name = Path(source).name
            if (sys_block / name).exists():
                _resolve_backing_disks(name, sys_block, seen, protected)
            else:
                whole = _whole_disk_name(name)
                if DRIVE.fullmatch("/dev/" + whole):
                    protected.add("/dev/" + whole)
    return frozenset(protected)


def _iter_descendants(record):
    yield record
    for child in record.get("children") or ():
        if isinstance(child, dict):
            yield from _iter_descendants(child)


def _has_active_mount(record):
    for item in _iter_descendants(record):
        mounts = item.get("mountpoints")
        if isinstance(mounts, list) and any(mp for mp in mounts):
            return True
        if item.get("mountpoint"):
            return True
    return False


def _has_live_iso_fs(record):
    for item in _iter_descendants(record):
        if _clean_text(item.get("fstype"), 32).lower() == "iso9660":
            return True
    return False


def format_size(size_bytes):
    if size_bytes < 1024:
        return f"{size_bytes} B"
    value = float(size_bytes)
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        value /= 1024.0
        if value < 1024.0 or unit == "TiB":
            return f"{value:.1f} {unit}"
    return f"{size_bytes} B"


def summarize_layout(record):
    pttype = _clean_text(record.get("pttype"), 32).lower()
    pt_label = {"dos": "MBR", "gpt": "GPT"}.get(pttype, pttype.upper()) if pttype else ""
    disk_fs = _clean_text(record.get("fstype"), 32)
    children = [child for child in (record.get("children") or ()) if isinstance(child, dict)]
    if not pt_label and not disk_fs and not children:
        return "Empty / RAW (no partition table)", False
    if pt_label and not children:
        return f"{pt_label} (0 partitions)", True
    if children:
        fs_types = []
        for child in children:
            fstype = _clean_text(child.get("fstype"), 32) or "unformatted"
            if fstype not in fs_types:
                fs_types.append(fstype)
        if len(fs_types) > 4:
            fs_desc = ", ".join(fs_types[:4]) + ", …"
        else:
            fs_desc = ", ".join(fs_types)
        noun = "partition" if len(children) == 1 else "partitions"
        prefix = pt_label or "Partitioned"
        return f"{prefix} ({len(children)} {noun}: {fs_desc})", True
    return f"Whole-disk {disk_fs} (no partition table)", True


def _by_id_rank(name):
    if name.startswith("nvme-") and not name.startswith(("nvme-eui.", "nvme-nvme.")):
        tier = 0
    elif name.startswith(("ata-", "scsi-", "virtio-")):
        tier = 1
    elif name.startswith(("nvme-eui.", "nvme-nvme.")):
        tier = 2
    elif name.startswith("wwn-"):
        tier = 3
    else:
        tier = 4
    ns_suffix = 1 if re.search(r"_\d+$", name) else 0
    return (tier, ns_suffix, len(name), name)


def probe_by_id(node, by_id_dir=Path("/dev/disk/by-id")):
    if not by_id_dir.is_dir():
        return ""
    target = os.path.realpath(node)
    matches = []
    try:
        entries = sorted(by_id_dir.iterdir(), key=lambda item: item.name)
    except OSError:
        return ""
    for entry in entries:
        if re.search(r"-part\d+$", entry.name) or not entry.is_symlink():
            continue
        try:
            if os.path.realpath(str(entry)) == target:
                matches.append(entry.name)
        except OSError:
            continue
    if not matches:
        return ""
    best = min(matches, key=_by_id_rank)
    return f"/dev/disk/by-id/{best}"


def probe_pci_address(node, sys_block=Path("/sys/class/block"), sys_nvme=Path("/sys/class/nvme")):
    name = Path(node).name
    addr_file = sys_block / name / "device/address"
    try:
        if addr_file.is_file():
            match = PCI_BDF.search(addr_file.read_text(encoding="utf-8", errors="ignore"))
            if match:
                return match.group(0).lower()
    except OSError:
        pass
    for candidate in (sys_block / name / "device", sys_block / name):
        if candidate.exists() or candidate.is_symlink():
            try:
                matches = PCI_BDF.findall(os.path.realpath(str(candidate)))
                if matches:
                    return matches[-1].lower()
            except OSError:
                continue
    nvme_ctrl = re.fullmatch(r"(nvme[0-9]+)n[0-9]+", name)
    if nvme_ctrl:
        ctrl_dir = sys_nvme / nvme_ctrl.group(1)
        try:
            ctrl_addr = ctrl_dir / "address"
            if ctrl_addr.is_file():
                match = PCI_BDF.search(ctrl_addr.read_text(encoding="utf-8", errors="ignore"))
                if match:
                    return match.group(0).lower()
            ctrl_dev = ctrl_dir / "device"
            if ctrl_dev.exists() or ctrl_dev.is_symlink():
                matches = PCI_BDF.findall(os.path.realpath(str(ctrl_dev)))
                if matches:
                    return matches[-1].lower()
        except OSError:
            pass
    return ""


def probe_sysfs_serial(node, sys_block=Path("/sys/class/block"), sys_nvme=Path("/sys/class/nvme")):
    name = Path(node).name
    paths = [sys_block / name / "device/serial", sys_block / name / "serial"]
    nvme_ctrl = re.fullmatch(r"(nvme[0-9]+)n[0-9]+", name)
    if nvme_ctrl:
        paths.append(sys_nvme / nvme_ctrl.group(1) / "serial")
    for path in paths:
        try:
            if path.is_file():
                value = _clean_text(path.read_text(encoding="utf-8", errors="ignore"), 80)
                if value:
                    return value
        except OSError:
            continue
    return ""


def format_disk_presentation(
    node, *, model, size, serial, wwn, tran, by_id, pci, layout_summary, has_existing_data
):
    size_human = format_size(size)
    display_model = model or ("Virtual disk" if tran == "virtio" or node.startswith("/dev/vd")
                              else "Storage device")
    short_model = display_model if len(display_model) <= 36 else display_model[:35] + "…"
    id_bits = [node]
    if serial:
        id_bits.append(f"S/N {serial}")
    if pci:
        id_bits.append(f"PCI {pci}")
    elif tran:
        id_bits.append(tran)
    dropdown_label = f"{short_model} - {size_human} ({' · '.join(id_bits)})"

    bus_plain = (f"{pci} ({tran})" if pci and tran
                 else pci or tran or "Not reported")
    serial_plain = serial or "Not reported"
    by_id_plain = by_id or f"Not assigned ({node})"
    tooltip_lines = [
        f"Device: {node}",
        f"Model: {display_model}",
        f"Size: {size_human}",
        f"Serial: {serial_plain}",
        f"Disk ID: {by_id_plain}",
        f"PCI / Bus: {bus_plain}",
        f"Current layout: {layout_summary}",
    ]
    if wwn:
        tooltip_lines.insert(5, f"WWN: {wwn}")
    tooltip = "\n".join(tooltip_lines)

    e_node = html.escape(node, quote=True)
    e_model = html.escape(display_model, quote=True)
    e_size = html.escape(size_human, quote=True)
    e_serial = html.escape(serial, quote=True)
    e_by_id = html.escape(by_id, quote=True)
    e_pci = html.escape(pci, quote=True)
    e_bus = html.escape(bus_plain, quote=True)
    e_layout = html.escape(layout_summary, quote=True)

    inline_bits = [e_model, e_size]
    if serial:
        inline_bits.append(f"S/N <b>{e_serial}</b>")
    if pci:
        inline_bits.append(f"PCI <b>{e_pci}</b>")
    inline_id_html = " · ".join(inline_bits)

    serial_html = f"<b>{e_serial}</b>" if serial else "Not reported"
    by_id_html = f"<code>{e_by_id}</code>" if by_id else f"Not assigned (<code>{e_node}</code>)"
    summary_html = (
        f"<b>Target disk:</b> {e_model} · {e_size} · <b>{e_node}</b><br/>"
        f"<b>Serial:</b> {serial_html} &nbsp;·&nbsp; <b>PCI / Bus:</b> {e_bus}<br/>"
        f"<b>Disk ID:</b> {by_id_html}<br/>"
        f"<b>Current layout:</b> {e_layout}"
    )
    banner_html = summary_html
    if has_existing_data:
        banner_html += (
            "<br/><span style=\"color:#F59E0B;\"><b>Warning:</b> Existing partition table or data "
            "detected on this disk. Verify the Serial, Disk ID, and PCI bus above before choosing "
            "Erase disk.</span>"
        )
    erase_label_html = (
        f"<strong>Erase disk</strong><br/>This will <font color=\"#F87171\">delete all data</font> "
        f"on <strong>{e_node}</strong> ({inline_id_html}) and create Nautical's GPT layout."
    )
    confirm_html = f"<b>Target disk to be erased:</b><br/>{summary_html}"
    return {
        "model": display_model,
        "size_human": size_human,
        "dropdown_label": dropdown_label,
        "tooltip": tooltip,
        "inline_id_html": inline_id_html,
        "summary_html": summary_html,
        "banner_html": banner_html,
        "erase_label_html": erase_label_html,
        "confirm_html": confirm_html,
    }


def windows_protected(record):
    """Discovery is not permission to erase. Protect Microsoft and ambiguous layouts."""
    microsoft_types = {
        "e3c9e316-0b5c-4db8-817d-f92df00215ae", "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7",
        "de94bba4-06d1-4d40-a16a-bfd50179d6ac", "5808c8aa-7e8f-42e0-85d2-e1e90434cfb3",
        "af9b60a0-1431-4f62-bc68-3311714a69ad", "e75caf8f-f680-4cee-afa3-b001e56efc2d",
        "0x7", "0x07", "0x27", "0x42",
    }
    if record.get("pttype") and not record.get("children"):
        return True
    for row in _iter_descendants(record):
        if str(row.get("fstype")).casefold() in ("ntfs", "bitlocker", "bitlocker2", "refs"):
            return True
        if row is not record:
            kind = str(row.get("parttype") or "").lower()
            if not kind or kind in microsoft_types:
                return True
    return False


def validate_record(node, record, minimum, *, protected=()):
    check(DRIVE.fullmatch(node) and record["path"] == node and record["type"] == "disk",
          "Only a whole internal disk is supported.")
    check(node not in protected,
          "The live boot medium cannot be an installation target.")
    check(record["ro"] in (False, 0) and record["rm"] in (False, 0)
          and record["tran"] in ALLOWED_TRANSPORTS,
          "Removable or read-only drives cannot be installation targets.")
    check(not _has_live_iso_fs(record),
          "Live installation media cannot be selected as a target.")
    check(not _has_active_mount(record),
          "Disks with mounted partitions or active swap cannot be erased while in use.")
    check(int(record["size"]) >= minimum * GIB,
          f"The selected profile requires a disk of at least {minimum} GiB.")


def _has_active_holders(sysdev):
    holders = sysdev / "holders"
    if holders.is_dir() and any(holders.iterdir()):
        return True
    for child in sysdev.iterdir():
        if child.is_dir() and (child / "partition").is_file():
            child_holders = child / "holders"
            if child_holders.is_dir() and any(child_holders.iterdir()):
                return True
    return False


def identity(
    node,
    minimum,
    *,
    protected=None,
    sys_block=Path("/sys/class/block"),
    by_id_dir=Path("/dev/disk/by-id"),
):
    """Validate an eligible internal non-live disk and collect its stable identifiers."""
    check(DRIVE.fullmatch(node), "Unsupported device node.")
    path = Path(node)
    sysdev = sys_block / path.name
    info = path.lstat()
    check(stat.S_ISBLK(info.st_mode), "An actual block device is required.")
    seq = int((sysdev / "diskseq").read_text().strip())
    check(not _has_active_holders(sysdev),
          "This disk has an active volume, RAID, or encrypted mapping in use.")
    columns = "NAME,PATH,TYPE,SIZE,RO,RM,TRAN,FSTYPE,PTTYPE,PTUUID,PARTTYPE,PARTUUID,START,LOG-SEC,MOUNTPOINTS,MODEL,SERIAL,WWN,LABEL,PARTLABEL,MAJ:MIN"
    records = json.loads(output("lsblk", "--json", "--bytes", "--tree", "--output", columns,
                                "--", node))["blockdevices"]
    check(len(records) == 1, "Could not identify the disk uniquely.")
    record = records[0]
    live_disks = protected_live_disks() if protected is None else protected
    validate_record(node, record, minimum, protected=live_disks)
    check(record["maj:min"] == f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}",
          "The disk changed during inspection.")
    check(seq == int((sysdev / "diskseq").read_text().strip()),
          "The disk was replaced during inspection.")

    model = _clean_text(record.get("model"), 80)
    serial = _clean_text(record.get("serial"), 80) or probe_sysfs_serial(node, sys_block=sys_block)
    wwn = _clean_text(record.get("wwn"), 80)
    tran = _clean_text(record.get("tran"), 32).lower()
    by_id = probe_by_id(node, by_id_dir=by_id_dir)
    pci = probe_pci_address(node, sys_block=sys_block)
    layout_summary, has_existing_data = summarize_layout(record)
    size = int(record["size"])
    presentation = format_disk_presentation(
        node,
        model=model,
        size=size,
        serial=serial,
        wwn=wwn,
        tran=tran,
        by_id=by_id,
        pci=pci,
        layout_summary=layout_summary,
        has_existing_data=has_existing_data,
    )
    # Keep hardware and layout state bound to a session-local fingerprint.
    digest = hashlib.sha256(json.dumps([seq, record], sort_keys=True).encode()).hexdigest()
    return {
        "node": node,
        "fingerprint": digest,
        "windows_protected": windows_protected(record),
        "diskseq": seq,
        "devnum": info.st_rdev,
        "sector": int(record.get("log-sec") or 0),
        "size": size,
        "serial": serial,
        "wwn": wwn,
        "tran": tran,
        "by_id": by_id,
        "pci": pci,
        "pttype": _clean_text(record.get("pttype"), 32),
        "ptuuid": _clean_text(record.get("ptuuid"), 64),
        "layout_summary": layout_summary,
        "has_existing_data": has_existing_data,
        **presentation,
    }


def candidates():
    live_disks = protected_live_disks()
    for device in sorted(Path("/sys/class/block").iterdir()):
        node = "/dev/" + device.name
        if not DRIVE.fullmatch(node):
            continue
        try:
            yield identity(node, MINIMUM_GIB["none"], protected=live_disks)
        except (OSError, KeyError, ValueError, TypeError, InstallError, subprocess.SubprocessError):
            continue  # Unknown, live, mounted, or ineligible devices are never offered.


def _find_saved_disk(disks, node):
    for item in disks:
        if item.get("node") == node:
            return item
    return None


def describe(node):
    check(DRIVE.fullmatch(node), "Unsupported device node.")
    disks = json.loads((session() / "disks.json").read_text())
    entry = _find_saved_disk(disks, node)
    check(entry is not None, "Unknown disk in installer session.")
    return entry


def authorize(mode, node):
    check(mode in ("scan", "confirm"), "Unexpected disk check.")
    state = session()
    check(not ALONGSIDE_ONLY.exists() and not (state / "alongside.json").exists(),
          "Whole-disk operations are disabled in this installer.")
    minimum = MINIMUM_GIB["none"]
    if mode == "confirm":
        check_firmware()
        selection = json.loads((state / "verified.json").read_text())
        minimum = MINIMUM_GIB[selection["profile"]]
    record = identity(node, minimum)
    check(not record.get("windows_protected"), "A Windows disk cannot be erased by Nautical.")
    saved = _find_saved_disk(json.loads((state / "disks.json").read_text()), record["node"])
    check(saved is not None and saved.get("fingerprint") == record["fingerprint"],
          "The selected disk changed or was replaced. Restart the installer.")
    if mode == "confirm":
        # At most one whole drive may be changed in an installer session.
        with (state / "confirmed.json").open("x") as target:
            json.dump(record, target)
