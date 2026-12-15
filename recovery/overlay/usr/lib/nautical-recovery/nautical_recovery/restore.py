"""Local read-only backup browser and non-destructive restore to NEW paths.

Guarantees:
- Restores regular files AND empty directories (including empty top-level
  selections and mixed nested folders), deduplicating nested selections.
- Preserves content, timestamps, and safe mode bits (0o777 mask; strips
  SUID/SGID/sticky) for regular files.
- Never overwrites existing files.
- Never traverses parent symlinks or symlinks of any kind.
- Handles symlinks and special files (FIFO/socket/device) transparently without
  blocking, reporting them explicitly as unsupported.
- Uses POSIX dir_fd + O_NOFOLLOW + O_NONBLOCK + O_EXCL on Linux/POSIX and
  equivalent lstat + O_EXCL checks on non-POSIX hosts.
- Re-validates source and destination safety at execution time if changed since preview.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence
import os
import stat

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

_SAFE_FILE_MODE_MASK = 0o777
_DEFAULT_DIR_MODE = 0o755
_COPY_CHUNK_BYTES = 1024 * 1024
_USE_POSIX_DIRFD = os.name == "posix" and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")


def _normalize_abs_no_follow(raw_path: Path | str) -> Path:
    """Lexically normalize a path to absolute without following symlinks."""
    return Path(os.path.abspath(os.path.expanduser(str(raw_path))))


def _assert_no_symlinks_in_path(path: Path, *, label: str) -> None:
    """Reject any symlink component along existing prefixes of an absolute path."""
    parts = path.parts
    if not parts:
        raise ValueError(f"{label} path is empty.")
    current = Path(parts[0])
    for part in parts[1:]:
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            break
        except OSError as exc:
            raise ValueError(f"Cannot inspect {label} component {current}: {exc}") from exc
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f"{label} contains a symlink component (not allowed): {current}")


def _is_forbidden_restore_target(path: Path) -> bool:
    """Block restoring into root or critical system/boot directories."""
    posix = path.as_posix().rstrip("/") or "/"
    if posix == "/":
        return True
    for prefix in FORBIDDEN_RESTORE_ROOTS:
        if posix == prefix or posix.startswith(prefix + "/"):
            return True
    return False


def _normalize_relative_selection(relative_path: str) -> tuple[str, tuple[str, ...]]:
    """Validate a relative path inside backup_root and return (posix_str, parts)."""
    rel = relative_path.strip().replace("\\", "/")
    if not rel or rel.startswith("/") or rel.startswith("~"):
        raise ValueError(f"Selection must be a relative path inside the backup: {relative_path!r}")
    # Reject Windows drive prefixes like C:foo
    if len(rel) >= 2 and rel[1] == ":":
        raise ValueError(f"Selection must be a relative path inside the backup: {relative_path!r}")
    raw_parts = [p for p in rel.split("/") if p != ""]
    if not raw_parts:
        raise ValueError(f"Selection cannot be empty: {relative_path!r}")
    for part in raw_parts:
        if part in (".", ".."):
            raise ValueError(f"Path traversal ('{part}') is not allowed: {relative_path!r}")
    return "/".join(raw_parts), tuple(raw_parts)


def _walk_components_no_symlink(root: Path, parts: Sequence[str]) -> tuple[Path, os.stat_result]:
    """Walk components inside root via lstat, refusing to traverse any symlink parent."""
    current = root
    for idx, part in enumerate(parts):
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError as exc:
            raise ValueError(f"Selected backup item does not exist: {'/'.join(parts)!r}") from exc
        except OSError as exc:
            raise ValueError(f"Cannot inspect backup item {'/'.join(parts)!r}: {exc}") from exc
        if idx < len(parts) - 1:
            if stat.S_ISLNK(st.st_mode):
                raise ValueError(f"Refusing to traverse symlink parent in backup: {current}")
            if not stat.S_ISDIR(st.st_mode):
                raise ValueError(f"Non-directory parent in backup path: {current}")
    return current, st


def _special_file_kind(mode: int) -> str:
    if stat.S_ISFIFO(mode):
        return "FIFO/pipe"
    if stat.S_ISSOCK(mode):
        return "socket"
    if stat.S_ISCHR(mode):
        return "character device"
    if stat.S_ISBLK(mode):
        return "block device"
    return "special file"


def _deduplicate_selections(selected_relative_paths: Sequence[str]) -> list[tuple[str, tuple[str, ...]]]:
    """Normalize and deduplicate nested selections (e.g. 'a' subsumes 'a/b/c')."""
    normalized: list[tuple[str, tuple[str, ...]]] = []
    seen_exact: set[str] = set()
    for raw in selected_relative_paths:
        posix, parts = _normalize_relative_selection(raw)
        if posix not in seen_exact:
            seen_exact.add(posix)
            normalized.append((posix, parts))

    normalized.sort(key=lambda item: (len(item[1]), item[0]))
    kept: list[tuple[str, tuple[str, ...]]] = []
    kept_parts: list[tuple[str, ...]] = []
    for posix, parts in normalized:
        if any(len(anc) < len(parts) and parts[: len(anc)] == anc for anc in kept_parts):
            continue
        kept.append((posix, parts))
        kept_parts.append(parts)
    return kept


def _validate_root_and_dest(backup_root: Path | str, destination_dir: Path | str) -> tuple[Path, Path]:
    """Validate backup_root and destination_dir without following symlinks."""
    root = _normalize_abs_no_follow(backup_root)
    _assert_no_symlinks_in_path(root, label="Backup root")
    try:
        root_st = os.lstat(root)
    except OSError as exc:
        raise ValueError(f"Backup root does not exist or is unreadable: {root}") from exc
    if not stat.S_ISDIR(root_st.st_mode):
        raise ValueError(f"Backup root is not a directory: {root}")

    dest = _normalize_abs_no_follow(destination_dir)
    _assert_no_symlinks_in_path(dest, label="Restore destination")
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

    try:
        root.relative_to(dest)
        raise ValueError("Restore destination cannot be an ancestor of the backup directory.")
    except ValueError as exc:
        if "cannot be an ancestor" in str(exc):
            raise

    return root, dest


def list_backup_entries(
    backup_root: Path | str,
    subpath: str = "",
    max_entries: int = 500,
) -> list[BackupEntry]:
    """Read-only listing of entries inside a local backup directory (no symlink traversal)."""
    root = _normalize_abs_no_follow(backup_root)
    _assert_no_symlinks_in_path(root, label="Backup root")
    try:
        root_st = os.lstat(root)
    except OSError as exc:
        raise ValueError(f"Backup directory does not exist: {root}") from exc
    if not stat.S_ISDIR(root_st.st_mode):
        raise ValueError(f"Backup directory is not a directory: {root}")

    if subpath.strip():
        _posix, parts = _normalize_relative_selection(subpath)
        target_dir, st = _walk_components_no_symlink(root, parts)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise ValueError(f"Backup subpath is not a regular directory: {subpath!r}")
    else:
        target_dir = root

    entries: list[BackupEntry] = []
    raw_children = sorted(
        os.scandir(target_dir),
        key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()),
    )
    for child in raw_children[:max_entries]:
        child_path = Path(child.path)
        rel = child_path.relative_to(root).as_posix()
        try:
            st = child.stat(follow_symlinks=False)
            is_dir = stat.S_ISDIR(st.st_mode)
            size = 0 if is_dir else st.st_size
            mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except OSError:
            is_dir = False
            size = 0
            mtime = ""
        entries.append(
            BackupEntry(
                relative_path=rel,
                is_dir=is_dir,
                size_bytes=size,
                mtime_iso=mtime,
            )
        )
    return entries


def _check_target_path_safety(dest: Path, rel_parts: Sequence[str], is_dir: bool) -> list[str]:
    """Verify no symlink exists along target path and no file would be overwritten."""
    issues: list[str] = []
    current = dest
    for idx, part in enumerate(rel_parts):
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            break
        except OSError as exc:
            issues.append(f"Cannot inspect target path {current}: {exc}")
            break

        if stat.S_ISLNK(st.st_mode):
            issues.append(f"Target path is a symlink (will not traverse or overwrite): {current}")
            break
        is_last = idx == len(rel_parts) - 1
        if not is_last:
            if not stat.S_ISDIR(st.st_mode):
                issues.append(f"Target parent exists and is not a directory: {current}")
                break
        else:
            if is_dir:
                if not stat.S_ISDIR(st.st_mode):
                    issues.append(f"Target exists as a non-directory (will not overwrite): {current}")
            else:
                issues.append(f"Target already exists (will not overwrite): {current}")
    return issues


def plan_restore(
    backup_root: Path | str,
    selected_relative_paths: Sequence[str],
    destination_dir: Path | str,
) -> RestorePlan:
    """Build a read-only preview plan to restore regular files and empty dirs to NEW paths."""
    root, dest = _validate_root_and_dest(backup_root, destination_dir)

    if not selected_relative_paths:
        raise ValueError("Select at least one file or folder from the backup to restore.")

    deduped = _deduplicate_selections(selected_relative_paths)

    items: list[RestoreItem] = []
    conflicts: list[str] = []
    unsupported: list[str] = []
    seen_rel: set[str] = set()
    total_bytes = 0

    def _add_dir_item(src_path: Path, rel_posix: str, rel_parts: tuple[str, ...], st: os.stat_result) -> None:
        if rel_posix in seen_rel:
            return
        seen_rel.add(rel_posix)
        tgt = dest / rel_posix
        conflicts.extend(_check_target_path_safety(dest, rel_parts, is_dir=True))
        dir_mode = (stat.S_IMODE(st.st_mode) & _SAFE_FILE_MODE_MASK) | 0o700
        items.append(
            RestoreItem(
                relative_path=rel_posix,
                source_path=src_path,
                target_path=tgt,
                size_bytes=0,
                is_dir=True,
                mode=dir_mode,
            )
        )

    def _add_file_item(src_path: Path, rel_posix: str, rel_parts: tuple[str, ...], st: os.stat_result) -> None:
        nonlocal total_bytes
        if rel_posix in seen_rel:
            return
        seen_rel.add(rel_posix)
        tgt = dest / rel_posix
        conflicts.extend(_check_target_path_safety(dest, rel_parts, is_dir=False))
        safe_mode = stat.S_IMODE(st.st_mode) & _SAFE_FILE_MODE_MASK
        items.append(
            RestoreItem(
                relative_path=rel_posix,
                source_path=src_path,
                target_path=tgt,
                size_bytes=st.st_size,
                is_dir=False,
                mode=safe_mode,
            )
        )
        total_bytes += st.st_size

    def _scan_dir(dir_path: Path, rel_parts: tuple[str, ...]) -> None:
        try:
            with os.scandir(dir_path) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            conflicts.append(f"Cannot read backup directory {'/'.join(rel_parts)}: {exc}")
            return

        for entry in entries:
            child_parts = (*rel_parts, entry.name)
            child_rel = "/".join(child_parts)
            child_path = Path(entry.path)
            try:
                cst = entry.stat(follow_symlinks=False)
            except OSError as exc:
                conflicts.append(f"Cannot stat backup entry {child_rel}: {exc}")
                continue

            if stat.S_ISLNK(cst.st_mode):
                unsupported.append(f"Unsupported symlink skipped (not followed): {child_rel}")
            elif stat.S_ISDIR(cst.st_mode):
                _add_dir_item(child_path, child_rel, child_parts, cst)
                _scan_dir(child_path, child_parts)
            elif stat.S_ISREG(cst.st_mode):
                _add_file_item(child_path, child_rel, child_parts, cst)
            else:
                kind = _special_file_kind(cst.st_mode)
                unsupported.append(f"Unsupported special file ({kind}) skipped: {child_rel}")

    for rel_posix, rel_parts in deduped:
        src, st = _walk_components_no_symlink(root, rel_parts)
        if stat.S_ISLNK(st.st_mode):
            unsupported.append(f"Unsupported symlink skipped (not followed): {rel_posix}")
        elif stat.S_ISDIR(st.st_mode):
            _add_dir_item(src, rel_posix, rel_parts, st)
            _scan_dir(src, rel_parts)
        elif stat.S_ISREG(st.st_mode):
            _add_file_item(src, rel_posix, rel_parts, st)
        else:
            kind = _special_file_kind(st.st_mode)
            unsupported.append(f"Unsupported special file ({kind}) skipped: {rel_posix}")

    if not items and not conflicts:
        if unsupported:
            conflicts.append(
                "Nothing restorable: all selected entries are unsupported symlinks or special files."
            )
        else:
            conflicts.append("No files or directories to restore.")

    return RestorePlan(
        backup_root=root,
        destination_dir=dest,
        items=tuple(items),
        total_bytes=total_bytes,
        conflicts=tuple(dict.fromkeys(conflicts)),
        unsupported=tuple(unsupported),
    )


# ---- POSIX dir_fd + O_NOFOLLOW exclusive restore helpers ----

def _posix_open_abs_dir_nofollow(path: Path, *, create: bool) -> int:
    """Open an absolute directory step-by-step with O_DIRECTORY | O_NOFOLLOW."""
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    nofollow_flags = dir_flags | os.O_NOFOLLOW
    fd = os.open(path.parts[0], dir_flags)
    try:
        for part in path.parts[1:]:
            try:
                nxt = os.open(part, nofollow_flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, _DEFAULT_DIR_MODE, dir_fd=fd)
                nxt = os.open(part, nofollow_flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def _posix_descend_dir_nofollow(root_fd: int, parts: Sequence[str], *, create: bool) -> int:
    """Descend relative directory parts from root_fd using O_DIRECTORY | O_NOFOLLOW."""
    nofollow_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.dup(root_fd)
    try:
        for part in parts:
            try:
                nxt = os.open(part, nofollow_flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, _DEFAULT_DIR_MODE, dir_fd=fd)
                nxt = os.open(part, nofollow_flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def _posix_restore_dir(src_root_fd: int, dst_root_fd: int, rel_parts: tuple[str, ...], mode: int) -> None:
    # Verify source is still a real directory (not swapped to symlink/file since preview)
    src_check_fd = _posix_descend_dir_nofollow(src_root_fd, rel_parts, create=False)
    os.close(src_check_fd)

    parent_fd = _posix_descend_dir_nofollow(dst_root_fd, rel_parts[:-1], create=True)
    try:
        name = rel_parts[-1]
        safe_dir_mode = (mode & _SAFE_FILE_MODE_MASK) | 0o700 if mode else _DEFAULT_DIR_MODE
        try:
            os.mkdir(name, safe_dir_mode, dir_fd=parent_fd)
        except FileExistsError:
            # Verify existing entry is a real directory, not a symlink or file
            check_fd = os.open(
                name,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=parent_fd,
            )
            os.close(check_fd)
    finally:
        os.close(parent_fd)


def _posix_restore_file(src_root_fd: int, dst_root_fd: int, rel_parts: tuple[str, ...]) -> None:
    src_parent_fd = _posix_descend_dir_nofollow(src_root_fd, rel_parts[:-1], create=False)
    src_fd = -1
    dst_parent_fd = -1
    dst_fd = -1
    try:
        open_src_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0)
        src_fd = os.open(rel_parts[-1], open_src_flags, dir_fd=src_parent_fd)
        st = os.fstat(src_fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"Source changed to non-regular file ({_special_file_kind(st.st_mode)})")

        safe_mode = stat.S_IMODE(st.st_mode) & _SAFE_FILE_MODE_MASK
        dst_parent_fd = _posix_descend_dir_nofollow(dst_root_fd, rel_parts[:-1], create=True)
        create_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        dst_fd = os.open(rel_parts[-1], create_flags, safe_mode, dir_fd=dst_parent_fd)

        while True:
            chunk = os.read(src_fd, _COPY_CHUNK_BYTES)
            if not chunk:
                break
            view = memoryview(chunk)
            written = 0
            while written < len(view):
                written += os.write(dst_fd, view[written:])

        os.fchmod(dst_fd, safe_mode)
        os.utime(dst_fd, ns=(st.st_atime_ns, st.st_mtime_ns))
    finally:
        for fd in (dst_fd, dst_parent_fd, src_fd, src_parent_fd):
            if fd >= 0:
                os.close(fd)


# ---- Non-POSIX fallback (e.g., Windows unit tests) ----

def _fallback_restore_dir(root: Path, dest: Path, rel_parts: tuple[str, ...], mode: int) -> None:
    src_path, src_st = _walk_components_no_symlink(root, rel_parts)
    if stat.S_ISLNK(src_st.st_mode) or not stat.S_ISDIR(src_st.st_mode):
        raise OSError(f"Source is no longer a regular directory: {src_path}")

    current = dest
    _assert_no_symlinks_in_path(dest, label="Restore destination")
    dest.mkdir(parents=True, exist_ok=True)
    for part in rel_parts[:-1]:
        current = current / part
        if os.path.lexists(current):
            st = os.lstat(current)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise OSError(f"Target parent is not a regular directory: {current}")
        else:
            current.mkdir()

    target = current / rel_parts[-1]
    if os.path.lexists(target):
        st = os.lstat(target)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise FileExistsError(f"Refused to overwrite non-directory target: {target}")
    else:
        target.mkdir()
        try:
            os.chmod(target, (mode & _SAFE_FILE_MODE_MASK) | 0o700 if mode else _DEFAULT_DIR_MODE)
        except OSError:
            pass


def _fallback_restore_file(root: Path, dest: Path, rel_parts: tuple[str, ...]) -> None:
    src_path, src_st = _walk_components_no_symlink(root, rel_parts)
    if stat.S_ISLNK(src_st.st_mode) or not stat.S_ISREG(src_st.st_mode):
        raise OSError(f"Source is no longer a regular file: {src_path}")

    _assert_no_symlinks_in_path(dest, label="Restore destination")
    dest.mkdir(parents=True, exist_ok=True)
    current = dest
    for part in rel_parts[:-1]:
        current = current / part
        if os.path.lexists(current):
            st = os.lstat(current)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise OSError(f"Target parent is not a regular directory: {current}")
        else:
            current.mkdir()

    target = current / rel_parts[-1]
    if os.path.lexists(target):
        raise FileExistsError(f"Refused to overwrite existing target: {target}")

    safe_mode = stat.S_IMODE(src_st.st_mode) & _SAFE_FILE_MODE_MASK
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    dst_fd = os.open(target, flags, safe_mode)
    try:
        with src_path.open("rb") as src_fh:
            while True:
                chunk = src_fh.read(_COPY_CHUNK_BYTES)
                if not chunk:
                    break
                view = memoryview(chunk)
                written = 0
                while written < len(view):
                    written += os.write(dst_fd, view[written:])
    finally:
        os.close(dst_fd)

    try:
        os.chmod(target, safe_mode)
    except OSError:
        pass
    os.utime(target, ns=(src_st.st_atime_ns, src_st.st_mtime_ns))


def execute_restore(plan: RestorePlan) -> RestoreResult:
    """Execute a validated non-destructive RestorePlan, creating only NEW files and dirs."""
    if not plan.is_safe:
        return RestoreResult(
            plan=plan,
            ok=False,
            restored_paths=(),
            skipped_paths=tuple(item.target_path for item in plan.items),
            errors=plan.conflicts or ("Restore plan has no items to restore.",),
            unsupported=plan.unsupported,
        )

    # Re-validate root and destination safety in case filesystem changed since preview
    try:
        root, dest = _validate_root_and_dest(plan.backup_root, plan.destination_dir)
    except ValueError as exc:
        return RestoreResult(
            plan=plan,
            ok=False,
            restored_paths=(),
            skipped_paths=tuple(item.target_path for item in plan.items),
            errors=(str(exc),),
            unsupported=plan.unsupported,
        )

    restored_files: list[Path] = []
    restored_dirs: list[Path] = []
    skipped: list[Path] = []
    errors: list[str] = []

    if _USE_POSIX_DIRFD:
        src_root_fd = -1
        dst_root_fd = -1
        try:
            src_root_fd = _posix_open_abs_dir_nofollow(root, create=False)
            dst_root_fd = _posix_open_abs_dir_nofollow(dest, create=True)
            for item in plan.items:
                _, rel_parts = _normalize_relative_selection(item.relative_path)
                try:
                    if item.is_dir:
                        _posix_restore_dir(src_root_fd, dst_root_fd, rel_parts, item.mode)
                        restored_dirs.append(item.target_path)
                    else:
                        _posix_restore_file(src_root_fd, dst_root_fd, rel_parts)
                        restored_files.append(item.target_path)
                except FileExistsError:
                    skipped.append(item.target_path)
                    errors.append(f"Refused to overwrite existing target: {item.target_path}")
                except OSError as exc:
                    skipped.append(item.target_path)
                    errors.append(f"Failed to restore {item.relative_path}: {exc}")
        except OSError as exc:
            errors.append(f"Failed to open restore root/destination safely: {exc}")
            skipped.extend(
                item.target_path
                for item in plan.items
                if item.target_path not in restored_files and item.target_path not in restored_dirs
            )
        finally:
            if dst_root_fd >= 0:
                os.close(dst_root_fd)
            if src_root_fd >= 0:
                os.close(src_root_fd)
    else:
        for item in plan.items:
            _, rel_parts = _normalize_relative_selection(item.relative_path)
            try:
                if item.is_dir:
                    _fallback_restore_dir(root, dest, rel_parts, item.mode)
                    restored_dirs.append(item.target_path)
                else:
                    _fallback_restore_file(root, dest, rel_parts)
                    restored_files.append(item.target_path)
            except FileExistsError:
                skipped.append(item.target_path)
                errors.append(f"Refused to overwrite existing target: {item.target_path}")
            except (OSError, ValueError) as exc:
                skipped.append(item.target_path)
                errors.append(f"Failed to restore {item.relative_path}: {exc}")

    all_restored = tuple(restored_dirs + restored_files)
    return RestoreResult(
        plan=plan,
        ok=len(errors) == 0 and len(all_restored) == len(plan.items),
        restored_paths=all_restored,
        skipped_paths=tuple(skipped),
        errors=tuple(errors),
        restored_files=tuple(restored_files),
        restored_dirs=tuple(restored_dirs),
        unsupported=plan.unsupported,
    )
