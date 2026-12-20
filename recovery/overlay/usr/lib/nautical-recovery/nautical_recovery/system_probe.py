"""Read-only system probe for Arch Linux Btrfs, ESP, Snapper, and GRUB/LTS layout.

Never mutates host state or writes files. All external lookups can be injected
for deterministic unit testing with temporary fixtures.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional, Sequence
import json
import platform
import shutil

from .snapper import validate_config_name
from .models import (
    CommandResult,
    CommandRunner,
    KernelInfo,
    MountEntry,
    SystemStatus,
    default_command_runner,
)


def parse_findmnt_json(raw_json: str) -> list[MountEntry]:
    """Parse `findmnt -J -o TARGET,SOURCE,FSTYPE,OPTIONS` output into flat MountEntry list."""
    if not raw_json.strip():
        return []
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        return []

    entries: list[MountEntry] = []

    def _walk(nodes: Sequence[dict]) -> None:
        for node in nodes:
            target = str(node.get("target") or "")
            source = str(node.get("source") or "")
            fstype = str(node.get("fstype") or "")
            options = str(node.get("options") or "")
            if target:
                entries.append(
                    MountEntry(
                        target=target,
                        source=source,
                        fstype=fstype,
                        options=options,
                    )
                )
            children = node.get("children")
            if isinstance(children, list):
                _walk(children)

    filesystems = data.get("filesystems")
    if isinstance(filesystems, list):
        _walk(filesystems)
    return entries


def parse_proc_mounts(raw_text: str) -> list[MountEntry]:
    """Fallback parser for /proc/mounts or /etc/mtab format."""
    entries: list[MountEntry] = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        source, target, fstype, options = parts[0], parts[1], parts[2], parts[3]
        entries.append(
            MountEntry(
                target=target.replace("\\040", " "),
                source=source,
                fstype=fstype,
                options=options,
            )
        )
    return entries


def parse_snapper_configs(stdout: str) -> tuple[str, ...]:
    """Parse `snapper list-configs` output into a tuple of config names."""
    configs: list[str] = []
    for line in stdout.splitlines():
        # Snapper uses Unicode box drawing on a UTF-8 console. The path
        # distinguishes data rows from localized headings and dividers.
        row = line.strip().replace("│", "|")
        sep = "|" if "|" in row else "," if "," in row else None
        fields = row.split(sep, 1)
        if len(fields) != 2 or not fields[1].strip().startswith("/"):
            continue
        try:
            name = validate_config_name(fields[0])
        except ValueError:
            continue
        if name not in configs:
            configs.append(name)
    return tuple(configs)


def detect_kernels(
    boot_dir: Path = Path("/boot"),
    grub_cfg_paths: Sequence[Path] = (
        Path("/boot/grub/grub.cfg"),
        Path("/efi/grub/grub.cfg"),
    ),
    which: Callable[[str], Optional[str]] = shutil.which,
    running_release: Optional[str] = None,
) -> KernelInfo:
    """Inspect /boot for Arch kernel images (e.g., vmlinuz-linux, vmlinuz-linux-lts)."""
    kernels: list[str] = []
    try:
        if boot_dir.is_dir():
            for item in sorted(boot_dir.iterdir()):
                if item.name.startswith("vmlinuz-"):
                    kernels.append(item.name.removeprefix("vmlinuz-"))
    except OSError:
        pass

    has_lts = any("lts" in k.lower() for k in kernels)
    has_grub = any(p.exists() for p in grub_cfg_paths) or bool(which("grub-mkconfig"))
    has_grub_btrfs = bool(
        Path("/etc/grub.d/41_snapshots-btrfs").exists()
        or which("grub-btrfsd")
    )
    release = running_release if running_release is not None else platform.release()
    return KernelInfo(
        running_release=release,
        installed_kernels=tuple(kernels),
        has_lts_kernel=has_lts,
        has_grub=has_grub,
        has_grub_btrfs=has_grub_btrfs,
    )


def probe_system(
    runner: CommandRunner = default_command_runner,
    which: Callable[[str], Optional[str]] = shutil.which,
    proc_mounts_path: Path = Path("/proc/mounts"),
    boot_dir: Path = Path("/boot"),
    running_release: Optional[str] = None,
) -> SystemStatus:
    """Gather a complete, read-only picture of the workstation's backup/recovery readiness."""
    mounts: list[MountEntry] = []
    if which("findmnt"):
        res = runner(["findmnt", "-J", "-o", "TARGET,SOURCE,FSTYPE,OPTIONS"])
        if res.ok:
            mounts = parse_findmnt_json(res.stdout)

    if not mounts and proc_mounts_path.exists():
        try:
            mounts = parse_proc_mounts(proc_mounts_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            mounts = []

    mount_by_target = {m.target: m for m in mounts}
    root_mount = mount_by_target.get("/")
    home_mount = mount_by_target.get("/home")
    boot_mount = mount_by_target.get("/boot")

    # Detect ESP mount at common Arch Linux locations: /efi, /boot/efi, or /boot (if vfat/fat)
    esp_mount: Optional[MountEntry] = None
    for candidate in ("/efi", "/boot/efi", "/boot"):
        m = mount_by_target.get(candidate)
        if m and m.fstype.lower() in {"vfat", "fat", "fat32", "msdos"}:
            esp_mount = m
            break

    root_fstype = root_mount.fstype if root_mount else "unknown"
    root_subvol = root_mount.subvol if root_mount else None
    home_fstype = home_mount.fstype if home_mount else None
    home_subvol = home_mount.subvol if home_mount else None

    boot_on_esp = bool(
        esp_mount is not None and esp_mount.target == "/boot"
    )
    # Never assume ESP is covered by Btrfs root snapshots: ESP is a separate FAT filesystem.
    esp_covered_by_root_snapshot = False

    snapper_installed = bool(which("snapper"))
    snapper_configs: tuple[str, ...] = ()
    if snapper_installed:
        cfg_res = runner(["snapper", "list-configs"])
        if cfg_res.ok:
            snapper_configs = parse_snapper_configs(cfg_res.stdout)

    snapper_root_ready = (
        snapper_installed
        and root_fstype.lower() == "btrfs"
        and "root" in snapper_configs
    )

    rsync_installed = bool(which("rsync"))
    pkexec_installed = bool(which("pkexec"))

    kernel_info = detect_kernels(
        boot_dir=boot_dir,
        which=which,
        running_release=running_release,
    )

    warnings: list[str] = []
    if (root_mount and root_fstype == "overlay"
            and "upperdir=/run/systemd/overlay-sysroot/upper" in root_mount.options.split(",")):
        warnings.append(
            "Temporary recovery session. Changes to the system root disappear on reboot. "
            "Boot the installed system to use Snapper or update packages."
        )
    elif root_fstype.lower() != "btrfs":
        warnings.append(
            f"Root filesystem is '{root_fstype}' (not Btrfs). Snapper Btrfs snapshots are unavailable; "
            "use local rsync backups for data protection."
        )
    elif root_subvol and root_subvol.lstrip("/") != "@":
        warnings.append(
            f"Root Btrfs subvolume is '{root_subvol}' rather than standard '@'. Verify your Snapper config."
        )

    if not snapper_installed:
        warnings.append(
            "Snapper is not installed. Snapshot listing, diffing, and creation are disabled until 'snapper' is configured."
        )
    elif "root" not in snapper_configs:
        warnings.append(
            "Snapper is installed, but no 'root' configuration was detected (or root permissions are required to list it)."
        )

    if boot_on_esp:
        warnings.append(
            "/boot is mounted on a FAT/ESP partition. Btrfs root snapshots DO NOT cover /boot kernels, initramfs, or GRUB files."
        )
    elif esp_mount is not None:
        warnings.append(
            f"EFI System Partition at {esp_mount.target} ({esp_mount.fstype}) is never covered by Btrfs root snapshots."
        )
    else:
        warnings.append(
            "No separate FAT/ESP mount was detected. Never assume the EFI System Partition is covered by root snapshots."
        )

    if boot_mount is not None and boot_mount.fstype.lower() != "btrfs" and not boot_on_esp:
        warnings.append(
            f"/boot is a separate {boot_mount.fstype} mount and is NOT included in Btrfs root snapshots."
        )

    if not kernel_info.has_lts_kernel:
        warnings.append(
            "No linux-lts kernel image detected in /boot. Installing 'linux-lts' alongside 'linux' is strongly recommended for GRUB recovery."
        )

    if not rsync_installed:
        warnings.append(
            "rsync is not installed. Install the 'rsync' package to run local external backups."
        )

    return SystemStatus(
        root_fstype=root_fstype,
        root_subvol=root_subvol,
        home_fstype=home_fstype,
        home_subvol=home_subvol,
        boot_mount=boot_mount,
        esp_mount=esp_mount,
        boot_on_esp=boot_on_esp,
        esp_covered_by_root_snapshot=esp_covered_by_root_snapshot,
        snapper_installed=snapper_installed,
        snapper_configs=snapper_configs,
        snapper_root_ready=snapper_root_ready,
        rsync_installed=rsync_installed,
        pkexec_installed=pkexec_installed,
        kernel_info=kernel_info,
        warnings=tuple(warnings),
    )
