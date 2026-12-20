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
    if {"linux", "linux-lts"} <= set(status.kernel_info.installed_kernels):
        lines.append(f"[OK] Both kernel images found in /boot: {kernels}. Check initramfs and GRUB in Maintenance.")
    else:
        lines.append(f"[WARN] Expected linux and linux-lts in /boot. Found: {kernels}. Check the boot mount.")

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
                "Btrfs root snapshots (@) capture OS packages, /usr, /etc, and /var/lib/pacman/local at a point in time.",
                "Nautical keeps @home, @cache, @log and @models outside root snapshots. Back up personal and application data separately.",
                "Separate /boot (ext4) and EFI System Partition /boot/efi (FAT32) are NEVER covered by Btrfs snapshots.",
                "Because /boot is a separate ext4 partition, always verify /boot/vmlinuz-linux and vmlinuz-linux-lts match /usr/lib/modules by SHA256 after updates.",
                "Nautical Recovery never modifies /boot, /boot/efi, GRUB configs, or disk partitions.",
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
                "Snapper stores numbered snapshots under /.snapshots. Entry #0 represents the running system.",
                "Take a manual named snapshot before major pacman upgrades or Hyprland/driver changes using polkit consent.",
                "Inspect a diff between two snapshots (`snapper -c root status <A>..<B>`) to verify expected changes are tracked.",
                "The GRUB snapshots submenu uses the kernels in /boot. A snapshot from before a kernel upgrade may lack matching modules.",
                "A snapshot boot uses a temporary root. Changes to /home persist. Reboot into Nautical Linux or Nautical Linux LTS before updating.",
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
                "Reboot and hold or tap Shift/Esc if the GRUB menu is hidden (Nautical configures GRUB_DISABLE_SUBMENU=true with a 6s menu).",
                "Choose Nautical Linux LTS in GRUB (or under 'Advanced options for Arch Linux' on custom GRUB configs).",
                "For display or driver problems, choose Nautical Linux LTS - Text recovery to sign in at a console.",
                "After logging in, run `uname -r` to confirm the running kernel ends with `-lts`.",
                "Inspect logs (`journalctl -b -1 -p err`) while safely running `linux-lts`.",
                "Keep `linux`, `linux-lts`, `nvidia-open`, and `nvidia-open-lts` updated together with a full `sudo pacman -Syu`.",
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
