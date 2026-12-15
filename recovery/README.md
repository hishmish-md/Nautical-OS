# Nautical Recovery

Offline backup, Snapper snapshot inspection/creation, and non-destructive restore toolkit for a fresh **Arch Linux Hyprland** workstation.

Built with a **Python standard library** backend shared by:
- **GTK4 Graphical Interface** (`python-gobject` + `gtk4`) styled in a crisp **white & blue twilight** GNOME-quality theme.
- **Console Helper** (`nautical-recovery` CLI subcommands) for terminal or TTY recovery workflows.

---

## Core Safety Principles

- **Offline-only & zero telemetry**: No network calls, no background daemons, no credentials or secrets stored.
- **No automatic writes or auto-backup**: Startup is strictly read-only. Nothing is written until you explicitly preview and confirm an action.
- **Explicit Polkit consent**: Named root Snapper snapshots always run via `pkexec` (`auth_admin`), never `sudo` and never passwordless.
- **No deleting, no overwriting**:
  - Local `rsync` backups always pass `--ignore-existing`, write into a new timestamped subfolder on your chosen external path, and **never** use `--delete` or `--remove-source-files`.
  - Restores copy selected files **only to NEW paths** and block if any target file already exists.
- **No boot or partitioning mutations**: Never runs `grub-mkconfig`, `mkfs`, `parted`, `fdisk`, or writes to `/boot`, `/efi`, `/boot/efi`, or `/etc/fstab`.
- **Graceful degradation**: If Snapper or Btrfs is absent, snapshot controls degrade cleanly while external rsync backup, restore, and the recovery checklist remain fully usable.

---

## Repository & Overlay Structure

```text
recovery/
├── README.md
├── packages.txt                                  # Arch Linux package dependencies
├── overlay/
│   └── usr/
│       ├── bin/
│       │   └── nautical-recovery                 # Unified GTK4 + CLI launcher
│       ├── lib/
│       │   └── nautical-recovery/
│       │       └── nautical_recovery/
│       │           ├── __init__.py
│       │           ├── models.py                 # Dataclasses & safe subprocess runner
│       │           ├── system_probe.py           # Read-only Btrfs/ESP/Snapper/LTS probe
│       │           ├── snapper.py                # Listing, diff summaries, pkexec creation
│       │           ├── backup.py                 # Safe non-destructive rsync planner/runner
│       │           ├── restore.py                # Read-only browser & restore to NEW paths
│       │           ├── checklist.py              # Recovery guide & live verification items
│       │           ├── cli.py                    # Console helper
│       │           ├── gui.py                    # GTK4 interface
│       │           └── style.css                 # White & blue twilight stylesheet
│       └── share/
│           ├── applications/
│           │   └── nautical-recovery.desktop     # Desktop entry for Hyprland launchers
│           ├── icons/hicolor/scalable/apps/
│           │   └── nautical-recovery.svg         # Application icon
│           └── polkit-1/actions/
│               └── org.nautical.recovery.policy  # Explicit auth_admin polkit policy
└── tests/                                        # Unit tests using temporary fixtures only
```

---

## Installation on Arch Linux

1. **Install Arch packages** from `packages.txt`:
   ```bash
   sudo pacman -S --needed $(grep -vE '^\s*(#|$)' packages.txt)
   ```
   *(If you do not use Btrfs/Snapper, you may omit `btrfs-progs`, `snapper`, and `grub-btrfs`.)*

2. **Install the overlay** into `/` (or package it via `PKGBUILD`):
   ```bash
   sudo cp -a overlay/usr/. /usr/
   sudo chmod 755 /usr/bin/nautical-recovery
   ```

3. **Launch**:
   - **GUI (Hyprland / Wayland)**: Run `nautical-recovery` or select **Nautical Recovery** from your application launcher (`wofi`, `rofi`, `fuzzel`, etc.).
   - **Console Helper**: Run `nautical-recovery --help` or any subcommand below.

---

## Usage (Console Helper)

