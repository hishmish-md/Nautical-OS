# Nautical offline rescue

Use **Nautical offline rescue (local root console)** on verified installation media. This tool prepares one temporary boot of an older system in a new writable Btrfs sibling. The original root remains the normal boot choice. The clone shares storage with the original. Keep an independent backup.

## Start with the read-only guide

Start the offline test VM with its installed scratch disk and verified ISO. Leave other disks detached, including the optional second-disk fixture. The [VM launcher](../../qa/guest.py) accepts `--media-first` with `--iso` to return to the ISO menu. Choose **Nautical offline rescue (local root console)**. At the local prompt, before mounting or unlocking anything, run

```sh
nautical-rescue guide | less
```

Use Space to page forward, **b** to go back and **q** to leave the viewer. The command only prints a checklist. It never mounts, unlocks, clones or powers off anything. Never pipe its output to a shell. To keep the instructions available after mounting, first capture them in this shell's memory with `steps="$(nautical-rescue guide)"`. Redisplay them with `printf '%s\n' "$steps" | less`. Discard them if the disk or VM changes.

The guide recognizes the single 128 GiB virtio scratch disk created by the project launcher. It compares the kernel partition map with cached udev metadata twice, ignores display labels and distinguishes plain Btrfs from a closed LUKS2 container. A matching shape cannot identify the operating system or establish the contents of a locked volume. Verify the VM and backing image independently. Use the printed paths only for that isolated guest.

If the guide stops, check for other disks, active mappings, mounted filesystems, partial partitions, missing metadata or an unexpected device. Return to a fresh console with only the intended test disk and ISO. Never clear a signature, force an unmount or guess another device name to make a check pass. The guide intentionally withholds instructions for physical hardware and custom VM layouts. Read the installed guide with `less /usr/share/doc/nautical-rescue/README.md`.

## Quick guide for the disposable VM

These commands assume the dedicated installed VM disk is `/dev/vda` and snapshot 1 is the desired local root snapshot. They are for an offline virtual disk. Do not use a host disk or substitute a drive until you have verified its identity and three partitions. Keep networking disconnected. Work at the local root console.

1. Inspect the virtual devices and mount the top level, installed root, boot and EFI read-only. On an encrypted installation, first follow **Encrypted VM** below and substitute the mapper for both uses of `/dev/vda3`.

```sh
lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,UUID,MOUNTPOINTS
mkdir -p /mnt/pool /mnt/nautical
mount -t btrfs -o ro,rescue=nologreplay,noatime,subvolid=5 /dev/vda3 /mnt/pool
mount -t btrfs -o ro,rescue=nologreplay,noatime,subvol=/@ /dev/vda3 /mnt/nautical
mount -t ext4 -o ro,noload /dev/vda2 /mnt/nautical/boot
mount -t vfat -o ro,umask=0077 /dev/vda1 /mnt/nautical/boot/efi
nautical-recovery-check --root /mnt/nautical
find /mnt/nautical/.snapshots -mindepth 1 -maxdepth 1 -type d -regextype posix-extended -regex '.*/[1-9][0-9]{0,8}' -printf '%f\n'
nautical-rescue plan --pool /mnt/pool --root /mnt/nautical --snapshot 1
```

Stop on any error. The plan performs no writes. A refusal means the compatibility checks did not establish a safe clone. Keep the original system unchanged and use `nautical-recovery-check --root /mnt/nautical` for a read-only report.

2. For diagnosis only, skip to step 3 and stop after cleanup. To create the proposed clone after a successful plan, unmount the four mounts. For LUKS2, close the read-only mapping after unmounting and follow **Encrypted VM** before continuing. Remount only the top level writable. The top-level mount must be first. Mounting a filesystem writable may replay its journal. Proceed only with a cleanly shut down, backed-up target.

```sh
umount /mnt/nautical/boot/efi
umount /mnt/nautical/boot
umount /mnt/nautical
umount /mnt/pool
# Encrypted VM only: close and reopen the mapping here as described below.
mount -t btrfs -o noatime,subvolid=5 /dev/vda3 /mnt/pool
mount -t btrfs -o ro,noatime,subvol=/@ /dev/vda3 /mnt/nautical
mount -t ext4 -o ro,noload /dev/vda2 /mnt/nautical/boot
mount -t vfat -o ro,umask=0077 /dev/vda1 /mnt/nautical/boot/efi
nautical-rescue clone --pool /mnt/pool --root /mnt/nautical --snapshot 1
```

Review the displayed disk and snapshot. Type the exact `CLONE` phrase shown at the console to continue. The program repeats verification before creating anything. Wait for **Clone ready**. A failed attempt can leave `.nautical-rescue-1.incomplete`. Never boot, rename or reuse that directory. The tool never deletes a subvolume.

3. Unmount the filesystems in reverse order. If you opened a LUKS mapping, close it as described below. Shut down the VM, remove the ISO and start the VM from the installed disk.

```sh
umount /mnt/nautical/boot/efi
umount /mnt/nautical/boot
umount /mnt/nautical
umount /mnt/pool
```

4. In GRUB, highlight **Nautical Linux LTS - Text recovery** and press **e**. In the `linux` line change only `rootflags=subvol=/@` to `rootflags=subvol=/@nautical-rescue-1`. Use the exact name the tool printed for another snapshot. Leave the root device, any unlock argument, text target and `nomodeset` intact. Press **Ctrl+X** to boot once. Log in with the existing user and verify the active root.

