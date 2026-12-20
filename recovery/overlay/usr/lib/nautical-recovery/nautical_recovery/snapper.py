"""Snapper snapshot listing, diff summaries, and polkit-consented root snapshot creation.

Gracefully handles systems where Snapper is absent, unconfigured, or lacks Btrfs root support.
Never invokes sudo or bypasses polkit; snapshot creation always uses explicit `pkexec`.
"""

from __future__ import annotations

from typing import Callable, Optional
import csv
import io
import re
import shutil

from .models import (
    CommandResult,
    CommandRunner,
    SnapshotDiffEntry,
    SnapshotDiffSummary,
    SnapshotInfo,
    default_command_runner,
)

_CONFIG_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_VALID_CLEANUP_ALGORITHMS = frozenset({"number", "timeline", "empty", ""})


def validate_config_name(config: str) -> str:
    """Validate a Snapper configuration name."""
    cleaned = config.strip()
    if not _CONFIG_NAME_RE.match(cleaned):
        raise ValueError(f"Invalid Snapper config name: {config!r}")
    return cleaned


def validate_snapshot_description(description: str) -> str:
    """Validate and normalize a user-provided snapshot name/description."""
    cleaned = description.strip()
    if not cleaned:
        raise ValueError("Snapshot description cannot be empty.")
    if len(cleaned) > 120:
        raise ValueError("Snapshot description must be 120 characters or fewer.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("Snapshot description cannot contain control characters or newlines.")
    return cleaned


def saved_snapshot_count(snapshots: list[SnapshotInfo]) -> int:
    """Keep Snapper's current state (#0) available for diffs, outside backup counts."""
    return sum(s.number > 0 for s in snapshots)


def parse_snapper_csv(stdout: str, config: str = "root") -> list[SnapshotInfo]:
    """Parse Arch Linux `snapper --csvout -c <config> list` output.

    Supports both column orders (number-first or type-first), extra columns such as
    used-space/default/active, quoted fields, and trailing snapshot markers (*, +, -).
    """
    text = stdout.strip()
    if not text:
        return []

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []

    snapshots: list[SnapshotInfo] = []
    for raw_row in reader:
        row = {
            (k or "").strip().lower(): (v or "").strip()
            for k, v in raw_row.items()
        }
        num_raw = (row.get("number") or row.get("#") or "").rstrip("*+- ")
        if not num_raw.isdigit():
            continue
        pre_raw = (row.get("pre-number") or row.get("pre #") or "").rstrip("*+- ")
        pre_num = int(pre_raw) if pre_raw.isdigit() else None
        snapshots.append(
            SnapshotInfo(
                number=int(num_raw),
                snap_type=row.get("type", "single") or "single",
                pre_number=pre_num,
                date=row.get("date", ""),
                user=row.get("user", ""),
                cleanup=row.get("cleanup", ""),
                description=row.get("description", ""),
                userdata=row.get("userdata", ""),
                config=config,
            )
        )
    return snapshots


def parse_snapper_table(stdout: str, config: str = "root") -> list[SnapshotInfo]:
    """Fallback parser for tabular `snapper -c <config> list` output (both column orders)."""
    snapshots: list[SnapshotInfo] = []
    header_map: dict[str, int] = {}

    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped or set(stripped) <= {"-", "+", "|", " "}:
            continue
        if "|" not in stripped:
            continue
        cols = [c.strip() for c in stripped.split("|")]
        lower_cols = [c.lower() for c in cols]
        if not header_map and ("#" in lower_cols or "number" in lower_cols) and "type" in lower_cols:
            header_map = {name: idx for idx, name in enumerate(lower_cols)}
            continue
        if len(cols) < 7:
            continue

        def _col(names: tuple[str, ...], default_idx: int) -> str:
            for n in names:
                idx = header_map.get(n)
                if idx is not None and idx < len(cols):
                    return cols[idx]
            return cols[default_idx] if default_idx < len(cols) else ""

        num_raw = _col(("#", "number"), 0).rstrip("*+- ")
        if not num_raw.isdigit():
            continue
        pre_raw = _col(("pre #", "pre-number"), 2).rstrip("*+- ")
        pre_num = int(pre_raw) if pre_raw.isdigit() else None
        snapshots.append(
            SnapshotInfo(
                number=int(num_raw),
                snap_type=_col(("type",), 1) or "single",
                pre_number=pre_num,
                date=_col(("date",), 3),
                user=_col(("user",), 4),
                cleanup=_col(("cleanup",), 5),
                description=_col(("description",), 6),
                userdata=_col(("userdata",), 7),
                config=config,
            )
        )
    return snapshots


def list_snapshots(
    config: str = "root",
    runner: CommandRunner = default_command_runner,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> tuple[list[SnapshotInfo], Optional[str]]:
    """List Snapper snapshots for a config. Returns (snapshots, optional_error_message)."""
    try:
        cfg = validate_config_name(config)
    except ValueError as exc:
        return [], str(exc)

    if not which("snapper"):
        return [], "Snapper is not installed on this system."

    res = runner(["snapper", "--csvout", "-c", cfg, "list"])
    if res.ok:
        snaps = parse_snapper_csv(res.stdout, config=cfg)
        if snaps or not res.stdout.strip():
            return snaps, None
        return parse_snapper_table(res.stdout, config=cfg), None

    low_err = res.stderr.lower()
    if any(tok in low_err for tok in ("no permissions", "permission denied", "not permitted", "access denied")):
        return [], (
            f"Permission denied listing Snapper '{cfg}' snapshots "
            "(requires root or ALLOW_USERS permission)."
        )

    # Fallback to plain table in case an older snapper version rejects --csvout
    if "unknown option" in low_err or "unrecognized option" in low_err:
        res_plain = runner(["snapper", "-c", cfg, "list"])
        if res_plain.ok:
            return parse_snapper_table(res_plain.stdout, config=cfg), None
        err = res_plain.stderr.strip() or f"snapper exited with code {res_plain.returncode}"
        return [], err

    err = res.stderr.strip() or f"snapper exited with code {res.returncode}"
    return [], err


def build_create_snapshot_command(
    description: str,
    config: str = "root",
    cleanup: str = "number",
) -> tuple[str, ...]:
    """Build the explicit pkexec command to create a named Snapper snapshot."""
    cfg = validate_config_name(config)
    desc = validate_snapshot_description(description)
    cleanup_clean = cleanup.strip().lower()
    if cleanup_clean not in _VALID_CLEANUP_ALGORITHMS:
        raise ValueError(f"Unsupported cleanup algorithm: {cleanup!r}")

    argv = [
        "pkexec",
        "snapper",
        "-c",
        cfg,
        "create",
        "--type",
        "single",
        "--description",
        desc,
        "--print-number",
    ]
    if cleanup_clean:
        argv.extend(["--cleanup-algorithm", cleanup_clean])
    return tuple(argv)


def create_root_snapshot(
    description: str,
    config: str = "root",
    cleanup: str = "number",
    runner: CommandRunner = default_command_runner,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> tuple[Optional[int], CommandResult]:
    """Create a named root snapshot via explicit polkit consent (`pkexec`)."""
    argv = build_create_snapshot_command(description=description, config=config, cleanup=cleanup)

    if not which("snapper"):
        return None, CommandResult(
            argv=argv,
            returncode=127,
            stdout="",
            stderr="Snapper is not installed; cannot create snapshot.",
        )
    if not which("pkexec"):
        return None, CommandResult(
            argv=argv,
            returncode=127,
            stdout="",
            stderr="polkit 'pkexec' is not installed; refusing to create root snapshot without explicit polkit consent.",
        )

    res = runner(argv)
    if not res.ok:
        return None, res

    snap_num: Optional[int] = None
    for token in res.stdout.strip().splitlines():
        if token.strip().isdigit():
            snap_num = int(token.strip())
            break
    return snap_num, res


def parse_snapper_status(
    stdout: str,
    config: str,
    from_snapshot: int,
    to_snapshot: int,
    max_entries: int = 200,
) -> SnapshotDiffSummary:
    """Parse `snapper -c <config> status <from>..<to>` output into a diff summary."""
    added = 0
    removed = 0
    modified = 0
    metadata_only = 0
    entries: list[SnapshotDiffEntry] = []
    truncated = False

    for line in stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        flags, path = parts[0], parts[1]
        entry = SnapshotDiffEntry(status_flags=flags, path=path)
        cat = entry.category
        if cat == "added":
            added += 1
        elif cat == "removed":
            removed += 1
        elif cat == "modified":
            modified += 1
        else:
            metadata_only += 1

        if len(entries) < max_entries:
            entries.append(entry)
        else:
            truncated = True

    return SnapshotDiffSummary(
        config=config,
        from_snapshot=from_snapshot,
        to_snapshot=to_snapshot,
        added=added,
        removed=removed,
        modified=modified,
        metadata_only=metadata_only,
        entries=tuple(entries),
        truncated=truncated,
    )


def diff_snapshots(
    from_snapshot: int,
    to_snapshot: int,
    config: str = "root",
    max_entries: int = 200,
    runner: CommandRunner = default_command_runner,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> SnapshotDiffSummary:
    """Compute a read-only diff summary between two Snapper snapshots."""
    try:
        cfg = validate_config_name(config)
    except ValueError as exc:
        return SnapshotDiffSummary(
            config=config,
            from_snapshot=from_snapshot,
            to_snapshot=to_snapshot,
            added=0,
            removed=0,
            modified=0,
            metadata_only=0,
            entries=(),
            error=str(exc),
        )

    if from_snapshot < 0 or to_snapshot < 0 or from_snapshot == to_snapshot:
        return SnapshotDiffSummary(
            config=cfg,
            from_snapshot=from_snapshot,
            to_snapshot=to_snapshot,
            added=0,
            removed=0,
            modified=0,
            metadata_only=0,
            entries=(),
            error="Snapshot numbers must be non-negative and distinct.",
        )

    if not which("snapper"):
        return SnapshotDiffSummary(
            config=cfg,
            from_snapshot=from_snapshot,
            to_snapshot=to_snapshot,
            added=0,
            removed=0,
            modified=0,
            metadata_only=0,
            entries=(),
            error="Snapper is not installed on this system.",
        )

    res = runner(["snapper", "-c", cfg, "status", f"{from_snapshot}..{to_snapshot}"])
    if not res.ok:
        return SnapshotDiffSummary(
            config=cfg,
            from_snapshot=from_snapshot,
            to_snapshot=to_snapshot,
            added=0,
            removed=0,
            modified=0,
            metadata_only=0,
            entries=(),
            error=res.stderr.strip() or f"snapper status exited with code {res.returncode}",
        )

    return parse_snapper_status(
        stdout=res.stdout,
        config=cfg,
        from_snapshot=from_snapshot,
        to_snapshot=to_snapshot,
        max_entries=max_entries,
    )
