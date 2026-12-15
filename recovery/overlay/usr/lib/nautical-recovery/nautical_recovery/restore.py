"""Local read-only backup browser and non-destructive restore to NEW paths.

Guarantees:
- Browsing a backup directory is strictly read-only.
- Restores ONLY to NEW paths: never overwrites existing files or directories.
- Refuses to restore into system or boot directories (/boot, /efi, /etc, /usr, etc.).
- Rejects path traversal (..) and symlinks escaping the backup root.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence
import os
import shutil

from .models import (
    BackupEntry,
    RestoreItem,
    RestorePlan,
    RestoreResult,
)

FORBIDDEN_RESTORE_ROOTS: tuple[str, ...] = (
    "/boot",
    "/efi",
    "/boot/efi",
    "/dev",
    "/proc",
    "/sys",
    "/run",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/etc",
)


def _is_forbidden_restore_target(path: Path) -> bool:
    """Block restoring into root or critical system/boot directories."""
    posix = path.resolve().as_posix().rstrip("/") or "/"
    if posix == "/":
        return True
    for prefix in FORBIDDEN_RESTORE_ROOTS:
        if posix == prefix or posix.startswith(prefix + "/"):
            return True
    return False


def _resolve_within(root: Path, relative_path: str) -> Path:
    """Resolve a relative path strictly inside root, preventing traversal escapes."""
    rel = relative_path.strip().replace("\\", "/")
    if not rel or rel.startswith("/") or rel.startswith("~"):
        raise ValueError(f"Selection must be a relative path inside the backup: {relative_path!r}")
    parts = Path(rel).parts
    if ".." in parts:
        raise ValueError(f"Path traversal ('..') is not allowed: {relative_path!r}")

    root_resolved = root.resolve()
    candidate = (root_resolved / rel).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Path escapes backup root: {relative_path!r}") from exc
    return candidate


def list_backup_entries(
    backup_root: Path | str,
    subpath: str = "",
    max_entries: int = 500,
) -> list[BackupEntry]:
    """Read-only listing of entries inside a local backup directory."""
    root = Path(backup_root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Backup directory does not exist: {root}")

    target_dir = root if not subpath.strip() else _resolve_within(root, subpath)
    if not target_dir.exists() or not target_dir.is_dir():
        raise ValueError(f"Backup subpath is not a directory: {subpath!r}")

    entries: list[BackupEntry] = []
    children = sorted(
        target_dir.iterdir(),
        key=lambda p: (not p.is_dir(), p.name.lower()),
    )
    for child in children[:max_entries]:
        rel = child.relative_to(root).as_posix()
        try:
            st = child.lstat()
            size = 0 if child.is_dir() else st.st_size
            mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except OSError:
            size = 0
            mtime = ""
        entries.append(
            BackupEntry(
                relative_path=rel,
                is_dir=child.is_dir(),
                size_bytes=size,
                mtime_iso=mtime,
            )
        )
    return entries


def plan_restore(
    backup_root: Path | str,
    selected_relative_paths: Sequence[str],
    destination_dir: Path | str,
) -> RestorePlan:
    """Build a read-only preview plan to restore selected backup files to NEW paths."""
    root = Path(backup_root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Backup root does not exist: {root}")

    if not selected_relative_paths:
        raise ValueError("Select at least one file or folder from the backup to restore.")

    dest = Path(destination_dir).expanduser().resolve()
    if _is_forbidden_restore_target(dest):
        raise ValueError(
            f"Refusing to restore into protected system or boot path: {dest}. "
            "Choose a new directory under your user home or external storage."
        )

    try:
        dest.relative_to(root)
        raise ValueError("Restore destination cannot be inside the backup directory itself.")
    except ValueError as exc:
        if "cannot be inside" in str(exc):
            raise

    items: list[RestoreItem] = []
    conflicts: list[str] = []
    seen_targets: set[Path] = set()
    total_bytes = 0

    for raw_rel in selected_relative_paths:
        src = _resolve_within(root, raw_rel)
        if not src.exists():
            raise ValueError(f"Selected backup item does not exist: {raw_rel!r}")

        if src.is_dir():
            for dirpath, _dirnames, filenames in os.walk(src, followlinks=False):
                dp = Path(dirpath)
                for fname in sorted(filenames):
                    fpath = dp / fname
                    # Verify resolved file stays within backup root
                    try:
                        fpath.resolve().relative_to(root)
                    except ValueError:
                        conflicts.append(f"Skipped symlink escaping backup root: {fpath}")
                        continue
                    rel_posix = fpath.relative_to(root).as_posix()
                    tgt = dest / rel_posix
                    if tgt in seen_targets:
                        continue
                    seen_targets.add(tgt)
                    size = fpath.stat().st_size if fpath.is_file() else 0
                    if tgt.exists() or tgt.is_symlink():
                        conflicts.append(f"Target already exists (will not overwrite): {tgt}")
                    items.append(
                        RestoreItem(
                            relative_path=rel_posix,
                            source_path=fpath,
                            target_path=tgt,
                            size_bytes=size,
                            is_dir=False,
                        )
                    )
                    total_bytes += size
        else:
            rel_posix = src.relative_to(root).as_posix()
            tgt = dest / rel_posix
            if tgt in seen_targets:
                continue
            seen_targets.add(tgt)
            size = src.stat().st_size if src.is_file() else 0
            if tgt.exists() or tgt.is_symlink():
                conflicts.append(f"Target already exists (will not overwrite): {tgt}")
            items.append(
                RestoreItem(
                    relative_path=rel_posix,
                    source_path=src,
                    target_path=tgt,
                    size_bytes=size,
                    is_dir=False,
                )
            )
            total_bytes += size

    if not items and not conflicts:
        conflicts.append("Selected folder(s) contain no files to restore.")

    return RestorePlan(
        backup_root=root,
        destination_dir=dest,
        items=tuple(items),
        total_bytes=total_bytes,
        conflicts=tuple(conflicts),
    )


def execute_restore(plan: RestorePlan) -> RestoreResult:
    """Execute a validated non-destructive RestorePlan, creating only NEW files."""
    if not plan.is_safe:
        return RestoreResult(
            plan=plan,
            ok=False,
            restored_paths=(),
            skipped_paths=tuple(item.target_path for item in plan.items),
            errors=plan.conflicts or ("Restore plan has no items to restore.",),
        )

    restored: list[Path] = []
    skipped: list[Path] = []
    errors: list[str] = []

    for item in plan.items:
        target = item.target_path
        # Final non-destructive check right before writing
        if target.exists() or target.is_symlink():
            skipped.append(target)
            errors.append(f"Refused to overwrite existing file: {target}")
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if item.source_path.is_symlink():
                skipped.append(target)
                errors.append(f"Skipped symbolic link for safety: {item.relative_path}")
                continue
            shutil.copy2(item.source_path, target)
            restored.append(target)
        except OSError as exc:
            skipped.append(target)
            errors.append(f"Failed to restore {item.relative_path}: {exc}")

    return RestoreResult(
        plan=plan,
        ok=len(errors) == 0 and len(restored) == len(plan.items),
        restored_paths=tuple(restored),
        skipped_paths=tuple(skipped),
        errors=tuple(errors),
    )
