"""Safe, non-destructive local rsync backup planner and executor.

Guarantees:
- Never passes --delete, --delete-*, --remove-source-files, or --inplace.
- Always passes --ignore-existing so existing files are never overwritten.
- Writes into a dedicated named/timestamped subdirectory inside the chosen external path.
- Dry-run performs zero filesystem writes.
- Blocks system and boot paths as backup destinations.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, Sequence
import os
import re
import shutil

from .models import (
    BackupPlan,
    BackupResult,
    CommandRunner,
    default_command_runner,
)

DEFAULT_EXCLUDES: tuple[str, ...] = (
    ".cache/",
    "Trash/",
    ".local/share/Trash/",
    "lost+found/",
)

FORBIDDEN_DESTINATIONS: frozenset[str] = frozenset(
    {
        "/",
        "/boot",
        "/efi",
        "/boot/efi",
        "/etc",
        "/usr",
        "/var",
        "/dev",
        "/proc",
        "/sys",
        "/run",
        "/bin",
        "/sbin",
        "/lib",
        "/lib64",
    }
)

_FORBIDDEN_RSYNC_FLAGS: tuple[str, ...] = (
    "--delete",
    "--delete-before",
    "--delete-during",
    "--delete-delay",
    "--delete-after",
    "--delete-excluded",
    "--remove-source-files",
    "--inplace",
    "--force",
    "--prune-empty-dirs",
)

_BACKUP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


def sanitize_backup_name(name: Optional[str], now: Optional[datetime] = None) -> str:
    """Validate or generate a safe backup folder name."""
    if name is None or not name.strip():
        stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
        return f"nautical-backup-{stamp}"

    cleaned = name.strip()
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ValueError("Backup name must be a single folder name without path separators.")
    if not _BACKUP_NAME_RE.match(cleaned):
        raise ValueError(
            "Backup name may only contain letters, digits, dots, hyphens, and underscores (max 80 chars)."
        )
    return cleaned


def _is_forbidden_system_path(path: Path) -> bool:
    """Return True if path points to a critical system or boot directory."""
    resolved_posix = path.resolve().as_posix().rstrip("/") or "/"
    if resolved_posix in FORBIDDEN_DESTINATIONS:
        return True
    for boot_prefix in ("/boot/", "/efi/", "/dev/", "/proc/", "/sys/"):
        if resolved_posix.startswith(boot_prefix):
            return True
    return False


def _is_subpath(child: Path, parent: Path) -> bool:
    """Return True if child is equal to or inside parent."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def assert_safe_rsync_argv(argv: Sequence[str]) -> None:
    """Runtime invariant check ensuring rsync invocation is strictly non-destructive."""
    if not argv or argv[0] != "rsync":
        raise ValueError("Command must invoke rsync directly.")
    if "--ignore-existing" not in argv:
        raise ValueError("Safety invariant violated: --ignore-existing is required.")
    for arg in argv:
        for forbidden in _FORBIDDEN_RSYNC_FLAGS:
            if arg == forbidden or arg.startswith(forbidden + "="):
                raise ValueError(f"Safety invariant violated: forbidden rsync flag {arg!r}.")


def plan_rsync_backup(
    sources: Sequence[Path | str],
    destination_root: Path | str,
    backup_name: Optional[str] = None,
    dry_run: bool = True,
    excludes: Sequence[str] = DEFAULT_EXCLUDES,
    now: Optional[datetime] = None,
) -> BackupPlan:
    """Validate inputs and construct a safe, previewable rsync BackupPlan."""
    if not sources:
        raise ValueError("At least one source path must be selected.")

    resolved_sources: list[Path] = []
    for src in sources:
        p = Path(src).expanduser().resolve()
        if not p.exists():
            raise ValueError(f"Source path does not exist: {p}")
        resolved_sources.append(p)

    dest_root = Path(destination_root).expanduser().resolve()
    if not dest_root.exists() or not dest_root.is_dir():
        raise ValueError(f"Chosen destination path must be an existing directory: {dest_root}")
    if _is_forbidden_system_path(dest_root):
        raise ValueError(
            f"Refusing to write backups into protected system or boot path: {dest_root}"
        )

    for src in resolved_sources:
        if _is_subpath(dest_root, src):
            raise ValueError(
                f"Destination {dest_root} cannot be inside source {src} (would cause recursive copy)."
            )

    safe_name = sanitize_backup_name(backup_name, now=now)
    backup_dir = dest_root / safe_name

    # Build strictly non-destructive rsync command:
    # -r: recursive, -l: symlinks, -p: perms, -t: times, -D: devices/specials
    # --ignore-existing: never overwrite existing files at destination
    # Never uses --delete or --remove-source-files
    argv: list[str] = [
        "rsync",
        "-rlptD",
        "--human-readable",
        "--itemize-changes",
        "--stats",
        "--ignore-existing",
    ]
    if dry_run:
        argv.append("--dry-run")

    clean_excludes: list[str] = []
    for pattern in excludes:
        pat = pattern.strip()
        if pat:
            clean_excludes.append(pat)
            argv.append(f"--exclude={pat}")

    argv.append("--")
    for src in resolved_sources:
        argv.append(str(src))
    argv.append(str(backup_dir) + os.sep)

    assert_safe_rsync_argv(argv)

    return BackupPlan(
        sources=tuple(resolved_sources),
        destination_root=dest_root,
        backup_dir=backup_dir,
        backup_name=safe_name,
        dry_run=dry_run,
        argv=tuple(argv),
        excludes=tuple(clean_excludes),
    )


def parse_rsync_output(stdout: str) -> tuple[tuple[str, ...], str]:
    """Extract itemized file paths and a human-readable summary from rsync stdout."""
    files: list[str] = []
    summary_parts: list[str] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("Number of ", "Total file size:", "Total transferred file size:")):
            summary_parts.append(stripped)
            continue
        # Itemized changes lines look like ">f+++++++++ path/to/file" or "cd+++++++++ dir/"
        if len(line) > 12 and line[11] == " " and line[0] in {">", "<", "c", "h", "."}:
            files.append(line[12:])
    summary = " | ".join(summary_parts[:3]) if summary_parts else f"{len(files)} item(s) listed"
    return tuple(files), summary


def execute_rsync_backup(
    plan: BackupPlan,
    runner: CommandRunner = default_command_runner,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> BackupResult:
    """Execute a validated BackupPlan (dry-run writes nothing; real run creates backup_dir)."""
    assert_safe_rsync_argv(plan.argv)

    if not which("rsync"):
        return BackupResult(
            plan=plan,
            ok=False,
            returncode=127,
            stdout="",
            stderr="rsync is not installed. Install the 'rsync' package to run backups.",
            files_listed=(),
            summary_line="rsync unavailable",
        )

    if not plan.dry_run:
        plan.backup_dir.mkdir(parents=True, exist_ok=True)

    res = runner(plan.argv)
    files_listed, summary_line = parse_rsync_output(res.stdout)
    return BackupResult(
        plan=plan,
        ok=res.ok,
        returncode=res.returncode,
        stdout=res.stdout,
        stderr=res.stderr,
        files_listed=files_listed,
        summary_line=summary_line,
    )
