# Nautical single-disk dual-boot regression

These Linux tools create disposable test files for an offline QEMU and OVMF exercise. They never launch a VM, mount a filesystem, attach a loop device, or require administrator privileges. A synthetic GRUB application stands in for Windows Boot Manager. Its BCD and OEM files are sentinels. The original Windows operating system, Microsoft binaries and user data are absent.

## Environment

Use an ordinary account in a private scratch directory outside the repository. Use a local Linux filesystem supporting sparse files, SEEK_DATA and SEEK_HOLE. Keep the fixture, overlays and output folders in place for the entire exercise. Each new overlay uses an absolute path to its backing image. Create each output directory only through the command shown. The tools reject root execution, symlinks, special input files and existing output directories. Use only trusted images created by this harness.

Use Python 3.11 or later and install `virt-firmware` into a virtual environment. The tested version was 26.12.1. Other required commands come from util-linux, dosfstools, mtools, ntfs-3g, GRUB with x86-64 EFI modules, QEMU disk utilities, btrfs-progs and e2fsprogs. Supply a clean, writable-format, non-Secure-Boot OVMF VARS template matching your OVMF CODE image. The template itself is read only. Use an actual file path without symlinks.

Run the commands from the repository root in a shell with the virtual environment activated. Set `OVMF_VARS` to your template first.

```sh
qa=qa/dual-boot
scratch=$(mktemp -d)
python -B "$qa/selftest.py" --ovmf-vars "$OVMF_VARS"
```

The self-test uses a temporary 38 GiB sparse logical disk and a 35 GiB gap. It simulates an installation by writing test GPT entries, a synthetic boot filesystem and the root superblock. It exercises both the success and rejection paths. A passing self-test qualifies the checker only. The expected mkntfs warning concerns private, newly created NTFS image files. Running the self-test does not start QEMU guests.

## Prepare the large fixture

```sh
fixture="$scratch/fixture"
python -B "$qa/build.py" "$fixture" --ovmf-vars "$OVMF_VARS" > "$scratch/initial.json"
python -B "$qa/bootcopies.py" "$fixture" "$scratch/control"
python -B "$qa/bootcopies.py" "$fixture" "$scratch/cancel"
python -B "$qa/bootcopies.py" "$fixture" "$scratch/install"
```

The baseline represents a 500,000,000,000-byte NVMe with four GPT entries. It has a 260 MiB FAT32 ESP, a 16 MiB MSR, an NTFS Windows stand-in and a 1 GiB NTFS recovery volume. The gap after the Windows partition is **80 GiB of unallocated space**. Free bytes inside NTFS would remain unavailable to the installer. The baseline is sparse. Leave room for actual guest writes, temporary verification files and branch overlays.

Keep `initial.json` separately for comparison with the adjacent fixture manifest. The raw fingerprint covers file length and allocated extents including their offsets. Repacking or copying a sparse image can change this fingerprint. It is a local consistency check and provides no protection against someone rewriting both the reference and the image.

## Exercise three independent guests

Attach each matching `default.qcow2` as the sole guest NVMe and `default.fd` as writable firmware variables, with the matching read-only OVMF CODE. Never attach the baseline directly. Do not use physical drive passthrough. Shut down each guest fully before inspecting its files.

1. Boot the control without installation media. Record the screen reading **WINDOWS BOOT MANAGER - EFI WITNESS SUCCESS**. The OEM fallback displays a different message.
2. Boot the cancellation branch from the ISO. Record the live guest's BootOrder from efibootmgr, choose the alongside option, reach the final review, then cancel.
3. Boot the installation branch from the ISO. Record BootOrder again. Install alongside using the 80 GiB gap and power off before the first installed boot. Keep the stopped source untouched while using its independent boot copies.

Use the actual comma-separated hexadecimal BootOrder for each guest in place of the two shell variables below. OVMF can insert entries for the optical drive, NVMe and shell. Omitting `--prior-order` leaves the prior ordering check explicitly unverified.

```sh
python -B "$qa/verify.py" "$fixture" "$scratch/cancel/default.qcow2" "$scratch/cancel/default.fd" \
  --before --prior-order "$CANCEL_ORDER" > "$scratch/cancel.json"
disk="$scratch/install/default.qcow2"
vars="$scratch/install/default.fd"
python -B "$qa/verify.py" "$fixture" "$disk" "$vars" \
  --gib 80 --menu --prior-order "$INSTALL_ORDER" > "$scratch/installed.json"
python -B "$qa/bootcopies.py" "$fixture" "$scratch/reboot" \
  --installed "$disk" "$vars" > "$scratch/reboot.json"
```

The verifier expects direct overlays with the original raw baseline as backing. It checks matching primary and backup GPTs, original entries, disk identity, retained QCOW2 allocations across MSR, Windows and recovery, FAT consistency, the exact EFI path inventory, original EFI file hashes and the Windows boot record. Install mode also checks both new partition ranges, ext4 and Btrfs header labels, the new loader's PE header, the active Nautical device path and placement at the end of BootOrder. The optional menu check reads the 2 GiB boot slice and checks the GRUB script and chainloader target. Keep the exit status and JSON results.

## Check the installed boot paths

Start a separate guest for each pair in `$scratch/reboot` without the ISO or a firmware boot-order override. Each pair has a private nested QCOW2 overlay. The original installation remains the backing image. Only the one-time copies get an appended BootNext variable.

| Pair prefix | Expected observation |
| --- | --- |
| `default` | Original firmware preference survives. Record which entry actually starts. |
| `windows` | The Microsoft-path synthetic success screen appears. |
| `nautical` | GRUB presents Nautical, recovery and Windows Boot Manager. Select Windows and confirm the same success screen. |

Create another fresh branch directory to boot Nautical normally and exercise its desktop. Record the firmware order before and after, screenshots and any failed checks. Never pass nested reboot overlays to the direct-overlay verifier.

## Evidence limits

A clean offline report describes final overlay contents. It cannot prove that no transient writes occurred. It does not test real Windows, the validity of Windows BCD data, BitLocker recovery, Secure Boot, firmware-specific behavior, Windows update interactions or interruption during an EFI write. Record those separately on suitable hardware. A successful EFI chainload of the stand-in is evidence for that path only.
