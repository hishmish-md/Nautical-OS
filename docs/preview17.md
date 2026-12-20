# Preview 17 Desktop qualification · 20 December 2026

**VM checks passed. Physical acceptance remains open.** Target date 22 December. This candidate is for fresh installs. The package release number is shared with the earlier P17 build. Identify the candidate by digest and keep earlier images separate.

- Source `5642ce6739335edf57ff8eb76e24ae7abd6f6779`
- Image `nautical-0.1.0-desktop-x86_64.iso` (5,655,470,080 bytes)
- SHA-256 `ef8ff9ecc4505d62b028d022129d7eb7595869567b4f50e129d9c4840fb7c50d`
- Signing fingerprint `6B8C60CC7160056619ED750CE2E11BBAD7624097`

## Verification

The inherited VM was checked before changing code. Its installer completed, sudo worked, quick diagnostics passed and no services failed. That build defaulted to Openbox in the VM and enabled daily checks.

The revised image passed signature and digest verification under Arch and Windows. The package list includes 12 Nautical packages and excludes Docker, Podman and dunst. The build reported optional firmware warnings. Targeted checks passed across installer (59), desktop (39), handbook (21), app (79), runtime (32) and the separate measurement helper (2).

A fresh offline UEFI guest with 6 GiB RAM and a 128 GiB virtual disk completed a LUKS2/Btrfs install. The installer offered all three choices. Light was exercised end to end through Welcome, where it appeared as a suggestion with no running model. No weights ship in this image. At 1280×800 the bottom of the installer summary controls was partly clipped but clickable.

| Installed guest | Linux 7.3.9-arch1-1 | Linux 6.18.68-2-lts |
|---|---|---|
| Unlock, Hyprland login, sudo | Passed | Passed |
| Quick diagnostics | 5/5 | 5/5 |
| Failed user or system services | 0 | 0 |
| Memory used at check | 1,128 MiB | 900 MiB |

These are single samples under different startup conditions. They cannot establish a physical idle baseline. On Linux, Super+C closed the focused terminal. Daily diagnostics started disabled. The warning, cancel, enable and disable paths worked. The setting persisted into LTS. Package database, zram, EFI entry, snapshot menu generation and enabled NVIDIA sleep units were checked. Snapshot recovery and GPU sleep still need execution.

## Remaining evidence

1. Run the [hardware checks](../qa/hardware/README.md) live and on both installed kernels. Verify the intended drive independently before erasing anything. Check boot coexistence, sudo with the actual keyboard layout, both displays, VRR, suspend and resume.
2. Collect [idle samples](../qa/qualification/README.md) without inference. Investigate persistent memory growth or CPU spikes. Repeat the P16 bug, watchlist and polish checks on hardware.
3. Test live downloads of both profiles, start each separately and run `nautical-model check`. Compare GPU throughput and memory against P16. Public file metadata matched the retained exports and the partial-file regression passed locally. The guest was offline. The upstream main revisions can change.
4. Record the physical results before release. No physical install or upgrade was performed in this run.