```sh
findmnt -n -o FSROOT --mountpoint /
findmnt -n -o OPTIONS --mountpoint /home
```

Expect `/@nautical-rescue-1` and a read-only home mount. A normal reboot returns to the original system. The clone stays on disk. Do not run package upgrades, bootloader commands or snapshot maintenance in the recovery clone.

## Encrypted VM

Identify partition 3 as the LUKS2 container. The installed mapper name must match the one in the system's `/etc/crypttab` and the original GRUB text recovery entry. For the usual `luks-<UUID>` name, open it from the root console. The passphrase is entered into cryptsetup directly.

```sh
cryptsetup luksUUID /dev/vda3
mapper="luks-$(cryptsetup luksUUID /dev/vda3)"
cryptsetup open --type luks2 --readonly /dev/vda3 "$mapper"
```

In every Btrfs mount command above, replace `/dev/vda3` with `"/dev/mapper/$mapper"`. Only for the optional writable phase, after a successful plan and all four unmounts in step 2, reopen the mapping with write access.

```sh
cryptsetup close "$mapper"
cryptsetup open --type luks2 /dev/vda3 "$mapper"
```

After the last unmount in step 3, close only the mapping you opened.

```sh
cryptsetup close "$mapper"
```

If the installed mapper has another name, use that exact name. A mismatch stops rescue. The tool does not unlock a volume, generate a key, modify its headers or write to the EFI partition.

## What the clone contains

| Data | One-boot behavior |
|---|---|
| Root, `/etc`, package database and `/opt` | Snapshot state in a new writable subvolume |
| `/home` | Current data mounted read-only, with program execution disabled on that mount |
| `/var/log`, `/var/cache` | Temporary memory-backed filesystems |
| Bundled model weights, `/boot`, EFI | Existing volumes left unmounted in the clone |
| Snapper store | Remains nested in the original root. The clone masks cleanup, timeline jobs and the GRUB snapshot watcher |
| Networking and graphical login | Standard network, SSH, Docker, Bluetooth and display services are masked in the clone. Keep virtual networking disconnected |

Treat the clone as sensitive. It includes older system configuration and any private files stored in the root snapshot. The helper compares account databases locally to reject a password or group-state rollback. It never prints those files or their digests and never copies or opens private keys individually. Third-party services installed since initial setup are outside the recovery profile's guarantees. A snapshot cannot undo changes in separate data subvolumes or firmware.

## Compatibility and scope

Both kernels on the separate boot filesystem must match the installed and snapshot module trees. The helper hashes each complete module tree and compares the current and snapshot results. It checks kernel and initramfs headers, menu pairing, root flags, EFI executable headers and matching EFI loader bytes. This is a compatibility check using a trusted local installation. It cannot authenticate a compromised system or reconstruct older initramfs images. If a kernel upgrade has crossed the selected snapshot, the tool refuses the operation.

The exact single-device Nautical layout is required, including a numeric read-only local Snapper snapshot, the five installed Btrfs mounts (`@`, `@home`, `@cache`, `@log` and `@models`), matching partition UUIDs on the same disk and at least 8 GiB free. Unexpected mounts, configured disk swap, other root layouts, partial clones, a writable snapshot or an existing destination cause refusal. A clone is published only after preparation with an atomic no-replace rename. There is no promotion, deletion, automatic disk selection, persistent GRUB change, new boot entry or firmware change.

## Integration and rehearsal

The guide is part of the existing live-only executable. Show `nautical-rescue guide | less` in the rescue greeting. It uses Linux sysfs, the udev database, the live mount table and device-node metadata. It never opens a block device or runs a subprocess. The displayed manual steps use the existing recovery checker, Bash, findutils, less and the tools below. No additional service is needed.

Install `installer/rescue/nautical-rescue` as `/usr/bin/nautical-rescue` mode 0755 and this guide as `/usr/share/doc/nautical-rescue/README.md` mode 0644 on the live image only. The tool checks `nautical.rescue=1`, the guarded Calamares marker and read-only ISO9660 media at `/run/archiso/bootmnt`. It needs Python 3.11 or newer, glibc and the Linux x86-64 [Btrfs ioctl interface](https://btrfs.readthedocs.io/en/latest/btrfs-ioctl.html). The guide uses util-linux, coreutils, btrfs-progs and cryptsetup. No new sudo rule is needed.

Run `python3 -ISB -m unittest discover -s installer/rescue/tests -v` on a native Linux filesystem. The rehearsal uses synthetic directories, fake device and Btrfs identities, and a simulated snapshot operation. File checks, clone configuration and no-replace publication run against disposable files. Set `NAUTICAL_VM_FIXTURES` to an optional directory containing copies of the virtual guest's `fstab`, `crypttab`, `grub.cfg` and Snapper config named `root`. This exercise does not prove a physical recovery boot. Use the disposable guest sequence above for that integration check.

See also [Btrfs snapshot nesting](https://btrfs.readthedocs.io/en/latest/btrfs-subvolume.html), [Snapper](https://man.archlinux.org/man/snapper.8.en) and [the GRUB entry editor](https://www.gnu.org/software/grub/manual/grub/html_node/Menu-entry-editor.html).
