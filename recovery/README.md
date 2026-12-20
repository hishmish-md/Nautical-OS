# Nautical Recovery

Offline backup, Snapper snapshot, non-destructive restore, and read-only **System Maintenance** toolkit for the **Nautical Arch Linux (Hyprland)** distribution.

- **Shared Python stdlib backend** (`overlay/usr/lib/nautical-recovery/nautical_recovery/`)
- **GTK4 GUI** (`python-gobject` + `gtk4`), white & blue twilight theme, fits `1024x700` with vertical scroll and GTK4 AT-SPI screenreader labels
- **Console helper** (`nautical-recovery` CLI)
- **No additional packages** beyond Nautical's existing `base.txt` + `target.txt` (see `packages.txt`)

## Safety Guarantees

- Offline-only, zero telemetry, zero stored credentials, no automatic writes or scheduled tasks.
- **System Maintenance page is strictly read-only**: never installs packages, runs `pacman`/`sudo`/`pkexec`, edits `/boot` or GRUB, deletes `db.lck`, or reports ordinary pending updates without a fresh sync.
- **Snapper creation** requires explicit `pkexec` (`auth_admin`) consent; listing degrades gracefully on missing permissions or absent Snapper.
- **Safe local `rsync` backup** uses `--ignore-existing` into a new timestamped subfolder, dry-run preview by default, and never uses `--delete`.
- **Non-destructive restore** previews and copies selected files strictly to **NEW** paths.

## Nautical Arch Layout Alignment

- `/` on Btrfs (`/@`), with isolated subvolumes `/@home`, `/@cache`, `/@log`, `/@models` (`/var/lib/pacman/local` stays on `/@`).
- `/boot` on separate `ext4` and `/boot/efi` on `vfat` (`umask=0077`) — **neither is covered by Btrfs snapshots**.
- Dual kernels (`linux` + `linux-lts`) with flat GRUB menu (`GRUB_DISABLE_SUBMENU=true`) and an LTS text recovery entry (`nautical-text-recovery`).

Snapper entry **#0** is the running system. Only positive numbers count as saved snapshots. GRUB snapshot boots use a temporary overlay on a read-only root snapshot. Changes to the root disappear on reboot, while files in the separate home, cache, log and model subvolumes can persist. The snapshot needs modules compatible with the current kernels in `/boot`. Return to **Nautical Linux** or **Nautical Linux LTS** before updating.

## Install & Usage

```bash
# Install overlay on Nautical Arch
sudo cp -a overlay/usr/. /usr/
sudo chmod 755 /usr/bin/nautical-recovery

# Launch GTK4 GUI (1024x700)
nautical-recovery

# Console helper
nautical-recovery status
nautical-recovery maintenance [--json]
nautical-recovery snapshots list
nautical-recovery snapshots create --name "before-full-update"
nautical-recovery snapshots diff 10 11
nautical-recovery backup --source ~/Documents --dest /run/media/$USER/BACKUP [--execute]
nautical-recovery restore list --backup /run/media/$USER/BACKUP/<dir>
nautical-recovery restore preview --backup /run/media/$USER/BACKUP/<dir> --select Documents/a.txt --dest ~/Restored-New
nautical-recovery restore apply   --backup /run/media/$USER/BACKUP/<dir> --select Documents/a.txt --dest ~/Restored-New
nautical-recovery checklist
```

## Unit Tests

Runs offline using temporary fixtures only (`tempfile.TemporaryDirectory`):

```bash
python -m unittest discover -s tests -v
```
