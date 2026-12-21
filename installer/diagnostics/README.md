# Offline recovery check

Run this tool from a trusted live environment against an already mounted, offline Nautical root. The root subvolume, separate boot partition and EFI system partition should be visible at their usual locations under the supplied path. Read-only mounts are preferred. The tool never selects a disk, mounts a filesystem, asks for a passphrase, invokes target commands or repairs anything.

```sh
nautical-recovery-check --root /mnt/nautical
nautical-recovery-check --root /mnt/nautical --json
```

Use an absolute path without symlinks. The running root and pseudo-filesystem roots are excluded. Some installations restrict access to the EFI partition, snapshots and GRUB configuration. If files appear missing, first verify the correct volumes are mounted and readable. On writable mounts the reader needs permission to use Linux's no-atime flag.

| Evidence | What it establishes |
|---|---|
| System identity | The root identifies itself as Nautical with an Arch base |
| Fstab | The expected root, data subvolumes, package database, boot and EFI layout are declared |
| Current Linux and Linux LTS | Both kernel and initramfs headers are recognizable and each kernel matches a packaged module tree by SHA-256 |
| Modules | The tree lists Btrfs support, with NVIDIA module presence reported separately in JSON |
| GRUB | The current kernel, paired initramfs, LTS fallback, text recovery and expected root flags appear in the menu |
| Dedicated EFI | The vendor and fallback loaders have x86-64 EFI application headers and identical bytes |
| Shared Windows EFI | The read-only mount, distinct Windows and Nautical loaders, BCD, optional OEM fallback and visible Windows menu are checked. Preserve the original fallback. |
| Encryption | Root mapping, unlock arguments and initramfs hooks agree on the declared boot path |
| Snapper | A root configuration and a snapshot directory are visible |
| Live environment | Known installer, autologin and temporary sudo policy files are absent |

The checks never traverse home directories, model data, private keys, password databases, logs or snapshot contents. They read selected metadata, kernel and EFI binaries and short initramfs headers. Output omits raw configuration, machine identities, disk IDs, account names and unlock identifiers.

JSON version 1 exposes `result`, `counts` and a list of `checks`. Each check has a stable `id`, a `status`, a readable `detail` and limited `evidence`. A rejected root returns an error object. Exit status 0 means no checks failed, 1 indicates failures and 2 indicates invalid invocation or an inaccessible root. Warnings are reported separately.

Firmware state, Secure Boot trust, successful unlock, actual runtime mounts, kernel initialization and snapshot recovery require independent tests. For graphics failures, use GRUB's Linux LTS text recovery entry and sign in with the usual user account. Preserve matching kernel and boot files when recovering a root snapshot.
