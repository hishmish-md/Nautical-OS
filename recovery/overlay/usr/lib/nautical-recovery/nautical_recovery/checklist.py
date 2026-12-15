"""Recovery instructions and workstation verification checklist for Nautical Recovery.

Shared by the GTK4 interface, the console helper, and documentation.
Covers:
- Root (@ / @home) vs /boot and EFI System Partition (ESP) backup distinctions
- Actual Snapper and Btrfs configuration verification commands
- Dual-kernel GRUB + linux-lts recovery workflow
- Non-destructive local backup and restore workflow
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .models import SystemStatus


@dataclass(frozen=True)
class ChecklistSection:
    """Structured recovery guide section."""

    key: str
    title: str
    summary: str
    items: tuple[str, ...]
    commands: tuple[str, ...] = ()


def build_live_verification_items(status: Optional[SystemStatus]) -> tuple[str, ...]:
    """Generate live read-only verification bullets from a SystemStatus probe."""
    if status is None:
        return ("Run `nautical-recovery status` to inspect your live mounts, Snapper configs, and kernels.",)

    lines: list[str] = []
    if status.root_fstype.lower() == "btrfs":
        subvol_note = f" (subvolume {status.root_subvol})" if status.root_subvol else ""
        lines.append(f"[OK] Root '/' is Btrfs{subvol_note}.")
    else:
        lines.append(
            f"[INFO] Root '/' is '{status.root_fstype}' (not Btrfs). Use rsync external backups instead of Snapper."
        )

    if status.home_fstype:
        home_sv = f" (subvolume {status.home_subvol})" if status.home_subvol else ""
        lines.append(f"[OK] /home is mounted as {status.home_fstype}{home_sv}.")
    else:
        lines.append("[INFO] /home is not a separate mount (lives on root filesystem).")

    if status.boot_on_esp:
        lines.append(
            "[WARN] /boot is on the FAT32 ESP: Btrfs root snapshots DO NOT back up kernels, initramfs, or GRUB."
        )
    elif status.esp_mount is not None:
        lines.append(
            f"[WARN] ESP is mounted at {status.esp_mount.target} ({status.esp_mount.fstype}): "
            "never assume ESP files are covered by Btrfs root snapshots."
        )
    else:
        lines.append(
            "[WARN] Separate ESP mount not detected: verify your EFI mount manually and never assume ESP is covered."
        )

    if status.snapper_root_ready:
        lines.append(f"[OK] Snapper is installed with configs: {', '.join(status.snapper_configs)}.")
    elif status.snapper_installed:
        lines.append(
            "[WARN] Snapper is installed, but no 'root' config is accessible. Verify `sudo snapper list-configs`."
        )
    else:
        lines.append("[INFO] Snapper is not installed. Snapshot actions are gracefully disabled.")

    kernels = ", ".join(status.kernel_info.installed_kernels) or "none detected in /boot"
    if status.kernel_info.has_lts_kernel:
        lines.append(f"[OK] Dual-kernel LTS ready. Kernels in /boot: {kernels}.")
    else:
        lines.append(f"[WARN] linux-lts not found in /boot (detected: {kernels}). Consider installing `linux-lts`.")

    return tuple(lines)


def get_recovery_sections(status: Optional[SystemStatus] = None) -> tuple[ChecklistSection, ...]:
    """Return the complete ordered recovery checklist and guide sections."""
    live_items = build_live_verification_items(status)

    return (
        ChecklistSection(
            key="live-check",
            title="1. Live Workstation Verification",
            summary="Read-only check of your current Arch Linux Btrfs, ESP, Snapper, and kernel state.",
            items=live_items,
            commands=(
                "findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS / /home /boot /efi /boot/efi",
                "sudo btrfs subvolume list /",
                "sudo snapper list-configs",
                "sudo snapper -c root list",
            ),
        ),
        ChecklistSection(
            key="root-vs-boot",
            title="2. Root (@ / @home) vs /boot and ESP Distinctions",
            summary="Understand what Btrfs Snapper snapshots cover — and what they NEVER cover.",
            items=(
                "Btrfs root snapshots (@) capture OS packages, /usr, /etc, and system libraries at a point in time.",
                "Separate @home subvolumes are NOT rolled back when you restore a root (@) snapshot — back up personal files to external media with rsync.",
                "EFI System Partitions (FAT32 at /efi, /boot/efi, or /boot) are NEVER covered by Btrfs snapshots.",
                "If /boot is on the ESP, rolling back '@' without matching kernels/initramfs on /boot can cause kernel-module mismatches (/usr/lib/modules vs vmlinuz).",
                "If /boot lives inside the Btrfs '@' subvolume (with ESP at /efi), root snapshots include /boot kernels, while the GRUB EFI binary on /efi still stays outside Btrfs.",
                "Nautical Recovery never modifies /boot, /efi, GRUB configs, or disk partitions.",
            ),
            commands=(
                "lsblk -f",
                "ls -la /boot",
                "uname -r && pacman -Q linux linux-lts",
            ),
        ),
        ChecklistSection(
            key="snapper-verify",
            title="3. Actual Snapshot Configuration Verification",
            summary="Verify Snapper is actually taking and retaining usable root snapshots before you need them.",
            items=(
                "Confirm a 'root' Snapper config exists and points to '/' (not an unmounted path).",
                "Verify `/.snapshots` is mounted cleanly and not nested inside a broken subvolume layout.",
                "Take a manual named snapshot before major pacman upgrades or Hyprland/driver changes using polkit consent.",
                "Inspect a diff between two snapshots (`snapper -c root status <A>..<B>`) to verify expected changes are tracked.",
                "Check whether `grub-btrfs` is installed if you want read-only snapshots listed in the GRUB boot menu.",
            ),
            commands=(
                "sudo snapper -c root get-config",
                "sudo snapper -c root list --columns number,type,date,description",
                "systemctl status snapper-timeline.timer snapper-cleanup.timer --no-pager",
                "systemctl status grub-btrfsd.service --no-pager",
            ),
        ),
        ChecklistSection(
            key="lts-kernel",
            title="4. How to Boot and Use the LTS Kernel in GRUB",
            summary="Use Arch's dual-kernel setup (`linux` + `linux-lts`) to recover immediately from kernel or Hyprland/GPU regressions.",
            items=(
                "Reboot and hold or tap Shift/Esc if the GRUB menu is hidden.",
                "Select 'Advanced options for Arch Linux' in the GRUB menu.",
                "Choose 'Arch Linux, with Linux linux-lts' (avoid the fallback initramfs unless standard fails).",
                "After logging in, run `uname -r` to confirm the running kernel ends with `-lts`.",
                "If the mainline `linux` kernel broke graphics/Hyprland/Wi-Fi, keep running `linux-lts` while you inspect logs (`journalctl -b -1 -p err`) or wait for the next kernel update.",
                "Ensure both `linux` and `linux-lts` (plus matching headers/microcode) stay updated together during `pacman -Syu`.",
            ),
            commands=(
                "uname -r",
                "journalctl -b -1 -p err --no-pager | tail -n 50",
            ),
        ),
        ChecklistSection(
            key="safe-backup-restore",
            title="5. Non-Destructive External Backup & Restore Discipline",
            summary="Keep an offline external copy of irreplaceable data and restore safely to new paths.",
            items=(
                "Always run a Dry Run preview first before executing an external rsync backup.",
                "Nautical backups write into a new timestamped folder with `--ignore-existing` and NEVER use `--delete`.",
                "Before restoring, browse the backup read-only and inspect the Restore Preview target paths.",
                "Nautical restores selected files ONLY to NEW paths so existing files are never overwritten.",
                "Verify restored files manually before moving or merging them into your live home directory.",
                "Nautical never schedules automatic backups, never writes without explicit action, and stores no secrets or telemetry.",
            ),
            commands=(
                "nautical-recovery status",
                "nautical-recovery backup --source ~/Documents --dest /run/media/$USER/BACKUP",
                "nautical-recovery restore preview --backup /run/media/$USER/BACKUP/nautical-backup-YYYYMMDD --select Documents/notes.md --dest ~/Restored-Test",
            ),
        ),
    )


def format_checklist_text(status: Optional[SystemStatus] = None) -> str:
    """Render the full recovery checklist as plain text for terminal output."""
    sections = get_recovery_sections(status)
    out: list[str] = [
        "========================================================================",
        "  NAUTICAL RECOVERY — ARCH LINUX HYPRLAND BACKUP & RECOVERY CHECKLIST",
        "========================================================================",
        "",
    ]
    for sec in sections:
        out.append(sec.title)
        out.append("-" * len(sec.title))
        out.append(sec.summary)
        out.append("")
        for item in sec.items:
            out.append(f"  * {item}")
        if sec.commands:
            out.append("")
            out.append("  Verification / Reference Commands:")
            for cmd in sec.commands:
                out.append(f"    $ {cmd}")
        out.append("")
    return "\n".join(out)
