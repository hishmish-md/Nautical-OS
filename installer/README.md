# Nautical installer

**Single-drive Windows setup** uses the [build 26 alongside guide](../docs/dual-boot.md). The instructions below describe dedicated-disk media and erase the selected drive. Never follow those steps on a Windows drive you want to keep.

Start with a [disposable x86-64 UEFI guest](../docs/try.md) and a dedicated virtual disk. Keep physical disks out of the guest. For a [hardware install](../docs/hardware.md), verify the target disk's serial number, `/dev/disk/by-id/...` identifier, and PCI/bus address before erasing it.

## Install from the live desktop

1. Verify the ISO signature against a trusted project fingerprint and check its SHA-256 digest before booting. Leave the installation medium connected throughout setup.
2. Choose **Install Nautical** or run `nautical-install` without arguments. This opens the privileged installer from the live account. Preview has no install payload. Preview 17 standard Desktop offers No model, Light and Full. The last two highlight a suggested Hugging Face download in Welcome. All three install offline without weights. A separate click starts the download. Older Complete media can offer bundled models.
3. Select language, time zone, keyboard and model. For Dubai time with English dates and numbers, use the lower **Change…** on **Location** and choose `en_US.UTF-8` or `en_GB.UTF-8`. Test the keyboard layout. The model page shows graphics hardware and RAM. It makes no assumptions about available VRAM. Full identifies the upstream Qwen 7B Instruct fallback when metadata declares `fine_tuned: false`.
4. Select the target internal drive. Verify its device node, model, serial number, `/dev/disk/by-id/...` ID, PCI/bus address, size, and current partition layout before choosing **Erase disk**. Empty, RAW, MBR, GPT, and previously formatted unmounted internal disks can all be selected directly without manual `wipefs` or zeroing. Optional LUKS2 protects the system, home and application data. The EFI and boot filesystems remain readable before you enter the passphrase.
5. Create a user with a strong password of at least 10 characters for login and sudo. Root login and automatic login are disabled. Confirm only after checking the exact target disk ID, serial number, and PCI address on the Summary page and final confirmation prompt. A failure after confirmation may leave the disk partially written.
6. When setup finishes, power off, remove the media and select the new disk from the one-time firmware boot menu. A named Nautical entry may be absent. GRUB offers current Linux first, Linux LTS and an LTS text recovery entry. If encrypted, enter the unlock passphrase after GRUB, then sign in with your account password.

| Selection | Minimum drive size | Offline payload |
|---|---:|---|
| No model | 35 GiB | Desktop and tools with future model import |
| Light or Full · Download later | 35 GiB | Standard Desktop and a suggested download for Welcome |
| Bundled Light or Full on older Complete media | 80 GiB | Desktop, selected weights, optional GGUF and local runtime |

The installed profile is recorded in `/etc/nautical/model-profile`. Download-later choices keep the profile at `none` and record a suggestion in `/etc/nautical/model-suggestion`. Start a model from the assistant after installing or importing it. No model server starts during installation or login.

The keyboard choice is separate from regional formats. When Calamares pairs a non-Latin layout with US, both graphical sessions keep the pair and the group switch. Use your configured shortcut (usually Alt + Shift) to return to US before entering passwords. For paired layouts, early disk unlock and the text console always use US input. Test the US keys with ordinary text and use passwords and a long disk passphrase you can type with those keys. Never enter a passphrase in the keyboard test field.

## Disk and boot boundaries

Setup requires 64-bit UEFI. It refuses detected Secure Boot. This release supports installing onto any eligible unmounted internal SSD/HDD or virtual disk using whole-disk GPT partitioning (**Erase disk**). Shared drives, partition resizing, removable and USB targets, live boot media, mounted disks, manual partitioning, LVM and BIOS boot are excluded.

