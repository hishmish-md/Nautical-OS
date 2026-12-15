"""Structured offline handbook content for Nautical Live."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HandbookSection:
    heading: str
    paragraphs: tuple[str, ...]
    bullets: tuple[str, ...] = ()


@dataclass(frozen=True)
class HandbookTopic:
    slug: str
    title: str
    subtitle: str
    sections: tuple[HandbookSection, ...]


HANDBOOK_TOPICS: tuple[HandbookTopic, ...] = (
    HandbookTopic(
        slug="before-install",
        title="Before You Install",
        subtitle="Dedicated empty internal disk, 64-bit UEFI, and preserving existing OS drives.",
        sections=(
            HandbookSection(
                heading="Dedicated Empty Internal Disk Only",
                paragraphs=(
                    "Nautical installs only onto a whole, dedicated, empty internal disk with no existing partition table, filesystem signatures, or data at either end. Removable drives are excluded.",
                    "Separate Windows disks and any other existing installations are preserved and never modified or repartitioned.",
                ),
                bullets=(
                    "Minimum dedicated disk size: 35 GiB for No model, or 80 GiB with Light or Full local AI.",
                    "Any drive with Windows, another OS, or existing partitions is automatically excluded by the installer's disk guard.",
                    "Double-check the empty target drive in the installer before confirming.",
                ),
            ),
            HandbookSection(
                heading="64-Bit UEFI & Manual Firmware Choice",
                paragraphs=(
                    "Nautical requires 64-bit UEFI firmware with Secure Boot disabled. The installer writes GRUB with --no-nvram so your motherboard's firmware variables and existing boot order stay untouched.",
                ),
                bullets=(
                    "After installation, choose Nautical manually from your firmware boot menu (or set it in UEFI setup) while keeping your separate Windows disk intact.",
                    "If System Check reports Legacy BIOS, 32-bit UEFI, or Secure Boot enabled, adjust firmware settings and reboot into 64-bit UEFI mode.",
                ),
            ),
        ),
    ),
    HandbookTopic(
        slug="encryption",
        title="LUKS2 Encryption & Privacy",
        subtitle="What LUKS2 encrypts, what stays unencrypted, and offline-first privacy.",
        sections=(
            HandbookSection(
                heading="Optional LUKS2 Encryption Scope",
                paragraphs=(
                    "During installation, you may optionally enable LUKS2 encryption on the Nautical target disk. When enabled, LUKS2 encrypts the Btrfs system (/), home (/home), and data subvolumes (including local models, logs, cache, and Docker data).",
                    "The /boot (ext4) partition and the EFI System Partition (/boot/efi) stay unencrypted so your firmware and bootloader can start the system.",
                ),
                bullets=(
                    "Encrypted when enabled: Btrfs root (/), /home, /var/lib/nautical/models, /var/log, /var/cache, and /var/lib/docker.",
                    "Unencrypted: /boot (2 GiB ext4) and /boot/efi (512 MiB EFI System Partition).",
                    "Choose a passphrase you can remember—there is no cloud escrow or remote recovery key.",
                ),
            ),
            HandbookSection(
                heading="Offline-First Live Session",
                paragraphs=(
                    "This welcome application and the Nautical installer work completely offline. No account sign-in is required, and no telemetry is sent from the live environment.",
                ),
            ),
        ),
    ),
    HandbookTopic(
        slug="models",
        title="Media & Model Profiles",
        subtitle="Choose a model during installation or add one later.",
        sections=(
            HandbookSection(
                heading="What the installer offers",
                paragraphs=(
                    "System Check looks for the files on the ISO. Before writing to the disk, the installer verifies the signatures and SHA-256 checksums for your selection.",
                ),
                bullets=(
                    "No model is the default and the only choice on the Desktop ISO. A dedicated empty disk of at least 35 GiB gives you the desktop, development tools and assistant.",
                    "The Complete ISO also offers Light and Full on a dedicated empty disk of at least 80 GiB. Only the selected model is installed. Start it from Models after login.",
                    "To add a model later, import your own in Models or use nautical-media with a read-only Complete ISO. Add the GPU runtime separately if needed. Check free space first.",
                ),
            ),
            HandbookSection(
                heading="Running on GPU or CPU",
                paragraphs=(
                    "On NVIDIA GPUs, Nautical targets 8 GiB of total VRAM for Light and 12 GiB for Full, including the desktop. Actual use varies with other apps and context length. Without CUDA, use the included GGUF on the CPU.",
                    "The tuned Complete release includes Qwen2.5 models with 4-bit NF4 weights for NVIDIA. Light pairs 3B with a Q8_0 GGUF. Full pairs 7B with a Q6_K GGUF.",
                    "Other builds can use different weights. The installer identifies the upstream Qwen 7B Instruct alternative when Full is marked as not fine-tuned.",
                ),
            ),
        ),
    ),
    HandbookTopic(
        slug="live-tools",
        title="Live Tools & Shortcuts",
        subtitle="Included utilities, in-app shortcuts, and Openbox X11 desktop fallbacks.",
        sections=(
            HandbookSection(
                heading="Included Live Utilities",
                paragraphs=(
                    "Every utility button uses tools included in the live package set—no extra desktop suite or web browser is required:",
                ),
                bullets=(
                    "Terminal (xterm): Inspect disks with lsblk, check network state, or inspect installer output.",
                    "Files (Thunar): Browse local directories or external backups read-only.",
                    "Network (nm-connection-editor): Configure Wi-Fi, Ethernet, static IP, or VPN connections.",
                ),
            ),
            HandbookSection(
                heading="Openbox X11 Fallback & Keyboard Shortcuts",
                paragraphs=(
                    "If you close this window or need to recover on the live X11 Openbox desktop, right-click anywhere on the desktop for the Openbox menu, press Super+Space to reopen Welcome, or press Super+Enter to launch a terminal.",
                ),
                bullets=(
                    "Openbox desktop: Right-click desktop (menu), Super+Space (Welcome), Super+Enter (Terminal).",
                    "In Welcome: Ctrl+1 / Ctrl+2 / Ctrl+3 switch between Welcome, System Check, and Handbook.",
                    "Alt+I or Ctrl+Enter: Launch Install Nautical (/usr/bin/nautical-install).",
                    "Alt+T, Alt+F, Alt+N: Open Terminal, Files, or Network Connections.",
                    "F5 or Ctrl+R: Refresh preflight. F1: Handbook. Alt+P: Power menu. Ctrl+Q: Close Welcome.",
                ),
            ),
        ),
    ),
    HandbookTopic(
        slug="troubleshooting",
        title="Troubleshooting",
        subtitle="Quick diagnostics if the installer refuses to start or hardware checks warn.",
        sections=(
            HandbookSection(
                heading="Common Live Session Checks",
                paragraphs=(
                    "This welcome app never modifies drives or escalates privileges. If Install Nautical exits with an error, its message is displayed at the bottom of the card and no disks are changed.",
                ),
                bullets=(
                    "No suitable empty disk: Ensure a separate internal disk (35 GiB+ or 80 GiB+ with AI) has no partition table, filesystem signatures, or data at either end.",
                    "Live desktop only: If x86_64/target.sfs is missing, boot the Desktop or Complete ISO to install.",
                    "Desktop-only ISO: If only target.sfs is present (no runtime.sfs or model manifests), proceed with a No-model installation.",
                    "Openbox recovery: Right-click the desktop, press Super+Space to reopen Welcome, or Super+Enter to open xterm.",
                ),
            ),
        ),
    ),
)
