# Nautical hardware acceptance

Run the checker as the logged-in desktop user, without sudo. Use the live ISO first and repeat on the installed system under **both Linux and Linux LTS**. The reference machine has a Ryzen 5 9600X, 32 GiB of RAM and an RTX 5060 Ti with 16 GiB of VRAM. Usable memory can differ from the nominal capacity.

```sh
nautical-hardware-check
nautical-hardware-check --json
nautical-hardware-check --no-gpu-query --json
```

The checker writes only to standard output. It never mounts a volume, reads raw disks, changes privileges, loads a model, activates a portal, starts a service or requests a power transition. It uses local system files and bounded queries to installed utilities. The normal GPU query uses `nvidia-smi` only for an already loaded, bound NVIDIA driver with device nodes present. It skips known sleeping GPUs and root sessions. Use `--no-gpu-query` to avoid that query entirely.

The report contains selected package versions, kernel releases, graphics and memory information. It excludes account names, hostnames, monitor and GPU serials, disk identifiers, private paths, model prompts and raw logs. Review it before sharing. Keep a separate copy for each boot and workload, identified by the ISO digest, build version and test stage. Live media does not test the installed graphics stack, Linux LTS, models or user services.

## Manual acceptance record

Mark each row **pass**, **fail** or **skipped** with the observed result and reason. The checker leaves these tests open. Use a backed-up, dedicated test installation. Keep the existing Arch and Windows installations out of the test. Disconnect external networking during offline acceptance.

| Test | Evidence to collect on the actual machine |
|---|---|
| Current and LTS boot | Boot without the ISO, sign in under each kernel and save separate reports. Verify the running release changes and agrees with its modules. Confirm NVIDIA acceleration in both sessions. |
| Fallback and unlock | Boot **Nautical Linux LTS - Text recovery**, confirm a regular console login, then reboot normally. If LUKS was selected, test unlock on both paths. Never record a passphrase. |
| Monitors, VRR and video | Check native modes, refresh rate, scaling, hotplug and each display. Play a local video and move windows across displays. Confirm VRR with the display's own indicator where available. An active connector alone cannot prove acceleration. |
| Audio and portals | Play a local clip, change outputs and check the microphone meter. In a trusted offline app, invoke the file chooser, share a harmless test window, cancel a second request and confirm sharing stops. Rerun the checker after using the portals. |
| Lock and resume | Save work, stop inference and lock the desktop. Suspend and resume twice. Require authentication and check displays, audio, input and GPU responsiveness after each cycle. Skip this on a live system or an active server. |
| Offline inference | For each installed role, choose it in Models and request a short offline response. Verify the reported provider. A CPU fallback cannot establish CUDA acceptance. Test Light on CPU separately if GGUF is present. Record any upstream Full fallback accurately. |
| Peak VRAM and desktop | Compare a clean report with reports during model load and a long answer. Record context length, observed minimum free VRAM and desktop responsiveness. These samples can miss the peak. Check window switching, scrolling, video and typing under load. |
| Unloading and No model | Stop inference in Models or run `nautical-model stop` in the test account. Confirm the server stops and memory is released. Test idle unload separately. Verify local diagnostics and the desktop still work with no model selected. |

Stop testing on a recurring boot failure, black screen, GPU error or failed resume. Record the failing stage without exporting private system logs.

## Reading the results

- `pass` means the stated check succeeded. A `warn` needs review. A `fail` identifies a mismatch or unsupported state. A `skip` records missing permissions, unavailable hardware or an inapplicable check. Lazy portals may be absent before first use.
- JSON schema `nautical-hardware-v1` contains `mode`, `checks`, `counts`, `packages`, `result` and `manual`. Overall priority is fail, warn, partial when checks were skipped, then pass. Exit 1 means an automated failure. Exit 0 still requires reviewing skipped and manual checks. Exit 2 indicates invalid invocation.
- JSON keys and check IDs are stable, with no clock or random values. A null package revision means absent or unrecognized. Free VRAM, connected displays and service state can change between runs.
- Kernel checks compare the boot image and packaged kernel by SHA-256, inspect initramfs headers, and check Btrfs and NVIDIA module metadata. These checks cannot prove a successful boot, working CUDA, signature enforcement or a successful suspend.
- The memory indicators estimate a fresh automatic launch under the defaults in `runtime/src/provider.rs`. They leave 1,024 MiB free and limit the model to 85% of total VRAM. Each session target counts existing GPU use plus 256 MiB for temporary allocations. Light targets 8 GiB total, caps its allocation at 4,352 MiB and needs 3,840 MiB. Full targets 12 GiB total, caps its allocation at 8,192 MiB and needs 7,168 MiB. A busy desktop can leave room for Full within its larger target while Light exceeds its smaller target.
- These estimates use a single sample per GPU and ignore personal settings. Check the selected provider after starting it. The checker inspects bundled file presence, GGUF headers, model metadata and the current user service state. It does not verify full weight checksums or inspect imported models.

## Packaging and fixture checks

Install `qa/hardware/nautical-hardware-check` at `/usr/bin/nautical-hardware-check` mode 0755 and this file at `/usr/share/doc/nautical-hardware-check/README.md` mode 0644. The same files work in an installed package and live overlay. Preserve the executable mode in the Archiso profile. No service, timer or sudo rule is required.

The script uses Python 3.11 or newer and its standard library. Local package queries use `pacman`. Module and session checks use `kmod` and `systemd`. The optional VRAM query uses `nvidia-utils`. Missing commands produce skips. Run `python -ISB qa/hardware/test_hardware.py` for synthetic fixture tests. The tests replace every system and device query with in-memory data.
