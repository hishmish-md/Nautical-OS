"""Data models and command runner abstractions for Nautical Recovery."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence
import subprocess


@dataclass(frozen=True)
class CommandResult:
    """Result of executing an external command."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


CommandRunner = Callable[[Sequence[str]], CommandResult]


def default_command_runner(argv: Sequence[str], timeout: int = 120) -> CommandResult:
    """Execute a command safely without shell interpolation."""
    cmd = tuple(str(a) for a in argv)
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        return CommandResult(
            argv=cmd,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )
    except FileNotFoundError as exc:
        return CommandResult(
            argv=cmd,
            returncode=127,
            stdout="",
            stderr=f"Command not found: {cmd[0]} ({exc})",
        )
    except subprocess.TimeoutExpired:
        return CommandResult(
            argv=cmd,
            returncode=124,
            stdout="",
            stderr=f"Command timed out after {timeout}s: {' '.join(cmd)}",
        )
    except OSError as exc:
        return CommandResult(
            argv=cmd,
            returncode=1,
            stdout="",
            stderr=f"OS error running {cmd[0]}: {exc}",
        )


@dataclass(frozen=True)
class MountEntry:
    """Represents a single mounted filesystem entry."""

    target: str
    source: str
    fstype: str
    options: str

    @property
    def subvol(self) -> Optional[str]:
        """Extract Btrfs subvol=... mount option if present."""
        for part in self.options.split(","):
            if part.startswith("subvol="):
                return part.split("=", 1)[1]
        return None


@dataclass(frozen=True)
class KernelInfo:
    """Detected kernel images and GRUB dual-kernel readiness."""

    running_release: str
    installed_kernels: tuple[str, ...]
    has_lts_kernel: bool
    has_grub: bool
    has_grub_btrfs: bool


@dataclass(frozen=True)
class SystemStatus:
    """Read-only probe summary of the workstation's storage, boot, and Snapper layout."""

    root_fstype: str
    root_subvol: Optional[str]
    home_fstype: Optional[str]
    home_subvol: Optional[str]
    boot_mount: Optional[MountEntry]
    esp_mount: Optional[MountEntry]
    boot_on_esp: bool
    esp_covered_by_root_snapshot: bool
    snapper_installed: bool
    snapper_configs: tuple[str, ...]
    snapper_root_ready: bool
    rsync_installed: bool
    pkexec_installed: bool
    kernel_info: KernelInfo
    warnings: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class SnapshotInfo:
    """Metadata for a single Snapper snapshot."""

    number: int
    snap_type: str
    pre_number: Optional[int]
    date: str
    user: str
    cleanup: str
    description: str
    userdata: str = ""
    config: str = "root"


@dataclass(frozen=True)
class SnapshotDiffEntry:
    """Single changed path between two Snapper snapshots."""

    status_flags: str
    path: str

    @property
    def category(self) -> str:
        """Human-readable change category from snapper status flags."""
        if not self.status_flags:
            return "changed"
        lead = self.status_flags[0]
        if lead == "+":
            return "added"
        if lead == "-":
            return "removed"
        if lead == "c":
            return "modified"
        return "metadata"


@dataclass(frozen=True)
class SnapshotDiffSummary:
    """Aggregated summary of differences between two snapshots."""

    config: str
    from_snapshot: int
    to_snapshot: int
    added: int
    removed: int
    modified: int
    metadata_only: int
    entries: tuple[SnapshotDiffEntry, ...]
    truncated: bool = False
    error: Optional[str] = None

    @property
    def total_changes(self) -> int:
        return self.added + self.removed + self.modified + self.metadata_only


@dataclass(frozen=True)
class BackupPlan:
    """Validated plan for a safe, non-destructive local rsync backup."""

    sources: tuple[Path, ...]
    destination_root: Path
    backup_dir: Path
    backup_name: str
    dry_run: bool
    argv: tuple[str, ...]
    excludes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class BackupResult:
    """Outcome of executing a BackupPlan (dry-run or real)."""

    plan: BackupPlan
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    files_listed: tuple[str, ...]
    summary_line: str


@dataclass(frozen=True)
class BackupEntry:
    """Read-only file or directory entry inside a local backup."""

    relative_path: str
    is_dir: bool
    size_bytes: int
    mtime_iso: str


@dataclass(frozen=True)
class RestoreItem:
    """Single file or directory mapping for a non-destructive restore to a new path."""

    relative_path: str
    source_path: Path
    target_path: Path
    size_bytes: int
    is_dir: bool = False
    mode: int = 0


@dataclass(frozen=True)
class RestorePlan:
    """Validated non-destructive restore plan targeting new paths only."""

    backup_root: Path
    destination_dir: Path
    items: tuple[RestoreItem, ...]
    total_bytes: int
    conflicts: tuple[str, ...] = field(default_factory=tuple)
    unsupported: tuple[str, ...] = field(default_factory=tuple)

    @property
    def file_count(self) -> int:
        return sum(1 for item in self.items if not item.is_dir)

    @property
    def dir_count(self) -> int:
        return sum(1 for item in self.items if item.is_dir)

    @property
    def is_safe(self) -> bool:
        return len(self.conflicts) == 0 and len(self.items) > 0


@dataclass(frozen=True)
class RestoreResult:
    """Outcome of executing a RestorePlan."""

    plan: RestorePlan
    ok: bool
    restored_paths: tuple[Path, ...]
    skipped_paths: tuple[Path, ...]
    errors: tuple[str, ...]
    restored_files: tuple[Path, ...] = field(default_factory=tuple)
    restored_dirs: tuple[Path, ...] = field(default_factory=tuple)
    unsupported: tuple[str, ...] = field(default_factory=tuple)
