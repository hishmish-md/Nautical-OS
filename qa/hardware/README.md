# Nautical hardware acceptance

Run the checker as the logged-in desktop user, without sudo. Use the live ISO first and repeat on the installed system under **both Linux and Linux LTS**. The reference machine has a Ryzen 5 9600X, 32 GiB of RAM and an RTX 5060 Ti with 16 GiB of VRAM. Usable memory can differ from the nominal capacity.

Both the live USB and installed desktop include the checker and Python. No extra Python packages are needed. For a first live check use `nautical-hardware-check --no-gpu-query`. For installed checks use a terminal or **Nautical → Tools → Check hardware**. To save a machine-readable report, choose the JSON command and redirect it to a new file in a private directory.

```sh
nautical-hardware-check
nautical-hardware-check --json
nautical-hardware-check --no-gpu-query --json
```

The checker writes only to standard output. It never mounts a volume, reads raw disks, changes privileges, loads a model, activates a portal, starts a service or requests a power transition. It uses local system files and bounded queries to installed utilities. The normal GPU query uses `nvidia-smi` only for an already loaded, bound NVIDIA driver with device nodes present. It skips known sleeping GPUs and root sessions. Use `--no-gpu-query` to avoid that query entirely.

The report contains selected package versions, kernel releases, graphics and memory information. It excludes account names, hostnames, monitor and GPU serials, disk identifiers, private paths, model prompts and raw logs. Review it before sharing. Keep a separate copy for each boot and workload, identified by the ISO digest, build version and test stage. Live media does not test the installed graphics stack, Linux LTS, models or user services.

## Manual acceptance record

Mark each row **pass**, **fail** or **skipped** with the observed result and reason. The checker leaves these tests open. Use a backed-up, dedicated test SSD. Keep the original Arch, Windows and backup drives physically disconnected. Disconnect external networking during offline acceptance.

| Test | Evidence to collect on the actual machine |
|---|---|
| Current and LTS boot | Boot without the ISO, sign in under each kernel and save separate reports. Verify the running release changes and agrees with its modules. Confirm NVIDIA acceleration and check keyboard layout and lock indicators in both sessions. |
| Fallback and unlock | Boot **Nautical Linux LTS - Text recovery**, confirm a regular console login, then reboot normally. If LUKS was selected, test unlock on both paths. Never record a passphrase. |
| Monitors, VRR and video | Check resolution, refresh rate, scaling, rotation and hotplug for each display. Play a local video and move windows across displays. Confirm VRR with the display's own indicator where available. An active connector alone cannot prove acceleration. |
| Removable storage | After installation, connect only a trusted expendable USB data drive. Open Files, verify the volume and eject it before disconnecting. Leave backups isolated. |
| Audio and portals | Play a local clip, change outputs and check the microphone meter. In a trusted offline app, invoke the file chooser, share a harmless test window, cancel a second request and confirm sharing stops. Rerun the checker after using the portals. |
| Lock and resume | Save work, stop inference and lock the desktop. Suspend and resume twice. Require authentication and check displays, audio, input and GPU responsiveness after each cycle. Skip this on a live system or an active server. |
| Offline inference | For each installed role, choose it in Models and request a short offline response. Verify the reported provider. A CPU fallback cannot establish CUDA acceptance. Test Light on CPU separately if GGUF is present. Record any upstream Full fallback accurately. |
| Peak VRAM and desktop | Compare a clean report with reports during model load and a long answer. Record context length, observed minimum free VRAM and desktop responsiveness. These samples can miss the peak. Check window switching, scrolling, video and typing under load. |
| Unloading and No model | Stop inference in Models or run `nautical-model stop` in the test account. Confirm the server stops and memory is released. Test idle unload separately. Verify local diagnostics and the desktop still work with no model selected. |

Stop testing on a recurring boot failure, black screen, GPU error or failed resume. Record the failing stage without exporting private system logs.

The installed graphical session normally mounts eligible external USB volumes formatted as FAT, exFAT, NTFS or ext4. It leaves opening Files to you and never prompts for an unlock password through this helper. Encrypted devices, loop devices, the live session and snapshot boots are outside this policy. A separate checker run does not mount or eject any volume.

On paired US and Arabic layouts, test the installer-selected group shortcut, usually **Alt + Shift**, with ordinary letters in each desktop session. Switch to US before entering a password. Early disk unlock and text recovery use US for this pair.