The live shell exposes one argument-free sudo entry. The launcher records eligible internal disk fingerprints and hardware identifiers in a root-only session. The patched [Calamares](https://codeberg.org/Calamares/calamares) partition module passes only those disks to KPMcore, displays each drive's device node, model, serial number, `/dev/disk/by-id/...` path, PCI/bus address, size, and existing partition layout in the selector, Partition banner, Summary page, and final confirmation dialog, and skips OS probing and global mount or volume cleanup. A missing guard or session blocks installation.

The guard checks device path, device number, disk sequence, capacity, transport, and active usage. It protects the live boot medium (`/run/archiso/bootmnt` and live mounts), `iso9660` media, read-only or removable drives, USB/non-internal transports, and disks with mounted partitions, active swap, or active dm/LVM/RAID holders. Unmounted internal disks — whether empty, RAW, MBR, GPT, or previously formatted — are selectable directly in the installer and wiped cleanly when you confirm **Erase disk**. Always double-check the serial number, Disk ID, and PCI address on multi-disk systems, and keep verified backups and any BitLocker recovery key before physical testing.

After confirmation, the installer verifies the selected manifests and checks every selected file against its signed digest before partitioning. It then rechecks the drive and permits one target per session. Failure after partitioning can leave the new disk partially installed.

| Partition | Filesystem | Use |
|---|---|---|
| 1 | FAT32, 512 MiB | New EFI partition at `/boot/efi` |
| 2 | ext4, 2 GiB | Kernels, initramfs and GRUB at `/boot` |
| 3 | Btrfs, remaining space | Root, home, logs, cache and model subvolumes, optionally inside LUKS2 |

GRUB installs with `--no-nvram`. A separate installer step tries to register **Nautical** for the new EFI partition and append it after existing boot entries. If firmware registration fails, select the new disk in the firmware menu. Its fallback loader is `EFI/BOOT/BOOTX64.EFI`. GRUB's OS discovery and BootNext helper are disabled. The initramfs handles LUKS2 unlock with `sd-encrypt`. No unlock key is copied into the plaintext boot files. Text recovery uses Linux LTS, basic graphics and a regular console login.

Before boot setup, Nautical checks each mounted Btrfs subvolume against the selected disk and records it explicitly in `/etc/fstab`. This also handles Arch KPMcore returning `Btrfs`, which can leave Calamares 3.4.3 with just one generic root entry. An inconsistent device, duplicate mount or partial layout stops setup.

Snapper creates an initial root snapshot. The package database stays inside it. Keep independent backups of user and application data, matching kernels, initramfs and EFI files. Restoring only a root snapshot cannot restore these separate filesystems.

The GRUB snapshots submenu opens a temporary root over a saved snapshot. Changes under `/home` can persist. An older snapshot may lack modules for the kernels currently in `/boot`. Reboot into **Nautical Linux** or **Nautical Linux LTS** before updating packages.

## Build and integration

Use an unprivileged account in a clean Arch build environment. From the repository root, run `(cd installer/package && makepkg --syncdeps --cleanbuild)`. Set `NAUTICAL_BUILD_JOBS` to adjust the default of three compiler jobs. The recipe pins [Calamares 3.4.3](https://codeberg.org/Calamares/calamares/releases/tag/v3.4.3) and the disk guard patch by SHA-256. It uses Arch's pybind11. Upstream partition sources modified by the patch are GPL-3.0-or-later.

The release tarball's detached signature was checked against the maintainer key with primary fingerprint `00ACD15E25A79FEE028B0EE57FEA3DA6169C77D6`. Verify the upstream signature and source digest again before changing the pin. The project build signs the resulting local package and repository.

`build/image.sh` uses `installer/apply-overlay.sh` to stage the live configuration and copy the shared navigation mark from the desktop package. Keep the launcher and both privileged helpers executable and the sudoers file at mode 0440 in Archiso's file permissions. Keep `copytoram=n` on both installer boot entries so Archiso retains the mounted medium.

| Location | Responsibility |
|---|---|
| `package/` | Pinned package, C++ disk guard and required module checks |
| `overlay/etc/calamares/` | Step order, storage policy, account rules, locale and branding |
| `overlay/usr/share/nautical-installer/` | Model chooser and text recovery template |
| `overlay/usr/lib/nautical-installer/` | Launcher, disk validation, deployment and boot setup |
| `overlay/usr/lib/calamares/modules/` | Three Calamares job adapters |
| `diagnostics/` | [Offline recovery audit](diagnostics/README.md) |
| `addons/` | [Add models and the GPU runtime or remove a verified bundled model](addons/README.md) |
| `updates/` | [Preview and apply signed updates to existing Nautical packages](updates/README.md) |
| `rescue/` | [Prepare a one-boot recovery clone of a matching root snapshot](rescue/README.md) |
| `tests/` | Filesystem fixtures, upstream schema checks and a synthetic GPT image |

The medium is mounted at `/run/archiso/bootmnt/nautical`. Every installation requires `x86_64/target.sfs` and `x86_64/target.sfs.sha256`. Only bundled AI profiles additionally need `runtime/runtime.sfs` and its adjacent `.sha256`. Image checksums name the image basename. The target expands into the mounted root and the runtime into `/opt/nautical/runtime`.

Each `models/<profile>.sha256` lists files relative to the models directory. Entries belong to `<profile>/` or name its optional `<profile>.gguf` sibling. Only regular model files are accepted. Runtime symlinks belong inside the SquashFS image.

Every required `.sha256` needs an adjacent binary detached signature named `.sha256.sig`. The launcher and installation job use `/usr/bin/gpgv` with the live system's `/usr/share/pacman/keyrings/nautical.gpg` to check the exact manifest bytes. Verify the complete signed ISO before boot to establish trust in the included public key and installer.

## Verification

On Linux, install Python, PyYAML, jsonschema, util-linux, GnuPG and squashfs-tools. Run tests on a native Linux filesystem that supports atomic no-replace rename. Set `CALAMARES_SOURCE` to the unpacked pinned release to include its configuration schemas.

```sh
CALAMARES_SOURCE=/path/to/calamares-3.4.3 python3 -B -m unittest discover -s installer/tests -v
```

The checks use generated files and a memory-backed synthetic disk. They perform no partitioning or mounting. To add a QEMU witness, create a new sparse file on Linux with `python3 installer/tests/windows_fixture.py /path/to/witness.img`. Pass `--witness /path/to/witness.img` to the boot action in `qa/guest.py`. The fixture contains GPT entries and synthetic FAT and NTFS sectors. It contains no bootable Windows installation.

Confirm eligible unmounted disks show their exact serial/ID/PCI metadata while mounted or live boot media are excluded. Before closing QEMU, inspect any untouched witness disk's block statistics for writes, discards and write-zero operations. Snapshot mode protects its backing file, so a matching file digest alone cannot establish that the guest made no writes.

Repeat the offline installation for each model and with LUKS2. Boot current Linux, LTS and text recovery without the ISO. Check the chosen model, keyboard, encrypted unlock and desktop login. A real Windows coexistence test, NVIDIA hardware qualification and a complete snapshot restore remain separate release checks.
