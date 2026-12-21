"""Structured offline handbook content for Nautical Live."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


ALONGSIDE_ONLY = Path("/usr/share/nautical-installer/alongside-only").is_file()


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
        subtitle="Test in a VM first. Double-check disk IDs, serials, and PCI paths before hardware trials.",
        sections=(
            HandbookSection(
                heading="Internal Target Disk Selection",
                paragraphs=(
                    "Setup erases the entire selected disk. Back up important files first. For a physical trial, verify the target disk's serial number, PCI address, and /dev/disk/by-id path, and disconnect your Windows, Arch and backup drives when unsure.",
                ),
                bullets=(
                    "Desktop requires a 35 GiB or larger disk. Reserve another 3.1 GiB for Light or 5.9 GiB for Full if downloading after login.",
                    "Any eligible unmounted internal disk (empty, RAW, MBR, GPT, or previously formatted) can be selected directly in the installer—manual pre-clearing is not required.",
                    "The installer protects the live boot media, mounted live filesystems, removable and USB drives, read-only devices, and disks with mounted partitions or active LVM/RAID/device-mapper holders.",
                    "Double-check the device node, model, serial number, PCI address, and /dev/disk/by-id path in System Check and in the installer before choosing Erase disk. Cancel if you cannot identify the drive, especially when identical disk models are installed.",
                ),
            ),
            HandbookSection(
                heading="64-Bit UEFI & Manual Firmware Choice",
                paragraphs=(
                    "Nautical requires 64-bit UEFI with Secure Boot off. Use a VM if another system needs Secure Boot. GRUB uses --no-nvram, so there may be no named Nautical boot entry.",
                ),
                bullets=(
                    "Keep the installer media connected until setup finishes. Power off, remove the media and choose the new disk from the one-time firmware menu.",
                ),
            ),
            HandbookSection(
                heading="Region and Account",
                paragraphs=(
                    "On Location, Dubai can suggest Arabic dates and numbers even with English menus. To keep Dubai time with English formats, use the lower Change… button and choose en_US.UTF-8 or en_GB.UTF-8.",
                ),
                bullets=(
                    "Test your keyboard layout before entering a passphrase or password.",
                    "Create your own login with a strong password of at least 10 characters. Use that password for administrator prompts on the installed system.",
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
                    "During installation, you may optionally enable LUKS2 encryption on the Nautical target disk. When enabled, LUKS2 encrypts the Btrfs system (/), home (/home), and data subvolumes (including local models, logs and cache).",
                    "The /boot (ext4) partition and the EFI System Partition (/boot/efi) stay unencrypted so your firmware and bootloader can start the system.",
                ),
                bullets=(
                    "Encrypted when enabled: Btrfs root (/), /home, /var/lib/nautical/models, /var/log and /var/cache.",
                    "Unencrypted: /boot (2 GiB ext4) and /boot/efi (512 MiB EFI System Partition).",
                    "Keep the passphrase separately. Enter it after GRUB at each boot, then sign in with your account password. Nautical keeps no recovery key.",
                ),
            ),
            HandbookSection(
                heading="Offline-First Live Session",
                paragraphs=(
                    "Welcome and setup work offline. Ethernet may connect automatically. Leave the cable unplugged and Wi-Fi disconnected for an offline trial.",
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
                    "Desktop defaults to No model. Select Light or Full to remember your preference. Click Download in Welcome after signing in to fetch that model from Hugging Face. No model starts automatically.",
                    "The Complete ISO also offers Light and Full on an eligible internal disk of at least 80 GiB. Only the selected model is installed. Start it from Models after login.",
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
                    "Use Terminal to inspect visible disks with lsblk.",
                    "Files opens Thunar with your session permissions. It can change writable files. Leave other drives disconnected.",
                    "Network opens the connection editor. Installation works without a connection.",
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
                    "System Check is read-only. Install Nautical opens an installer with administrator privileges. If it stops after confirmation, the selected disk may be partially written. Stop and check its state before retrying.",
                ),
                bullets=(
                    "If a drive is missing, check its capacity, removable status, and disk ID in System Check. Never erase an unfamiliar drive to make it appear.",
                    "If setup fails after writing to a test VM disk, keep it for inspection and start a fresh trial with a separate virtual disk.",
                    "The live launcher needs no password. If permission fails or the system image is unavailable, boot a verified Desktop or Complete ISO again.",
                    "Right-click the desktop for the menu. Super+Space reopens Welcome. Super+Enter opens a terminal.",
                ),
            ),
        ),
    ),
)

# Match the restricted installer profile, including when opened via a shortcut.
if ALONGSIDE_ONLY:
    before, privacy, *rest = HANDBOOK_TOPICS
    HANDBOOK_TOPICS = (
        HandbookTopic(
            slug=before.slug,
            title="Install alongside Windows",
            subtitle="This image only uses unallocated space on a Windows GPT disk.",
            sections=(
                HandbookSection(
                    heading="Prepare in Windows",
                    paragraphs=(
                        "Back up your files and verify your backup. Save your BitLocker recovery key away from the laptop if encryption is enabled. Stop if you cannot verify encryption or recovery access.",
                        "Windows Disk Management must show at least 35 GiB of contiguous unallocated space after C:. Free space inside C: cannot be used directly.",
                    ),
                    bullets=(
                        "For 80 GiB, shrink C: by 81920 MB in Windows only if Windows permits it and retains enough free space. Leave the space unallocated.",
                        "Keep the recovery, reserved and EFI partitions. Cancel if you see any option to erase a disk.",
                        "Use 64-bit UEFI with Secure Boot off. Check BitLocker recovery access before making firmware changes.",
                    ),
                ),
                HandbookSection(
                    heading="Check the plan and choose an OS",
                    paragraphs=(
                        "Verify the disk ID and free space. Nautical creates a 2 GiB boot partition and an unencrypted Btrfs root. It adds EFI/Nautical/grubx64.efi to the existing EFI partition and appends a firmware entry.",
                        "After setup, remove the USB. Select Nautical in the firmware boot menu to see GRUB, including Windows Boot Manager. You can also select Windows Boot Manager directly.",
                    ),
                ),
                before.sections[-1],
            ),
        ),
        HandbookTopic(
            slug=privacy.slug,
            title="Encryption and privacy",
            subtitle="The new Linux partitions are unencrypted on this image.",
            sections=(
                HandbookSection(
                    heading="Windows encryption",
                    paragraphs=(
                        "BitLocker does not protect the new Nautical volumes. A boot change may prompt for the Windows recovery key. Keep the key private.",
                    ),
                ),
                privacy.sections[-1],
            ),
        ),
        *rest,
    )
