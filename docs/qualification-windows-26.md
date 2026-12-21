# Nautical Preview 17 · Windows alongside installer 26

**VM qualification passed on 21 December 2026. Physical qualification remains open.** Use only `nautical-0.1.0-26-alongside-x86_64.iso` for this test. Older Desktop media can erase a selected disk. Build 25 stopped before publishing the bootloader.

## Image identity

| Property | Value |
|---|---|
| Size | 6,146,490,368 bytes |
| SHA-256 | `882822dd17276cf42d4afe18eb92b31793ed2d5c5683c7ebe9bbc8589b7c43a6` |
| Local builder fingerprint | `6B8C60CC7160056619ED750CE2E11BBAD7624097` |
| Installer and live checks | `9d02dfcdf3e011ff1084f9e76e95ccfb0e46707f` |
| Reused signed Desktop payload | `0.1.0-24` from `3a148f644b42c458408fe708da39e88c9748587a` |

The ISO contains a rebuilt live environment with an installer that can only use an existing gap on a supported Windows disk. Calamares' whole-disk partition plugin is absent. The installed desktop reports package release 24. This build retains the existing No model, Light and Full preferences. Weights remain optional downloads.

The detached signature, Windows SHA-256, internal live filesystem SHA-512, signed repository, packages and offline payload passed verification. The signature identifies the local builder. It does not enable UEFI Secure Boot.

## What changed

Linux can assign the original EFI partition a different device number after the GPT is reread. The earlier guard compared the old number at the end of setup. A controlled replay reproduced that failure and passed with the fix. The previous failed VM did not record the old and new numbers together.

The installer now rechecks the pinned disk and both GPT copies after the append, before formatting either new partition. It verifies the partition type, parent, number, range, identifiers, FAT filesystem, existing files and firmware. Only the kernel device number may be rebound once. Mount and file checks remain active through bootloader publication.

## Regression evidence

| Check | Observed result |
|---|---|
| Automated suites | 219 passed, zero skips. Installer 100, live 22, rescue 28, updates 25, recovery 44. The dedicated rescue suite used an archived VM metadata fixture. |
| Independent checker | Positive self-tests passed and 19 invalid cases were rejected. |
| Negative live tests | A missing active Windows boot record, no unallocated space and a request larger than the available gap each stopped installation. Cancelling the final 40 GiB review left the entire disk overlay unchanged. Calamares labels the cancellation as an installation failure and reports that setup was cancelled. |
| Real GUI installation in QEMU | 500 GB virtual NVMe, 260 MiB FAT32 ESP, MSR, NTFS, 80 GiB gap and Windows recovery partition. Added only 2 GiB ext4 boot and 78 GiB unencrypted Btrfs root. |
| Disk comparison | Original disk GUID and every original GPT entry matched. No retained changes in the MSR, Windows data or recovery partitions. Original Microsoft loader, test BCD, fallback and Lenovo sentinel matched byte for byte. FAT check passed. Only the Nautical directory and loader were added to the ESP. |
| Firmware | Windows entry bytes and attributes were preserved. Nautical was appended last. With the ISO removed, ordinary startup and the visible Windows Boot Manager entry in GRUB both reached the same synthetic loader as the baseline. |
| Nautical startup | Normal Linux 7.3.9 and Linux LTS 6.18.68 reached Hyprland. The standard session showed zero failed system and user units. The shared ESP was mounted read-only. Regenerating GRUB to a temporary file retained the correct Windows entry and passed its syntax check. |
| Recovery | The LTS text console accepted login. The first Btrfs snapshot booted into a temporary recovery session. After shutdown, all six boot test overlays showed no retained changes on the four original partitions. No rollback was attempted. |

The VM used an EFI test application at the Microsoft boot path. The test can verify firmware selection, GRUB chainloading, disk layout and preservation of the original files. Physical Windows, genuine BCD, BitLocker unlock, Windows updates, Secure Boot, power-loss recovery and the Lenovo firmware and storage controller remain untested. No physical disk was repartitioned.

![GRUB on the installed VM with Windows Boot Manager selected](images/preview17/alongside-grub.png)

## Before installing

Follow the [dual-boot guide](dual-boot.md). Save backups and the matching recovery key off the machine, check Windows health and shrink capacity, and confirm the new space is unallocated. Leave Windows boot files, recovery partitions and storage-controller settings alone. The installed system normally starts Windows first. Use the one-time firmware menu to select Nautical.

Use the build 26 live environment for offline shared-ESP diagnostics. The older installed diagnostics can expect identical fallback loaders. Never replace an OEM fallback to satisfy that check. The dedicated-disk rescue writer is outside the scope of this layout.