```bash
# 1. Read-only workstation readiness check (Btrfs, @/@home, /boot & ESP, Snapper, LTS)
nautical-recovery status
nautical-recovery status --json

# 2. List Snapper root snapshots
nautical-recovery snapshots list

# 3. Create a named root snapshot (prompts for confirmation, then requests polkit auth)
nautical-recovery snapshots create --name "before-hyprland-upgrade"

# 4. Summarize changes between two snapshots
nautical-recovery snapshots diff 10 11

# 5. Safe local rsync backup (DRY RUN by default — writes nothing)
nautical-recovery backup --source ~/Documents --dest /run/media/$USER/BACKUP

# Execute the backup (creates a new timestamped subfolder, --ignore-existing, no --delete)
nautical-recovery backup --source ~/Documents --dest /run/media/$USER/BACKUP --execute

# 6. Browse a local backup read-only
nautical-recovery restore list --backup /run/media/$USER/BACKUP/nautical-backup-20261215-133000

# 7. Preview restore to a NEW directory (read-only)
nautical-recovery restore preview \
  --backup /run/media/$USER/BACKUP/nautical-backup-20261215-133000 \
  --select Documents/notes.md \
  --dest ~/Restored-Preview

# 8. Apply non-destructive restore to NEW paths (refuses if any target already exists)
nautical-recovery restore apply \
  --backup /run/media/$USER/BACKUP/nautical-backup-20261215-133000 \
  --select Documents/notes.md \
  --dest ~/Restored-Preview

# 9. Display the full recovery checklist with live verification
nautical-recovery checklist
```

---

## Recovery Checklist & Arch Linux Guide

### 1. Root (`@` / `@home`) vs `/boot` and ESP Distinctions

- **Root Btrfs snapshots (`@`)** protect `/usr`, `/etc`, libraries, and installed packages.
- **`@home` subvolume** is separate from `@`: rolling back a root snapshot does **not** roll back personal files in `/home`. Back up irreplaceable personal data to an external drive using Nautical's safe `rsync` backup.
- **EFI System Partition (ESP)** (`/efi`, `/boot/efi`, or `/boot` when mounted as FAT32/`vfat`) is **NEVER covered by Btrfs snapshots**.
  - If `/boot` is mounted directly on the FAT32 ESP, kernel images (`vmlinuz-linux`, `vmlinuz-linux-lts`) and initramfs live outside Btrfs. Rolling back `@` without matching kernels on `/boot` can cause `/usr/lib/modules` mismatches.
  - If `/boot` lives inside `@` (with the ESP mounted at `/efi`), root snapshots include `/boot` kernels while the GRUB EFI binary on `/efi` still lives outside Btrfs.

### 2. Actual Snapshot Configuration Verification

Before relying on snapshots, verify that Snapper is actually configured and capturing root changes:

```bash
findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS / /home /boot /efi /boot/efi
sudo btrfs subvolume list /
sudo snapper list-configs
sudo snapper -c root get-config
sudo snapper -c root list --columns number,type,date,description
systemctl status snapper-timeline.timer snapper-cleanup.timer --no-pager
systemctl status grub-btrfsd.service --no-pager
```

### 3. How to Boot and Use the LTS Kernel in GRUB

Arch Linux dual-kernel setups (`linux` + `linux-lts`) give you an immediate recovery path if a mainline kernel or GPU/DRM update breaks Hyprland:

1. Reboot and tap/hold **Shift** or **Esc** if the GRUB menu is hidden.
2. Select **Advanced options for Arch Linux**.
3. Choose **Arch Linux, with Linux linux-lts** (use the standard initramfs first; choose fallback only if needed).
4. Once booted, confirm you are running LTS:
   ```bash
   uname -r
   ```
   *(The version string should end with `-lts`.)*
5. Inspect previous-boot errors while safely working on LTS:
   ```bash
   journalctl -b -1 -p err --no-pager | tail -n 50
   ```

---

## Running Unit Tests

All unit tests run offline using `unittest` and temporary fixtures (`tempfile.TemporaryDirectory`) with zero host system mutations:

```bash
python -m unittest discover -s tests -v
```
