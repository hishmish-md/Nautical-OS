# Bootable second virtual disk

This fixture checks whether a Nautical installation leaves another disk's GPT, EFI boot path and data intact. It contains two locally generated GRUB EFI programs and synthetic partition data. It contains no Windows installation, Microsoft executable, BitLocker volume or personal files. It cannot establish compatibility with a real Windows installation.

## Build as an ordinary Arch user

The required packages are `python`, `util-linux`, `dosfstools`, `mtools` and `grub` with its x86-64 EFI platform files. Run from the repository root on a Linux filesystem with sparse file and `SEEK_DATA`/`SEEK_HOLE` support. The output directory must be new and its parent must already exist. Root execution, symlink components and existing destinations are rejected.

```sh
scratch=$(mktemp -d)
witness="$scratch/second-disk"
python -ISB qa/witness/witness.py build "$witness" > "$scratch/build.json"
recorded_fingerprint=$(python -ISB -c 'import json, sys; print(json.load(sys.stdin)["fingerprint_sha256"])' < "$scratch/build.json")
printf '%s\n' "$recorded_fingerprint"
```

The builder writes `witness.img` and `fingerprint.json` inside the new private directory. Record the printed `fingerprint_sha256` value separately before running a guest. The raw disk is logically 96 GiB. It occupied about 5 MiB in the Arch test environment. Preserve sparseness when copying and keep this image separate from installed and live packages.

| GPT partition | Size | Test content |
|---|---:|---|
| EFI System | 260 MiB | FAT32, x86-64 fallback and synthetic Microsoft-path marker |
| Microsoft reserved | 16 MiB | Reserved blank space |
| Synthetic NTFS placeholder | Remaining data area | NTFS-shaped first and last sectors |
| Recovery | 1 GiB | Recovery GUID and attributes, synthetic first and last sectors |

The builder uses `sfdisk` on its new sparse file. It formats a separate temporary ordinary file with `mkfs.fat`, fills it with mtools and copies nonzero chunks into the EFI partition. Neither a mount nor a loop device is needed.

## Installation check

Pass `--witness "$witness/witness.img"` to the existing `qa/guest.py` boot action, alongside the desired ISO and a separate, disposable blank VM disk. Use absolute paths. The second disk's serial is `NAUTICAL-WITNESS-02`. Check the disk labels and capacity. Both eligible disks may appear. Inspect the formatted disk warning, cancel without installing and then select only `NAUTICAL-SCRATCH-01`. Check the summary again before writing.

Set `guest` to the disposable guest's directory. While the VM is running, capture `python qa/guest.py "$guest" io` before and after installation. On the witness, require zero `wr_operations`, `wr_bytes`, `unmap_bytes` and `wr_zeroes_bytes`. The guest uses a temporary overlay for this disk, so the backing file can stay identical even if the guest attempted a write. A clean run requires both zero write counters and an unchanged backing file.

In the firmware boot menu select the witness disk to exercise its fallback. The video console and COM1 show **NAUTICAL QA - SECOND VIRTUAL DISK BOOTED** and the EFI path. Both programs only display a message, wait and halt.

- `EFI/BOOT/BOOTX64.EFI` is the default firmware fallback.
- `EFI/Microsoft/Boot/bootmgfw.efi` is an independent GRUB test marker that displays its own path.

After shutting down the guest, use the fingerprint recorded before the run.

```sh
python -ISB qa/witness/witness.py verify "$witness" --expect "$recorded_fingerprint"
```

Verification returns a JSON result and a nonzero exit status on failure. It checks both GPT headers and partition arrays, hashes 282 MiB covering the protective MBR, GPT regions, complete ESP and MSR, and the start and end of both placeholders. It checks allocated extents in the remaining gaps for unexpected nonzero data. It also reads both EFI applications from the image and checks their headers and SHA-256 values. The fingerprint covers this structured report. It is specific to a build because GRUB and FAT timestamps can vary. Without `--expect`, verification compares only with the adjacent JSON file.

## Rehearse independently

```sh
python -ISB qa/witness/test_witness.py
NAUTICAL_WITNESS_BOOT=1 python -ISB qa/witness/test_witness.py
```

The optional second command needs `qemu-system-x86` and `edk2-ovmf`. It boots only the fixture in a fresh 512 MiB TCG guest using copied firmware, a temporary disk overlay and no network adapter. It checks COM1 and revalidates the fingerprint after shutdown. The tests also check refusal of existing destinations and symlinks, external fingerprint mismatches and changes across partition boundaries and sparse holes. With `gptfdisk` installed, `sgdisk -v "$witness/witness.img"` provides a separate GPT check.