If sudo rejects a password, stop retrying. Check the active keyboard layout, Caps Lock and Num Lock in that session. Test only harmless characters in a blank editor. On the installed system, inspect `id -nG` privately for the expected `wheel` membership. Group membership alone cannot establish permission. Allow any temporary lockout to clear and ask the administrator to investigate persistent failures. Keep credentials, group lists and account details out of the report.

## Reading the results

- `pass` means the stated check succeeded. A `warn` needs review. A `fail` identifies a mismatch or unsupported state. A `skip` records missing permissions, unavailable hardware or an inapplicable check. Lazy portals may be absent before first use.
- JSON schema `nautical-hardware-v1` contains `mode`, `checks`, `counts`, `packages`, `result` and `manual`. Overall priority is fail, warn, partial when checks were skipped, then pass. Exit 1 means an automated failure. Exit 0 still requires reviewing skipped and manual checks. Exit 2 indicates invalid invocation.
- JSON keys and check IDs are stable, with no clock or random values. A null package revision means absent or unrecognized. Free VRAM, connected displays and service state can change between runs.
- Kernel checks compare the boot image and packaged kernel by SHA-256, inspect initramfs headers, and check Btrfs and NVIDIA module metadata. These checks cannot prove a successful boot, working CUDA, signature enforcement or a successful suspend.
- On an installed NVIDIA system, review missing or unrecognized `nvidia-utils`, `nvidia-open` and `nvidia-open-lts` revisions alongside the module checks for each kernel. An unrecognized package version needs local verification.
- `power.nvidia` reads loaded driver parameters and the system unit-file states of `nvidia-suspend`, `nvidia-resume` and `nvidia-hibernate`. With kernel suspend notifiers enabled, explicit or automatic memory preservation and disabled or absent legacy hooks match the current policy. With notifiers off, the legacy path requires explicit preservation and all three hooks enabled. A warning means review conflicting or incomplete settings before suspend. A skip leaves the policy unverified. A pass establishes configuration only. It cannot establish successful resume or hibernation support.
- **Before suspend**, allow free disk space equal to total VRAM across all NVIDIA adapters plus 5%, rounded up to the next MiB. A reported 16,384 MiB needs 17,204 MiB. The checker samples available space on the default `/var/tmp` filesystem when all GPU readings are available. Missing, read-only or undersized storage needs review. With `--no-gpu-query`, custom paths, incomplete GPU readings or unrecognized filesystems, verify capacity locally before testing. Use `df -h /var/tmp` for the default path. Keep its output private. No space is reserved and a later workload can consume it.
- The Preview 17 Desktop USB ships without model weights. A Light or Full choice can appear as a suggestion in Welcome while the bundled profile remains `none`. Skip inference checks until a model is available.
- The memory indicators estimate a fresh automatic launch under the defaults in `runtime/src/provider.rs`. They leave 1,024 MiB free and limit the model to 85% of total VRAM. Each session target counts existing GPU use plus 256 MiB for temporary allocations. Light targets 8 GiB total, caps its allocation at 4,352 MiB and needs 3,840 MiB. Full targets 12 GiB total, caps its allocation at 8,192 MiB and needs 7,168 MiB. A busy desktop can leave room for Full within its larger target while Light exceeds its smaller target.
- These estimates use a single sample per GPU and ignore personal settings. Check the selected provider after starting it. The checker inspects bundled file presence, GGUF headers, model metadata and the current user service state. It does not verify full weight checksums or inspect imported models.

## Packaging and fixture checks

Install `qa/hardware/nautical-hardware-check` at `/usr/bin/nautical-hardware-check` mode 0755 and this file at `/usr/share/doc/nautical-hardware-check/README.md` mode 0644. The same files work in an installed package and live overlay. Preserve the executable mode in the Archiso profile. No service, timer or sudo rule is required.

The script uses Python 3.11 or newer and its standard library. Local package queries use `pacman`. Module and session checks use `kmod` and `systemd`. The optional VRAM query uses `nvidia-utils`. The backing store check uses `findmnt` from `util-linux` and recognizes Btrfs, ext4 and XFS. Run `python -ISB qa/hardware/test_hardware.py` from the source tree for synthetic fixture tests. The tests replace every system and device query with in-memory data.
