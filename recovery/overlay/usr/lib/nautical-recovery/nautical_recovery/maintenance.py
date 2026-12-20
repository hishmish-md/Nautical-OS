"""Read-only System Maintenance diagnostics for the Nautical Arch distribution.

Strictly read-only:
- Never installs packages, runs pacman/sudo/pkexec, modifies /boot or GRUB,
  touches /var/lib/pacman/db.lck, schedules tasks, or elevates privileges.
- Never reports ordinary "updates pending" without a fresh sync.
- Gracefully degrades when files or directories lack read permissions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence
import hashlib
import os
import platform
import re
import shutil
import stat

from .models import CommandRunner, MountEntry, default_command_runner
from .snapper import list_snapshots, saved_snapshot_count
from .system_probe import parse_findmnt_json, parse_proc_mounts

MIB = 1024 * 1024
GIB = 1024 * 1024 * 1024

NAUTICAL_KERNELS: tuple[str, ...] = ("linux", "linux-lts")
NAUTICAL_SUBVOLUMES: dict[str, str] = {
    "/": "@",
    "/home": "@home",
    "/var/cache": "@cache",
    "/var/log": "@log",
    "/var/lib/nautical/models": "@models",
}

_PACMAN_LINE_RE = re.compile(r"^\[([^\]]+)\]\s+\[([^\]]+)\]\s+(.*)$")
_PACMAN_CMD_RE = re.compile(r"^Running '([^']+)'$")
_KERNEL_VER_RE = re.compile(r"^[0-9][A-Za-z0-9_+.-]{1,99}$")
_MAX_IMAGE_BYTES = 256 * MIB


@dataclass(frozen=True)
class PacmanHistorySummary:
    """Latest intentional update history parsed read-only from pacman.log."""

    log_readable: bool
    last_full_upgrade_time: Optional[str]
    last_full_upgrade_command: Optional[str]
    last_transaction_time: Optional[str]
    last_transaction_command: Optional[str]
    upgraded_count: int
    installed_count: int
    removed_count: int
    recent_commands: tuple[str, ...]
    status: str  # "ok", "info", "warn"
    reason: str


@dataclass(frozen=True)
class KernelBootMatch:
    """SHA256 verification between /boot/vmlinuz-<base> and /usr/lib/modules/<ver>/vmlinuz."""

    pkgbase: str
    boot_image_present: bool
    initramfs_present: bool
    boot_sha256_short: Optional[str]
    matched_module_version: Optional[str]
    installed_module_versions: tuple[str, ...]
    sha256_matches: bool
    status: str  # "ok", "warn", "fail", "restricted"
    reason: str


@dataclass(frozen=True)
class KernelMaintenanceStatus:
    """Running vs installed kernel state and /boot SHA256 integrity."""

    running_release: str
    running_is_lts: bool
    running_modules_present: bool
    reboot_recommended: bool
    boot_mount_fstype: Optional[str]
    boot_mount_ok: bool
    esp_mount_fstype: Optional[str]
    esp_mount_ok: bool
    matches: tuple[KernelBootMatch, ...]
    status: str  # "ok", "warn", "fail"
    reason: str


@dataclass(frozen=True)
class DiskHeadroom:
    """Free-space headroom for a single mountpoint."""

    mountpoint: str
    readable: bool
    total_bytes: int
    free_bytes: int
    used_percent: float
    status: str  # "ok", "warn", "fail", "restricted"
    reason: str


@dataclass(frozen=True)
class SnapperAvailability:
    """Read-only root Snapper readiness with graceful permission degradation."""

    installed: bool
    config_file_state: str  # "readable", "restricted", "missing"
    list_accessible: bool
    snapshot_count: Optional[int]
    snap_pac_detected: bool
    status: str  # "ok", "warn", "info"
    reason: str


@dataclass(frozen=True)
class PacnewReport:
    """Safely bounded scan of /etc for .pacnew and .pacsave files."""

    pacnew_files: tuple[str, ...]
    pacsave_files: tuple[str, ...]
    restricted_dirs: int
    truncated: bool
    status: str  # "ok", "warn", "info"
    reason: str


@dataclass(frozen=True)
class PacmanLockStatus:
    """Read-only status of /var/lib/pacman/db.lck."""

    locked: bool
    lock_path: str
    status: str  # "ok", "warn"
    reason: str


@dataclass(frozen=True)
class RecoveryCheckItem:
    """Single item in the bootable recovery readiness checklist."""

    check_id: str
    label: str
    status: str  # "ok", "warn", "fail", "restricted"
    reason: str


@dataclass(frozen=True)
class UpdateRecipeStep:
    """Single step in the review-only full Arch update recipe."""

    step_number: int
    title: str
    guidance: str
    commands: tuple[str, ...] = ()


@dataclass(frozen=True)
class MaintenanceReport:
    """Complete read-only System Maintenance diagnostic snapshot."""

    pacman_history: PacmanHistorySummary
    kernels: KernelMaintenanceStatus
    disk_headroom: tuple[DiskHeadroom, ...]
    snapper: SnapperAvailability
    pacnew: PacnewReport
    pacman_lock: PacmanLockStatus
    recovery_checks: tuple[RecoveryCheckItem, ...]
    update_recipe: tuple[UpdateRecipeStep, ...]
    sync_policy_note: str = (
        "Offline read-only check: Nautical never runs pacman -Sy or reports ordinary "
        "pending updates without a fresh intentional sync."
    )


def _sha256_regular_file(path: Path) -> tuple[Optional[str], Optional[str]]:
    """Hash a regular file (without following symlinks) up to _MAX_IMAGE_BYTES.

    Returns (hex_digest_or_none, error_reason_or_none).
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, "missing"
    except PermissionError:
        return None, "permission denied"
    except OSError as exc:
        return None, str(exc)

    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    if st.st_size <= 0 or st.st_size > _MAX_IMAGE_BYTES:
        return None, "unexpected file size"

    digest = hashlib.sha256()
    try:
        if os.name == "posix" and hasattr(os, "O_NOFOLLOW"):
            fd = os.open(
                path,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0),
            )
            try:
                fst = os.fstat(fd)
                if not stat.S_ISREG(fst.st_mode) or fst.st_size > _MAX_IMAGE_BYTES:
                    return None, "not a regular file"
                while True:
                    chunk = os.read(fd, 1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            finally:
                os.close(fd)
        else:
            with path.open("rb") as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
    except PermissionError:
        return None, "permission denied"
    except OSError as exc:
        return None, str(exc)
    return digest.hexdigest(), None


def _is_intentional_full_upgrade_cmd(cmd: str) -> bool:
    """Return True if a pacman command string is an intentional full upgrade (-Syu/-Syyu)."""
    parts = cmd.split()
    if not parts:
        return False
    exe = Path(parts[0]).name
    if exe not in {"pacman", "yay", "paru"}:
        return False
    for token in parts[1:]:
        if token.startswith("-") and not token.startswith("--"):
            flags = set(token[1:])
            if {"S", "y", "u"} <= flags:
                return True
        if token == "--sysupgrade":
            return True
    return False


def parse_pacman_log(
    log_path: Path = Path("/var/log/pacman.log"),
    max_tail_bytes: int = 2 * MIB,
) -> PacmanHistorySummary:
    """Read-only parse of /var/log/pacman.log for latest intentional update history."""
    try:
        st = os.lstat(log_path)
    except FileNotFoundError:
        return PacmanHistorySummary(
            log_readable=False,
            last_full_upgrade_time=None,
            last_full_upgrade_command=None,
            last_transaction_time=None,
            last_transaction_command=None,
            upgraded_count=0,
            installed_count=0,
            removed_count=0,
            recent_commands=(),
            status="info",
            reason=f"{log_path} not found. No pacman update history is recorded yet.",
        )
    except PermissionError:
        return PacmanHistorySummary(
            log_readable=False,
            last_full_upgrade_time=None,
            last_full_upgrade_command=None,
            last_transaction_time=None,
            last_transaction_command=None,
            upgraded_count=0,
            installed_count=0,
            removed_count=0,
            recent_commands=(),
            status="warn",
            reason=f"Permission denied reading {log_path}.",
        )
    except OSError as exc:
        return PacmanHistorySummary(
            log_readable=False,
            last_full_upgrade_time=None,
            last_full_upgrade_command=None,
            last_transaction_time=None,
            last_transaction_command=None,
            upgraded_count=0,
            installed_count=0,
            removed_count=0,
            recent_commands=(),
            status="warn",
            reason=f"Could not inspect {log_path}: {exc}",
        )

    if not stat.S_ISREG(st.st_mode):
        return PacmanHistorySummary(
            log_readable=False,
            last_full_upgrade_time=None,
            last_full_upgrade_command=None,
            last_transaction_time=None,
            last_transaction_command=None,
            upgraded_count=0,
            installed_count=0,
            removed_count=0,
            recent_commands=(),
            status="warn",
            reason=f"{log_path} is not a regular file; skipped for safety.",
        )

    try:
        size = st.st_size
        with log_path.open("rb") as fh:
            if size > max_tail_bytes:
                fh.seek(size - max_tail_bytes)
                fh.readline()  # discard partial first line
            raw = fh.read().decode("utf-8", errors="replace")
    except PermissionError:
        return PacmanHistorySummary(
            log_readable=False,
            last_full_upgrade_time=None,
            last_full_upgrade_command=None,
            last_transaction_time=None,
            last_transaction_command=None,
            upgraded_count=0,
            installed_count=0,
            removed_count=0,
            recent_commands=(),
            status="warn",
            reason=f"Permission denied reading {log_path}.",
        )
    except OSError as exc:
        return PacmanHistorySummary(
            log_readable=False,
            last_full_upgrade_time=None,
            last_full_upgrade_command=None,
            last_transaction_time=None,
            last_transaction_command=None,
            upgraded_count=0,
            installed_count=0,
            removed_count=0,
            recent_commands=(),
            status="warn",
            reason=f"Could not read {log_path}: {exc}",
        )

    last_full_time: Optional[str] = None
    last_full_cmd: Optional[str] = None
    last_tx_time: Optional[str] = None
    last_tx_cmd: Optional[str] = None
    current_cmd: Optional[str] = None
    current_upgraded = 0
    current_installed = 0
    current_removed = 0
    last_tx_counts = (0, 0, 0)
    recent_cmds: list[str] = []

    for line in raw.splitlines():
        m = _PACMAN_LINE_RE.match(line)
        if not m:
            continue
        ts, tag, msg = m.group(1), m.group(2), m.group(3).strip()

        if tag == "PACMAN":
            cmd_match = _PACMAN_CMD_RE.match(msg)
            if cmd_match:
                current_cmd = cmd_match.group(1)
                current_upgraded = 0
                current_installed = 0
                current_removed = 0
                entry = f"{ts} — {current_cmd}"
                recent_cmds.append(entry)
                if len(recent_cmds) > 5:
                    recent_cmds.pop(0)
                if _is_intentional_full_upgrade_cmd(current_cmd):
                    last_full_time = ts
                    last_full_cmd = current_cmd
            elif msg == "starting full system upgrade":
                last_full_time = ts
                last_full_cmd = current_cmd or "pacman -Syu"
        elif tag == "ALPM":
            if msg.startswith("upgraded "):
                current_upgraded += 1
            elif msg.startswith("installed "):
                current_installed += 1
            elif msg.startswith("removed "):
                current_removed += 1
            elif msg == "transaction completed":
                last_tx_time = ts
                last_tx_cmd = current_cmd
                last_tx_counts = (current_upgraded, current_installed, current_removed)

    up, inst, rem = last_tx_counts
    if last_full_time:
        reason = (
            f"Latest full upgrade: {last_full_time} ({last_full_cmd}). "
            f"Last completed transaction: {up} upgraded, {inst} installed, {rem} removed."
        )
        status = "ok"
    elif last_tx_time:
        reason = (
            f"No full system upgrade (-Syu) found in recent log; last transaction at {last_tx_time} "
            f"({up} upgraded, {inst} installed, {rem} removed)."
        )
        status = "info"
    else:
        reason = "No completed pacman transactions found in pacman.log."
        status = "info"

    return PacmanHistorySummary(
        log_readable=True,
        last_full_upgrade_time=last_full_time,
        last_full_upgrade_command=last_full_cmd,
        last_transaction_time=last_tx_time,
        last_transaction_command=last_tx_cmd,
        upgraded_count=up,
        installed_count=inst,
        removed_count=rem,
        recent_commands=tuple(reversed(recent_cmds)),
        status=status,
        reason=reason,
    )


def inspect_kernels_and_boot(
    mounts: Sequence[MountEntry],
    boot_dir: Path = Path("/boot"),
    modules_dir: Path = Path("/usr/lib/modules"),
    running_release: Optional[str] = None,
) -> KernelMaintenanceStatus:
    """Match /boot/vmlinuz-* by SHA256 against /usr/lib/modules/*/vmlinuz and verify mount state."""
    release = running_release if running_release is not None else platform.release()
    running_is_lts = "lts" in release.lower()

    mount_map = {m.target: m for m in mounts}
    boot_mount = mount_map.get("/boot")
    esp_mount = mount_map.get("/boot/efi") or mount_map.get("/efi")

    boot_mount_fstype = boot_mount.fstype if boot_mount else None
    boot_mount_ok = bool(boot_mount and boot_mount.fstype.lower() == "ext4")
    esp_mount_fstype = esp_mount.fstype if esp_mount else None
    esp_mount_ok = bool(esp_mount and esp_mount.fstype.lower() in {"vfat", "fat32", "fat"})

    # Index installed module directories by pkgbase (read-only)
    releases_by_base: dict[str, list[tuple[str, Path]]] = {k: [] for k in NAUTICAL_KERNELS}
    all_module_versions: set[str] = set()
    if modules_dir.is_dir():
        try:
            for entry in sorted(modules_dir.iterdir(), key=lambda p: p.name):
                if not _KERNEL_VER_RE.match(entry.name):
                    continue
                if entry.is_symlink() or not entry.is_dir():
                    continue
                all_module_versions.add(entry.name)
                pkgbase_file = entry / "pkgbase"
                try:
                    pkgbase = pkgbase_file.read_text(encoding="utf-8", errors="replace").strip()
                except OSError:
                    continue
                if pkgbase in releases_by_base:
                    releases_by_base[pkgbase].append((entry.name, entry))
        except OSError:
            pass

    running_modules_present = release in all_module_versions

    matches: list[KernelBootMatch] = []
    any_fail = False
    any_warn = False

    for base in NAUTICAL_KERNELS:
        boot_img = boot_dir / f"vmlinuz-{base}"
        initrd_img = boot_dir / f"initramfs-{base}.img"
        boot_hash, boot_err = _sha256_regular_file(boot_img)
        try:
            info = initrd_img.lstat()
            initrd_present = stat.S_ISREG(info.st_mode) and info.st_size > 0
        except OSError:
            initrd_present = False
        installed_vers = tuple(ver for ver, _ in releases_by_base[base])

        if boot_err == "permission denied":
            any_warn = True
            matches.append(
                KernelBootMatch(
                    pkgbase=base,
                    boot_image_present=True,
                    initramfs_present=initrd_present,
                    boot_sha256_short=None,
                    matched_module_version=None,
                    installed_module_versions=installed_vers,
                    sha256_matches=False,
                    status="restricted",
                    reason=f"Permission denied reading {boot_img}.",
                )
            )
            continue

        if boot_hash is None:
            any_fail = True
            matches.append(
                KernelBootMatch(
                    pkgbase=base,
                    boot_image_present=False,
                    initramfs_present=initrd_present,
                    boot_sha256_short=None,
                    matched_module_version=None,
                    installed_module_versions=installed_vers,
                    sha256_matches=False,
                    status="fail",
                    reason=f"/boot/vmlinuz-{base} is missing or unreadable ({boot_err}). Verify /boot is mounted.",
                )
            )
            continue

        matched_ver: Optional[str] = None
        for ver, mod_path in releases_by_base[base]:
            mod_hash, _ = _sha256_regular_file(mod_path / "vmlinuz")
            if mod_hash and mod_hash == boot_hash:
                matched_ver = ver
                break

        short_hash = boot_hash[:12]
        if matched_ver and initrd_present:
            matches.append(
                KernelBootMatch(
                    pkgbase=base,
                    boot_image_present=True,
                    initramfs_present=True,
                    boot_sha256_short=short_hash,
                    matched_module_version=matched_ver,
                    installed_module_versions=installed_vers,
                    sha256_matches=True,
                    status="ok",
                    reason=f"SHA256 {short_hash} matches /usr/lib/modules/{matched_ver} with initramfs present.",
                )
            )
        elif matched_ver and not initrd_present:
            any_fail = True
            matches.append(
                KernelBootMatch(
                    pkgbase=base,
                    boot_image_present=True,
                    initramfs_present=False,
                    boot_sha256_short=short_hash,
                    matched_module_version=matched_ver,
                    installed_module_versions=installed_vers,
                    sha256_matches=True,
                    status="fail",
                    reason=f"Kernel matches {matched_ver} ({short_hash}), but initramfs-{base}.img is missing, empty or unreadable.",
                )
            )
        else:
            any_fail = True
            matches.append(
                KernelBootMatch(
                    pkgbase=base,
                    boot_image_present=True,
                    initramfs_present=initrd_present,
                    boot_sha256_short=short_hash,
                    matched_module_version=None,
                    installed_module_versions=installed_vers,
                    sha256_matches=False,
                    status="fail",
                    reason=(
                        f"/boot/vmlinuz-{base} ({short_hash}) does not match any /usr/lib/modules/*/vmlinuz. "
                        "Check that /boot was mounted during the last kernel update."
                    ),
                )
            )

    reboot_recommended = bool(all_module_versions) and not running_modules_present
    if reboot_recommended:
        any_warn = True
    if not boot_mount_ok:
        any_warn = True

    if any_fail:
        overall = "fail"
        reason = "One or more /boot kernel images do not match /usr/lib/modules or lack initramfs."
    elif reboot_recommended:
        overall = "warn"
        reason = f"Running kernel {release} is older than installed /usr/lib/modules; reboot when convenient."
    elif not boot_mount_ok:
        overall = "warn"
        reason = f"/boot mount is '{boot_mount_fstype or 'not separately mounted'}' (Nautical expects ext4 /boot)."
    elif any_warn:
        overall = "warn"
        reason = "Kernel verification partially restricted by permissions."
    else:
        overall = "ok"
        reason = f"Running {release}; linux and linux-lts match /usr/lib/modules by SHA256 on mounted ext4 /boot."

    return KernelMaintenanceStatus(
        running_release=release,
        running_is_lts=running_is_lts,
        running_modules_present=running_modules_present,
        reboot_recommended=reboot_recommended,
        boot_mount_fstype=boot_mount_fstype,
        boot_mount_ok=boot_mount_ok,
        esp_mount_fstype=esp_mount_fstype,
        esp_mount_ok=esp_mount_ok,
        matches=tuple(matches),
        status=overall,
        reason=reason,
    )


def inspect_disk_headroom(
    paths: Sequence[tuple[str, Path, int]] = (
        ("/", Path("/"), 10 * GIB),
        ("/boot", Path("/boot"), 150 * MIB),
    ),
) -> tuple[DiskHeadroom, ...]:
    """Inspect free disk headroom on / and /boot using read-only disk_usage."""
    results: list[DiskHeadroom] = []
    for label, path, warn_free_bytes in paths:
        try:
            usage = shutil.disk_usage(path)
        except PermissionError:
            results.append(
                DiskHeadroom(
                    mountpoint=label,
                    readable=False,
                    total_bytes=0,
                    free_bytes=0,
                    used_percent=0.0,
                    status="restricted",
                    reason=f"Permission denied reading disk headroom for {label}.",
                )
            )
            continue
        except OSError as exc:
            results.append(
                DiskHeadroom(
                    mountpoint=label,
                    readable=False,
                    total_bytes=0,
                    free_bytes=0,
                    used_percent=0.0,
                    status="warn",
                    reason=f"Cannot inspect {label}: {exc}",
                )
            )
            continue

        used_pct = (usage.used / usage.total * 100.0) if usage.total > 0 else 0.0
        free_str = (
            f"{usage.free / GIB:.1f} GiB" if usage.free >= GIB else f"{usage.free / MIB:.0f} MiB"
        )
        if usage.free < warn_free_bytes // 2 or used_pct >= 95.0:
            status = "fail"
            reason = f"Critically low space on {label}: {free_str} free ({used_pct:.0f}% used)."
        elif usage.free < warn_free_bytes or used_pct >= 85.0:
            status = "warn"
            reason = f"Low headroom on {label}: {free_str} free ({used_pct:.0f}% used). Free space before updating."
        else:
            status = "ok"
            reason = f"{free_str} free ({used_pct:.0f}% used)."

        results.append(
            DiskHeadroom(
                mountpoint=label,
                readable=True,
                total_bytes=usage.total,
                free_bytes=usage.free,
                used_percent=round(used_pct, 1),
                status=status,
                reason=reason,
            )
        )
    return tuple(results)


def inspect_snapper_availability(
    runner: CommandRunner = default_command_runner,
    which: Callable[[str], Optional[str]] = shutil.which,
    snapper_root_conf: Path = Path("/etc/snapper/configs/root"),
    alpm_hooks_dir: Path = Path("/usr/share/libalpm/hooks"),
) -> SnapperAvailability:
    """Read-only check of root Snapper availability with graceful permission handling."""
    installed = bool(which("snapper"))
    snap_pac_detected = False
    try:
        if alpm_hooks_dir.is_dir():
            snap_pac_detected = any(
                "snap-pac" in p.name for p in alpm_hooks_dir.iterdir()
            )
    except OSError:
        pass

    conf_state = "missing"
    try:
        cst = os.lstat(snapper_root_conf)
        if stat.S_ISREG(cst.st_mode):
            snapper_root_conf.read_text(encoding="utf-8", errors="replace")
            conf_state = "readable"
    except PermissionError:
        conf_state = "restricted"
    except OSError:
        conf_state = "missing"

    if not installed:
        return SnapperAvailability(
            installed=False,
            config_file_state=conf_state,
            list_accessible=False,
            snapshot_count=None,
            snap_pac_detected=snap_pac_detected,
            status="info",
            reason="Snapper is not installed. Use external rsync backups before system updates.",
        )

    snaps, err_msg = list_snapshots(config="root", runner=runner, which=which)
    if err_msg is None:
        pac_note = " (snap-pac hooks detected)" if snap_pac_detected else ""
        count = saved_snapshot_count(snaps)
        return SnapperAvailability(
            installed=True,
            config_file_state=conf_state,
            list_accessible=True,
            snapshot_count=count,
            snap_pac_detected=snap_pac_detected,
            status="ok" if count else "warn",
            reason=(f"Snapper lists {count} saved root snapshot(s){pac_note}." if count else
                    "No saved root snapshots found. Entry #0 represents the running system."),
        )

    low_err = err_msg.lower()
    if any(tok in low_err for tok in ("permission", "no permissions", "not permitted", "access denied")):
        return SnapperAvailability(
            installed=True,
            config_file_state=conf_state,
            list_accessible=False,
            snapshot_count=None,
            snap_pac_detected=snap_pac_detected,
            status="info",
            reason=(
                "Snapper is installed, but listing root snapshots requires root/ALLOW_USERS permissions. "
                "Verify manually with `sudo snapper -c root list`."
            ),
        )

    return SnapperAvailability(
        installed=True,
        config_file_state=conf_state,
        list_accessible=False,
        snapshot_count=None,
        snap_pac_detected=snap_pac_detected,
        status="warn",
        reason=f"Root Snapper unavailable: {err_msg}",
    )


def scan_etc_pacnew(
    etc_dir: Path = Path("/etc"),
    max_depth: int = 4,
    max_results: int = 50,
    max_dirs_visited: int = 1500,
) -> PacnewReport:
    """Safely bounded, read-only scan of /etc for orphan .pacnew and .pacsave files."""
    if not etc_dir.is_dir():
        return PacnewReport(
            pacnew_files=(),
            pacsave_files=(),
            restricted_dirs=0,
            truncated=False,
            status="info",
            reason=f"{etc_dir} is not accessible.",
        )

    pacnew: list[str] = []
    pacsave: list[str] = []
    restricted_dirs = 0
    truncated = False
    dirs_visited = 0

    stack: list[tuple[Path, int]] = [(etc_dir, 0)]
    while stack:
        current, depth = stack.pop()
        if dirs_visited >= max_dirs_visited:
            truncated = True
            break
        dirs_visited += 1
        try:
            with os.scandir(current) as it:
                entries = sorted(it, key=lambda e: e.name)
        except PermissionError:
            restricted_dirs += 1
            continue
        except OSError:
            continue

        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth < max_depth:
                        stack.append((Path(entry.path), depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    name = entry.name
                    if name.endswith(".pacnew"):
                        if len(pacnew) < max_results:
                            pacnew.append(entry.path)
                        else:
                            truncated = True
                    elif name.endswith(".pacsave"):
                        if len(pacsave) < max_results:
                            pacsave.append(entry.path)
                        else:
                            truncated = True
            except PermissionError:
                restricted_dirs += 1
            except OSError:
                continue

    total = len(pacnew) + len(pacsave)
    if total > 0:
        status = "warn"
        reason = (
            f"Found {len(pacnew)} .pacnew and {len(pacsave)} .pacsave file(s) in {etc_dir}. "
            "Review and merge manually before the next upgrade."
        )
    elif restricted_dirs > 0:
        status = "info"
        reason = f"No .pacnew/.pacsave files in readable /etc paths ({restricted_dirs} restricted dir(s) skipped)."
    else:
        status = "ok"
        reason = "No orphan .pacnew or .pacsave files found in /etc."

    return PacnewReport(
        pacnew_files=tuple(sorted(pacnew)),
        pacsave_files=tuple(sorted(pacsave)),
        restricted_dirs=restricted_dirs,
        truncated=truncated,
        status=status,
        reason=reason,
    )


def inspect_pacman_lock(lock_path: Path = Path("/var/lib/pacman/db.lck")) -> PacmanLockStatus:
    """Read-only check for /var/lib/pacman/db.lck (never deletes or modifies it)."""
    locked = os.path.lexists(lock_path)
    if locked:
        return PacmanLockStatus(
            locked=True,
            lock_path=str(lock_path),
            status="warn",
            reason=(
                f"Lock file {lock_path} is present. A pacman operation may be running, or a previous "
                "one was interrupted. Check `pgrep -a pacman` before taking any action."
            ),
        )
    return PacmanLockStatus(
        locked=False,
        lock_path=str(lock_path),
        status="ok",
        reason="No pacman database lock file present.",
    )


def has_recovery_entries(grub_text: str) -> bool:
    """Match distinct normal and LTS text boots with their own initramfs."""
    found = set()
    pending = None
    for line in grub_text.splitlines():
        words = line.partition("#")[0].split()
        if not words:
            continue
        if words[0] in ("menuentry", "}"):
            pending = None
        elif words[0] in ("linux", "linuxefi"):
            pending = None
            if len(words) < 3 or "nautical.snapshot=1" in words:
                continue
            kernel = words[1].rsplit("/", 1)[-1]
            if kernel not in ("vmlinuz-linux", "vmlinuz-linux-lts"):
                continue
            text = "systemd.unit=multi-user.target" in words
            if not text or "nomodeset" in words:
                pending = (kernel.removeprefix("vmlinuz-"), text)
        elif pending and words[0] in ("initrd", "initrdefi"):
            if any(w.rsplit("/", 1)[-1] == f"initramfs-{pending[0]}.img" for w in words[1:]):
                found.add(pending)
            pending = None
    return {("linux", False), ("linux-lts", False), ("linux-lts", True)} <= found


def build_bootable_recovery_checks(
    mounts: Sequence[MountEntry],
    kernels: KernelMaintenanceStatus,
    snapper: SnapperAvailability,
    grub_cfg_path: Path = Path("/boot/grub/grub.cfg"),
) -> tuple[RecoveryCheckItem, ...]:
    """Build concise bootable recovery readiness checks aligned to Nautical's Arch layout."""
    mount_map = {m.target: m for m in mounts}
    root_m = mount_map.get("/")
    boot_m = mount_map.get("/boot")
    esp_m = mount_map.get("/boot/efi") or mount_map.get("/efi")

    items: list[RecoveryCheckItem] = []

    # 1. Root Btrfs @
    if root_m and root_m.fstype.lower() == "btrfs" and (root_m.subvol or "").lstrip("/") == "@":
        items.append(RecoveryCheckItem("root_btrfs", "Root Btrfs @ subvolume", "ok", "Mounted at / with subvol=@."))
    else:
        actual = f"{root_m.fstype} ({root_m.subvol})" if root_m else "unknown"
        items.append(
            RecoveryCheckItem(
                "root_btrfs",
                "Root Btrfs @ subvolume",
                "warn",
                f"Detected {actual}; Nautical default is Btrfs subvol=@.",
            )
        )

    # 2. Separate ext4 /boot and FAT32 /boot/efi
    if boot_m and boot_m.fstype.lower() == "ext4" and esp_m and esp_m.fstype.lower() in {"vfat", "fat32", "fat"}:
        items.append(
            RecoveryCheckItem(
                "boot_layout",
                "Separate ext4 /boot & FAT32 ESP",
                "ok",
                f"/boot ({boot_m.fstype}) and {esp_m.target} ({esp_m.fstype}) mounted. Neither is covered by Btrfs snapshots.",
            )
        )
    else:
        items.append(
            RecoveryCheckItem(
                "boot_layout",
                "Separate ext4 /boot & FAT32 ESP",
                "warn",
                "Expected separate ext4 /boot and vfat /boot/efi mounts. Verify `findmnt /boot /boot/efi`.",
            )
        )

    # 3. Dual kernels + SHA256 match
    all_matched = all(m.sha256_matches and m.initramfs_present for m in kernels.matches)
    items.append(
        RecoveryCheckItem(
            "dual_kernels",
            "Dual kernels (linux + linux-lts) SHA256 match",
            "ok" if all_matched else kernels.status,
            "Both linux and linux-lts boot images match /usr/lib/modules." if all_matched else kernels.reason,
        )
    )

    # 4. GRUB menu check (read-only)
    try:
        grub_text = grub_cfg_path.read_text(encoding="utf-8", errors="replace")
        if has_recovery_entries(grub_text):
            items.append(
                RecoveryCheckItem(
                    "grub_menu",
                    "GRUB dual-kernel & LTS text recovery",
                    "ok",
                    "grub.cfg includes linux, linux-lts, and text recovery entries.",
                )
            )
        else:
            items.append(
                RecoveryCheckItem(
                    "grub_menu",
                    "GRUB dual-kernel & LTS text recovery",
                    "warn",
                    "grub.cfg is missing one of linux, linux-lts, or text recovery entries.",
                )
            )
    except PermissionError:
        items.append(
            RecoveryCheckItem(
                "grub_menu",
                "GRUB dual-kernel & LTS text recovery",
                "restricted",
                f"Permission denied reading {grub_cfg_path}. Verify with `sudo grep vmlinuz-linux {grub_cfg_path}`.",
            )
        )
    except OSError:
        items.append(
            RecoveryCheckItem(
                "grub_menu",
                "GRUB dual-kernel & LTS text recovery",
                "warn",
                f"{grub_cfg_path} not readable. Verify /boot is mounted.",
            )
        )

    # 5. Root Snapper readiness
    items.append(
        RecoveryCheckItem(
            "snapper_root",
            "Root Snapper availability",
            snapper.status,
            snapper.reason,
        )
    )

    return tuple(items)


def get_full_update_recipe(mounts: Optional[Sequence[MountEntry]] = None) -> tuple[UpdateRecipeStep, ...]:
    """Return the review-only recipe for a full, safe Arch Linux update on Nautical."""
    if mounts is not None:
        by_target = {m.target: m for m in mounts}
        root, boot = by_target.get("/"), by_target.get("/boot")
        if not (root and root.fstype == "btrfs" and root.subvol in ("@", "/@")
                and "rw" in root.options.split(",") and boot and boot.fstype == "ext4"
                and "rw" in boot.options.split(",")):
            return (UpdateRecipeStep(
                step_number=1,
                title="Return to the installed system before updating",
                guidance=(
                    "Updates need the installed writable Btrfs /@ root and ext4 /boot. "
                    "If you selected a temporary snapshot or rescue clone, reboot and choose "
                    "Nautical Linux or Nautical Linux LTS. Check the mounts again before updating."
                ),
            ),)
    return (
        UpdateRecipeStep(
            step_number=1,
            title="Pre-Update Checks (No Partial Refresh)",
            guidance=(
                "Never run partial upgrades (`pacman -Sy <pkg>`). Confirm /boot and / have ample "
                "headroom, /boot is mounted ext4, no stale pacman lock exists, and check Arch news."
            ),
            commands=(
                "nautical-recovery maintenance",
                "df -h / /boot /boot/efi",
            ),
        ),
        UpdateRecipeStep(
            step_number=2,
            title="Create a Named Root Snapshot Before Updating",
            guidance=(
                "Take an explicit root snapshot before upgrading (snap-pac also creates pre/post "
                "snapshots when active). Remember: /boot (ext4) and /boot/efi (FAT32) are outside Btrfs."
            ),
            commands=(
                "pkexec snapper -c root create --type single --cleanup-algorithm number --description \"before-full-update\"",
            ),
        ),
        UpdateRecipeStep(
            step_number=3,
            title="Run a Full Synchronized System Upgrade",
            guidance=(
                "Upgrade all repository packages together in one transaction so kernels, nvidia-open "
                "drivers, and libraries stay in lockstep."
            ),
            commands=(
                "sudo pacman -Syu",
            ),
        ),
        UpdateRecipeStep(
            step_number=4,
            title="Post-Update Verification & .pacnew Review",
            guidance=(
                "Re-run read-only maintenance diagnostics to confirm /boot vmlinuz SHA256 hashes match "
                "/usr/lib/modules, review any .pacnew/.pacsave files, and check systemd services."
            ),
            commands=(
                "nautical-recovery maintenance",
                "pacman -Q linux linux-lts nvidia-open nvidia-open-lts",
                "systemctl --failed",
                r"sudo find /etc -xdev -type f \( -name '*.pacnew' -o -name '*.pacsave' \) -print",
            ),
        ),
        UpdateRecipeStep(
            step_number=5,
            title="Manual Reboot or Soft-Reboot",
            guidance=(
                "Use a full reboot (`systemctl reboot`) whenever linux, linux-lts, nvidia-open*, "
                "microcode, or systemd were updated. Use `systemctl soft-reboot` ONLY for userspace-only "
                "updates when the kernel did not change. If mainline linux regresses, select linux-lts "
                "or Nautical Text Recovery directly from the GRUB menu."
            ),
            commands=(
                "systemctl reboot        # required after kernel / driver / systemd updates",
                "systemctl soft-reboot   # manual option for userspace-only updates",
            ),
        ),
    )


def run_maintenance_diagnostics(
    runner: CommandRunner = default_command_runner,
    which: Callable[[str], Optional[str]] = shutil.which,
    pacman_log_path: Path = Path("/var/log/pacman.log"),
    proc_mounts_path: Path = Path("/proc/mounts"),
    boot_dir: Path = Path("/boot"),
    modules_dir: Path = Path("/usr/lib/modules"),
    etc_dir: Path = Path("/etc"),
    lock_path: Path = Path("/var/lib/pacman/db.lck"),
    grub_cfg_path: Path = Path("/boot/grub/grub.cfg"),
    snapper_root_conf: Path = Path("/etc/snapper/configs/root"),
    alpm_hooks_dir: Path = Path("/usr/share/libalpm/hooks"),
    disk_paths: Optional[Sequence[tuple[str, Path, int]]] = None,
    running_release: Optional[str] = None,
) -> MaintenanceReport:
    """Gather all read-only System Maintenance diagnostics in one pass."""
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

    pacman_history = parse_pacman_log(log_path=pacman_log_path)
    kernels = inspect_kernels_and_boot(
        mounts=mounts,
        boot_dir=boot_dir,
        modules_dir=modules_dir,
        running_release=running_release,
    )
    headroom = inspect_disk_headroom(
        paths=disk_paths if disk_paths is not None else (("/", Path("/"), 10 * GIB), ("/boot", boot_dir, 150 * MIB))
    )
    snapper = inspect_snapper_availability(
        runner=runner,
        which=which,
        snapper_root_conf=snapper_root_conf,
        alpm_hooks_dir=alpm_hooks_dir,
    )
    pacnew = scan_etc_pacnew(etc_dir=etc_dir)
    pacman_lock = inspect_pacman_lock(lock_path=lock_path)
    recovery_checks = build_bootable_recovery_checks(
        mounts=mounts,
        kernels=kernels,
        snapper=snapper,
        grub_cfg_path=grub_cfg_path,
    )

    return MaintenanceReport(
        pacman_history=pacman_history,
        kernels=kernels,
        disk_headroom=headroom,
        snapper=snapper,
        pacnew=pacnew,
        pacman_lock=pacman_lock,
        recovery_checks=recovery_checks,
        update_recipe=get_full_update_recipe(mounts),
    )
