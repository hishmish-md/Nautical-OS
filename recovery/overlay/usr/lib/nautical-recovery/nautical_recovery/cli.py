"""Console helper for Nautical Recovery sharing the Python standard library backend.

Provides offline, non-destructive CLI access to:
- System status & Arch Btrfs/ESP/Snapper/LTS verification
- Snapper snapshot listing, diff summaries, and polkit-consented root snapshot creation
- Safe local rsync backup (dry-run by default; explicit --execute required; no delete/overwrite)
- Local read-only backup browsing, restore preview, and non-destructive restore to NEW paths
- Recovery checklist and LTS guide
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Callable, Optional, Sequence
import argparse
import json
import shlex
import sys

from . import __version__
from .backup import DEFAULT_EXCLUDES, execute_rsync_backup, plan_rsync_backup
from .checklist import format_checklist_text
from .maintenance import MaintenanceReport, run_maintenance_diagnostics
from .models import CommandRunner, SystemStatus, default_command_runner
from .restore import execute_restore, list_backup_entries, plan_restore
from .snapper import (
    build_create_snapshot_command,
    create_root_snapshot,
    diff_snapshots,
    list_snapshots,
)
from .system_probe import probe_system


def _format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def format_status_text(status: SystemStatus) -> str:
    """Format SystemStatus into readable console text."""
    lines = [
        f"Nautical Recovery v{__version__} — System Status (Read-Only)",
        "-" * 60,
        f"Root filesystem : {status.root_fstype}"
        + (f" (subvol={status.root_subvol})" if status.root_subvol else ""),
        f"Home mount      : {status.home_fstype or 'on root'}"
        + (f" (subvol={status.home_subvol})" if status.home_subvol else ""),
        f"/boot mount     : {status.boot_mount.fstype if status.boot_mount else 'on root'}"
        + (" [ON ESP]" if status.boot_on_esp else ""),
        f"ESP mount       : {status.esp_mount.target + ' (' + status.esp_mount.fstype + ')' if status.esp_mount else 'not detected'}",
        f"ESP in root snap: {'YES' if status.esp_covered_by_root_snapshot else 'NO (never assumed)'}",
        f"Snapper         : {'installed' if status.snapper_installed else 'not installed'}"
        + (f" (configs: {', '.join(status.snapper_configs)})" if status.snapper_configs else ""),
        f"Snapper root    : {'READY' if status.snapper_root_ready else 'UNAVAILABLE'}",
        f"rsync / pkexec  : rsync={'yes' if status.rsync_installed else 'no'}, pkexec={'yes' if status.pkexec_installed else 'no'}",
        f"Running kernel  : {status.kernel_info.running_release}",
        f"Installed /boot : {', '.join(status.kernel_info.installed_kernels) or 'none detected'}",
        f"LTS / GRUB      : linux-lts={'yes' if status.kernel_info.has_lts_kernel else 'no'}, "
        f"GRUB={'yes' if status.kernel_info.has_grub else 'no'}, "
        f"grub-btrfs={'yes' if status.kernel_info.has_grub_btrfs else 'no'}",
    ]
    if status.warnings:
        lines.append("")
        lines.append("Notices & Warnings:")
        for w in status.warnings:
            lines.append(f"  ! {w}")
    return "\n".join(lines)


def format_maintenance_text(report: MaintenanceReport) -> str:
    """Format a read-only MaintenanceReport for terminal output."""
    lines = [
        f"Nautical Recovery v{__version__} — System Maintenance (Read-Only)",
        "=" * 72,
        f"Policy: {report.sync_policy_note}",
        "",
        f"[Pacman History]  [{report.pacman_history.status.upper()}] {report.pacman_history.reason}",
    ]
    if report.pacman_history.recent_commands:
        for cmd in report.pacman_history.recent_commands[:3]:
            lines.append(f"    {cmd}")

    lines.extend(
        [
            "",
            f"[Pacman Lock]     [{report.pacman_lock.status.upper()}] {report.pacman_lock.reason}",
            "",
            f"[Kernels & /boot] [{report.kernels.status.upper()}] {report.kernels.reason}",
            f"    Running: {report.kernels.running_release}"
            + (" (LTS)" if report.kernels.running_is_lts else " (mainline)"),
            f"    Mounts : /boot={report.kernels.boot_mount_fstype or 'not mounted'}, "
            f"ESP={report.kernels.esp_mount_fstype or 'not mounted'}",
        ]
    )
    for m in report.kernels.matches:
        lines.append(f"    - {m.pkgbase:<10} [{m.status.upper():10}] {m.reason}")

    lines.append("")
    lines.append("[Disk Headroom]")
    for d in report.disk_headroom:
        lines.append(f"    - {d.mountpoint:<8} [{d.status.upper():10}] {d.reason}")

    lines.extend(
        [
            "",
            f"[Root Snapper]    [{report.snapper.status.upper()}] {report.snapper.reason}",
            "",
            f"[/etc Pacnew]     [{report.pacnew.status.upper()}] {report.pacnew.reason}",
        ]
    )
    for p in report.pacnew.pacnew_files[:10]:
        lines.append(f"    pacnew : {p}")
    for p in report.pacnew.pacsave_files[:10]:
        lines.append(f"    pacsave: {p}")

    lines.append("")
    lines.append("[Bootable Recovery Checklist]")
    for chk in report.recovery_checks:
        lines.append(f"    [{chk.status.upper():10}] {chk.label}: {chk.reason}")

    lines.append("")
    lines.append("[Review-Only Full Arch Update Recipe (No Partial Refresh)]")
    for step in report.update_recipe:
        lines.append(f"  {step.step_number}. {step.title}")
        lines.append(f"     {step.guidance}")
        for cmd in step.commands:
            lines.append(f"     $ {cmd}")

    lines.append("")
    lines.append("Read-only check complete. No packages, boot files, or locks were modified.")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="nautical-recovery",
        description="Nautical offline backup & recovery toolkit for Arch Linux Hyprland.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"nautical-recovery {__version__}",
    )
    sub = parser.add_subparsers(dest="command")

    # status
    p_status = sub.add_parser("status", help="Inspect Btrfs, ESP, Snapper, and GRUB/LTS readiness.")
    p_status.add_argument("--json", action="store_true", help="Output status as JSON.")

    # maintenance
    p_maint = sub.add_parser(
        "maintenance",
        help="Read-only system maintenance diagnostics, /boot SHA256 check, and full update recipe.",
    )
    p_maint.add_argument("--json", action="store_true", help="Output maintenance report as JSON.")

    # snapshots
    p_snap = sub.add_parser("snapshots", help="Inspect or create Snapper root snapshots.")
    snap_sub = p_snap.add_subparsers(dest="snap_command", required=True)

    p_snap_list = snap_sub.add_parser("list", help="List Snapper snapshots.")
    p_snap_list.add_argument("--config", default="root", help="Snapper config name (default: root).")
    p_snap_list.add_argument("--json", action="store_true", help="Output snapshots as JSON.")

    p_snap_create = snap_sub.add_parser(
        "create",
        help="Create a named root snapshot via explicit polkit consent (pkexec).",
    )
    p_snap_create.add_argument("--name", required=True, help="Snapshot description/name.")
    p_snap_create.add_argument("--config", default="root", help="Snapper config name (default: root).")
    p_snap_create.add_argument(
        "--cleanup",
        default="number",
        choices=("number", "timeline", "empty"),
        help="Snapper cleanup algorithm (default: number).",
    )
    p_snap_create.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive CLI confirmation prompt (polkit auth is still required).",
    )

    p_snap_diff = snap_sub.add_parser("diff", help="Show diff summary between two snapshot numbers.")
    p_snap_diff.add_argument("from_snapshot", type=int, help="Older snapshot number.")
    p_snap_diff.add_argument("to_snapshot", type=int, help="Newer snapshot number.")
    p_snap_diff.add_argument("--config", default="root", help="Snapper config name (default: root).")
    p_snap_diff.add_argument("--limit", type=int, default=50, help="Max changed paths to display.")

    # backup
    p_backup = sub.add_parser(
        "backup",
        help="Plan or run a safe non-destructive local rsync backup (dry-run by default).",
    )
    p_backup.add_argument(
        "--source",
        action="append",
        required=True,
        help="Source file or directory to back up (may be repeated).",
    )
    p_backup.add_argument(
        "--dest",
        required=True,
        help="Existing external destination directory.",
    )
    p_backup.add_argument(
        "--name",
        default=None,
        help="Optional backup subfolder name (defaults to nautical-backup-YYYYMMDD-HHMMSS).",
    )
    p_backup.add_argument(
        "--exclude",
        action="append",
        default=None,
        help="Additional exclude pattern(s).",
    )
    p_backup.add_argument(
        "--no-default-excludes",
        action="store_true",
        help="Do not apply default cache/Trash exclusions.",
    )
    p_backup.add_argument(
        "--execute",
        action="store_true",
        help="Perform the actual backup (without this flag, runs a read-only --dry-run preview).",
    )

    # restore
    p_restore = sub.add_parser(
        "restore",
        help="Browse a local backup read-only and restore selected files to NEW paths.",
    )
    rest_sub = p_restore.add_subparsers(dest="restore_command", required=True)

    p_rest_list = rest_sub.add_parser("list", help="List files inside a local backup directory.")
    p_rest_list.add_argument("--backup", required=True, help="Path to local backup directory.")
    p_rest_list.add_argument("--subpath", default="", help="Optional relative subdirectory inside backup.")

    p_rest_preview = rest_sub.add_parser(
        "preview",
        help="Read-only preview of restoring selected backup files to a NEW destination path.",
    )
    p_rest_preview.add_argument("--backup", required=True, help="Path to local backup directory.")
    p_rest_preview.add_argument(
        "--select",
        action="append",
        required=True,
        help="Relative file or directory path inside backup (may be repeated).",
    )
    p_rest_preview.add_argument("--dest", required=True, help="NEW destination directory for restored files.")

    p_rest_apply = rest_sub.add_parser(
        "apply",
        help="Non-destructively copy selected backup files to NEW destination paths (never overwrites).",
    )
    p_rest_apply.add_argument("--backup", required=True, help="Path to local backup directory.")
    p_rest_apply.add_argument(
        "--select",
        action="append",
        required=True,
        help="Relative file or directory path inside backup (may be repeated).",
    )
    p_rest_apply.add_argument("--dest", required=True, help="NEW destination directory for restored files.")

    # checklist
    sub.add_parser(
        "checklist",
        help="Display recovery instructions, root vs /boot/ESP distinctions, and LTS guide.",
    )

    return parser


def run_cli(
    argv: Optional[Sequence[str]] = None,
    runner: CommandRunner = default_command_runner,
    input_fn: Callable[[str], str] = input,
    stdout=None,
    stderr=None,
) -> int:
    """Execute CLI subcommand and return process exit code."""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.command:
        parser.print_help(out)
        return 0

    if args.command == "status":
        status = probe_system(runner=runner)
        if args.json:
            print(json.dumps(asdict(status), indent=2), file=out)
        else:
            print(format_status_text(status), file=out)
        return 0

    if args.command == "maintenance":
        report = run_maintenance_diagnostics(runner=runner)
        if args.json:
            print(json.dumps(asdict(report), indent=2), file=out)
        else:
            print(format_maintenance_text(report), file=out)
        return 0

    if args.command == "checklist":
        status = probe_system(runner=runner)
        print(format_checklist_text(status), file=out)
        return 0

    if args.command == "snapshots":
        if args.snap_command == "list":
            snaps, err_msg = list_snapshots(config=args.config, runner=runner)
            if err_msg:
                print(f"Snapper unavailable: {err_msg}", file=err)
                return 1
            if args.json:
                print(json.dumps([asdict(s) for s in snaps], indent=2), file=out)
                return 0
            if not snaps:
                print(f"No snapshots found for config '{args.config}'.", file=out)
                return 0
            print(f"{'#':>5}  {'Type':<8}  {'Date':<24}  {'Cleanup':<10}  Description", file=out)
            print("-" * 78, file=out)
            for s in snaps:
                print(
                    f"{s.number:>5}  {s.snap_type:<8}  {s.date:<24}  {s.cleanup:<10}  {s.description}",
                    file=out,
                )
            return 0

        if args.snap_command == "create":
            try:
                cmd = build_create_snapshot_command(
                    description=args.name,
                    config=args.config,
                    cleanup=args.cleanup,
                )
            except ValueError as exc:
                print(f"Validation error: {exc}", file=err)
                return 2

            print("Planned polkit-authenticated snapshot command:", file=out)
            print("  " + " ".join(shlex.quote(c) for c in cmd), file=out)
            if not args.yes:
                reply = input_fn("Proceed and request polkit authorization? [y/N]: ").strip().lower()
                if reply not in {"y", "yes"}:
                    print("Cancelled. No snapshot was created.", file=out)
                    return 0

            snap_num, res = create_root_snapshot(
                description=args.name,
                config=args.config,
                cleanup=args.cleanup,
                runner=runner,
            )
            if not res.ok:
                print(f"Snapshot creation failed: {res.stderr.strip() or res.stdout.strip()}", file=err)
                return res.returncode or 1
            if snap_num is not None:
                print(f"Created root snapshot #{snap_num}: {args.name}", file=out)
            else:
                print(f"Created root snapshot: {args.name}", file=out)
            return 0

        if args.snap_command == "diff":
            summary = diff_snapshots(
                from_snapshot=args.from_snapshot,
                to_snapshot=args.to_snapshot,
                config=args.config,
                max_entries=args.limit,
                runner=runner,
            )
            if summary.error:
                print(f"Diff failed: {summary.error}", file=err)
                return 1
            print(
                f"Snapshot diff ({summary.config}: {summary.from_snapshot}..{summary.to_snapshot})",
                file=out,
            )
            print(
                f"  Added: {summary.added} | Modified: {summary.modified} | "
                f"Removed: {summary.removed} | Metadata: {summary.metadata_only} | "
                f"Total: {summary.total_changes}",
                file=out,
            )
            for entry in summary.entries:
                print(f"  {entry.status_flags:<8} {entry.path}", file=out)
            if summary.truncated:
                print(f"  ... output truncated to {args.limit} entries.", file=out)
            return 0

    if args.command == "backup":
        excludes: list[str] = [] if args.no_default_excludes else list(DEFAULT_EXCLUDES)
        if args.exclude:
            excludes.extend(args.exclude)
        try:
            plan = plan_rsync_backup(
                sources=args.source,
                destination_root=args.dest,
                backup_name=args.name,
                dry_run=not args.execute,
                excludes=excludes,
            )
        except ValueError as exc:
            print(f"Backup validation error: {exc}", file=err)
            return 2

        mode = "DRY RUN (no files written)" if plan.dry_run else "EXECUTE (non-destructive, no delete/overwrite)"
        print(f"Backup Mode : {mode}", file=out)
        print(f"Destination : {plan.backup_dir}", file=out)
        print("Command     : " + " ".join(shlex.quote(c) for c in plan.argv), file=out)

        result = execute_rsync_backup(plan, runner=runner)
        if not result.ok:
            print(f"Backup failed (exit {result.returncode}): {result.stderr.strip()}", file=err)
            return result.returncode or 1
        print(f"Summary     : {result.summary_line}", file=out)
        for item in result.files_listed[:30]:
            print(f"  {item}", file=out)
        if len(result.files_listed) > 30:
            print(f"  ... and {len(result.files_listed) - 30} more item(s).", file=out)
        return 0

    if args.command == "restore":
        if args.restore_command == "list":
            try:
                entries = list_backup_entries(args.backup, subpath=args.subpath)
            except ValueError as exc:
                print(f"Restore browse error: {exc}", file=err)
                return 2
            if not entries:
                print("Backup directory is empty.", file=out)
                return 0
            for e in entries:
                kind = "DIR " if e.is_dir else "FILE"
                size_str = "-" if e.is_dir else _format_bytes(e.size_bytes)
                print(f"  [{kind}] {size_str:>10}  {e.mtime_iso:<20}  {e.relative_path}", file=out)
            return 0

        if args.restore_command in {"preview", "apply"}:
            try:
                plan = plan_restore(
                    backup_root=args.backup,
                    selected_relative_paths=args.select,
                    destination_dir=args.dest,
                )
            except ValueError as exc:
                print(f"Restore validation error: {exc}", file=err)
                return 2

            print(
                f"Restore Plan: {plan.file_count} file(s), {plan.dir_count} folder(s), "
                f"{_format_bytes(plan.total_bytes)} -> {plan.destination_dir}",
                file=out,
            )
            for item in plan.items:
                tag = "[DIR] " if item.is_dir else "[FILE]"
                print(f"  {tag} {item.relative_path}  ==>  {item.target_path}", file=out)
            if plan.unsupported:
                print(
                    f"Unsupported entries ({len(plan.unsupported)}, skipped — symlinks and special files are not restored):",
                    file=out,
                )
                for u in plan.unsupported:
                    print(f"  ~ {u}", file=out)
            if plan.conflicts:
                print("Conflicts (non-destructive restore blocked):", file=err)
                for c in plan.conflicts:
                    print(f"  ! {c}", file=err)
                return 1

            if args.restore_command == "preview":
                print("Preview complete. No files or folders were written.", file=out)
                return 0

            res = execute_restore(plan)
            if not res.ok:
                print(
                    f"Restore incomplete: restored {len(res.restored_files)} file(s), "
                    f"{len(res.restored_dirs)} folder(s); {len(res.skipped_paths)} skipped.",
                    file=err,
                )
                for e_msg in res.errors:
                    print(f"  ! {e_msg}", file=err)
                return 1
            print(
                f"Restored {len(res.restored_files)} file(s) and {len(res.restored_dirs)} folder(s) "
                f"to NEW paths under {plan.destination_dir}.",
                file=out,
            )
            if res.unsupported:
                print(
                    f"Note: {len(res.unsupported)} unsupported symlink/special file(s) were skipped.",
                    file=out,
                )
            return 0

    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    return run_cli(argv=argv)


if __name__ == "__main__":
    raise SystemExit(main())
