# Preview 17 Desktop qualification · 20 December 2026 UTC

**21 December update.** The owner reported a pass with minor notes on a physical plain Btrfs install. See the [hardware results, skipped checks and snipping shortcut](preview17-hardware.md). The original VM record below describes the signed image at the time of the freeze. The later shortcut change is separate.

## Original private handoff

**Private installation candidate.** The frozen ISO passed an encrypted UEFI installation and recovery tests in a VM. Physical qualification and public distribution clearance remain open. This is a whole-drive installer. Installing on an existing disk, including a Preview 16 disk, erases it. Every installation target was a virtual disk. The physical OS partitions and firmware were left intact.

| Build identity | Value |
| --- | --- |
| Source | [425b14e5688267bc864427ee1b0e981975cbee12](https://github.com/hishmish-md/Nautical/tree/425b14e5688267bc864427ee1b0e981975cbee12) |
| Packages | Nautical 0.1.0-21, Calamares 3.4.3-4 |
| Image | `nautical-0.1.0-desktop-x86_64.iso` • 5,656,147,968 bytes |
| SHA-256 | `d9cc17adf701aa37cc52d06b110f4222a9f6a5acae7d60fd7e32156dee7d25d2` |
| OpenPGP fingerprint | `6B8C60CC7160056619ED750CE2E11BBAD7624097` |

Use the digest to distinguish images sharing this name. Compare the fingerprint against a trusted builder record. Arch and Windows independently checked the ISO signature and digest. The detached signature authenticates the file. The installer requires Secure Boot off.

## What ran on the frozen image

- **Installation.** KVM, UEFI, VirtIO, four virtual CPUs, 8 GiB RAM. A blank 128 GiB disk and a separate populated 96 GiB test disk were visible. Going back at confirmation wrote and discarded zero bytes on both. The offline install completed with LUKS2, Btrfs, US and Arabic input, Asia/Dubai and the Light suggestion. Only the selected disk received writes. The other disk's fingerprint remained unchanged. An offline install requires neither a model nor a network connection.
- **First sign-in.** Both Linux `7.3.9-arch1-1` and LTS `6.18.68-2-lts` unlocked, started Hyprland and accepted sudo. Each passed 27 installed checks and 5 quick diagnostic checks. System and user scopes each had zero failed units. The keyboard check observed Arabic after Alt+Shift and US after switching back. A fresh sudo challenge worked. The earlier physical login rejection was not reproduced and its cause remains unknown. Early unlock and text login use US keys for this pair.
- **Recovery.** The named EFI entry launched the installed GRUB. With blank disposable firmware variables, the ISO detached and no Nautical registration, the disk booted through the fallback path. F1 selected Openbox, sudo worked, and logging out restored the Hyprland default. A separate boot into LTS text recovery accepted console login with the graphical greeter inactive.
- **Snapshots.** The initial snapshot and one created through Recovery with authorization appeared in GRUB. Booting the latter produced an overlay root, read-only boot and EFI mounts, and inactive snapshot maintenance. On return the marker under `/etc` was gone, the one under home persisted and maintenance resumed. Home, caches, logs and models can persist changes. Use a normal boot for all updates and media additions. Legacy optional media does not have a comprehensive snapshot guard.
- **Offline rescue.** The live console opened the encrypted volume read-only. All 17 recovery checks passed. The rescue plan verified both kernel module trees against snapshot 2. The filesystems unmounted and the mapper closed. QEMU recorded 848,559,616 bytes read, zero written and zero discarded on the installed disk. No writable recovery clone was applied.
- **Update and return.** On the installed VM, a full `pacman -Syu` transaction upgraded 15 packages including systemd to 262.3-1. Both initramfs images rebuilt. This transaction did not replace the kernel packages. Snapper generated pre #3 and post #4 and GRUB refreshed automatically. LTS launched snapshot #4 with the expected overlay and read-only boot mounts. Both normal kernels passed all 27 installed checks again on separate reboots. The user's Hyprland file digest did not change.
- **No model.** A separate offline 5 GiB VM installed plain Btrfs. With the ISO detached it reached Hyprland without an unlock prompt. The Nautical entry existed. Firmware selected the generic disk first and the fallback path worked. The installed profile was `none`, no model suggestion existed and inference and daily diagnostics stayed inactive. After Continue without a model, the offline assistant returned 118.74 GiB free in `/var` and 5% used, matching the filesystem. All 27 checks passed with the encryption check replaced by an explicit raw Btrfs check.
- **Full.** A third offline install on a new plain Btrfs disk reached Hyprland with the media removed. Welcome identified Full as selected during setup. `model-profile` contained `none` and `model-suggestion` contained `nautical-full-7b`. The service was stopped, no profiles were installed and daily diagnostics were inactive. The 27 plain-install checks passed. This guest tested selection and first login. The 8 GiB guest above tested actual inference.

### Idle and memory pressure

Each run used the installed desktop, one 1280×800 head, a single metrics watcher, and no active inference, browser or Nautical window. Each series has 60 one-second samples. The Linux series followed a return to normal boot. The LTS guest had networking disconnected.

| Kernel | Median used MiB | Peak used MiB | Busiest 10 s average CPU | Peak total CPU | Peak single core |
| --- | ---: | ---: | ---: | ---: | ---: |
| Linux | 946 | 955.42 | 0.33% | 1.00% | 2.00% |
| LTS | 961 | 966.72 | 0.57% | 1.50% | 2.94% |

Both samples met the idle limits. These series cannot rule out shorter spikes or predict high-refresh physical display overhead. A separate memory-pressure test used Light, three Firefox tabs and a bounded 6,070 MiB allocator. Swap use reached 3,745 MiB. The four model checks passed again with no observed OOM kill or service restart.

### Model and authorization tests

The ISO contains English speech recognition data and no GGUF weights. The tester explicitly started each download. A 309,800,960-byte partial Light file survived cancellation. Resuming produced the catalog digest. The Full file also matched. The public model names, exact revisions and digests are in `model-catalog.toml`. The two actual file hashes are in the signed `models.sha256` record.

| Model | Installed VM, CPU, 4/4 checks | Supplemental WSL CUDA, 4/4 checks |
| --- | ---: | ---: |
| Light 3B | 16.624 s | 1.248 s |
| Full 7B | 19.502 s | 1.675 s |

These are total check times, not throughput or VRAM guarantees. The supplemental test used an isolated RTX 5060 Ti with a CUDA plugin outside the ISO. The image ships the Vulkan backend. One benign free-form Light request returned no action. A shorter rephrasing worked. An accelerated idle-unload test stopped the server and closed the port. The configured threshold was restored to 30 minutes.

- **Access control.** The managed service listened on `127.0.0.1:8787`. Its key file had mode 0600. An unauthenticated list request returned 401, an authenticated one returned 200, and an untrusted-origin POST returned 403. An OPTIONS response returned 200 without an allow-origin header. Firefox blocked the separate origin's model list, plain POST and JSON POST. These probes cover the default managed service.
- **User approval.** Dismissing a proposed CUPS restart left the process unchanged. Approving the reviewed action required confirmation and a successful graphical authorization. The service returned with a new process ID. The offline assistant smoke test passed 45/45 in the LTS VM.

## Package and build checks

- All 295 Rust cases passed, including a separately run offline voice fixture. Linux ran 30 Python suites with 524 cases, including one platform skip. Windows ran the tour and launcher tests. The two platform-specific skips were covered on the other system.
- Checked 13 signed local package archives. After two fakeroot diagnostics, a separate read of all 1,068 archive entries confirmed the recorded digests, owner, mode and links. The live image contains 556 packages and the installed target 858. The inventory covers 158 Rust dependencies. All have license fields. This does not establish redistribution rights.
- The build emitted optional firmware warnings for `aic94xx`, `qed`, `bfa`, `qla1280`, `wd719x`, `qla2xxx` and `xhci_pci_renesas`. The guest upgrade also warned about `qat_6xxx`. Check applicability before relying on those devices.
- The live System Check can show “Model runtime unavailable” under both model profiles while correctly reporting the included Desktop runtime above them. The profile labels look for a legacy separate runtime image. Both optional models ran after installation. This display issue was deferred at the freeze.

## Findings from Preview 16

Rows refer to this ISO unless they explicitly identify earlier Preview 17 evidence. Software results cannot establish device behavior.

| ID | Status | Evidence and remaining work |
| --- | --- | --- |
| BUG-01 | VM pass | SwayNC owned the notification bus. Dunst absent. No failed user units. |
| BUG-02 | Physical test open | Firefox and the NVIDIA VA-API path are packaged. Verify 4K60 decoding, decoder activity and dropped frames on the real driver. Read the sandbox warning below. |
| BUG-03 | VM pass | The account owned writable `hyprland.lua`, `monitors.lua` and `user.lua`. |
| BUG-04 | VM pass | Quick diagnostics reported both user and system failed-unit scopes. |
| BUG-05 | Physical test open | The 620.85.02 policy uses kernel suspend notifiers and VRAM preservation, with legacy hooks disabled. Test display recovery and DRM errors under actual GPU load. |
| BUG-06 | VM pass | `match-mode=fuzzy` replaces the invalid option. Super+Space opened Fuzzel and searching for Kitty launched the terminal. No Fuzzel config errors appeared in the user journal. |
| BUG-07 | VM pass | Actual user-unit presets matched demand-start behavior. Daily diagnostics were off. The warning, cancel, opt-in, opt-out and comparison paths passed on an earlier P17 build. |
| BUG-08 | Removed by request | Neither Docker nor Podman ships. Container controls require a separately installed client. |
| BUG-09 | VM pass | Both pinned downloads completed and matched their SHA-256 digests. A partial Light transfer resumed after cancellation. |
| BUG-10 | VM pass | Imported Light from `/tmp`, deleted the source and started the managed copy on LTS. All four checks passed. Removing the test alias kept both original downloads and their default. |
| BUG-11 | VM pass | The managed server required authentication and the separate browser origin failed to read its responses. The access-control results above cover the managed endpoint. |
| BUG-12 | VM pass | Snapper, snap-pac, grub-btrfs, snapshot boot, transient root, persistent home and normal return exercised. |
| BUG-13 | VM pass, physical test open | Both 60-second measurements passed. The prior physical memory and CPU reports need a dual-display retest. |
| WATCH-01 | Physical test open | WSL CUDA is supplementary. Confirm the shipped Vulkan path uses the intended GPU with both devices active. |
| WATCH-02 | Partial | Inference stayed off at login. Virtual wake, dictation and playback passed on an earlier P17 build. Retest with the actual headset, microphone and routing. |
| WATCH-03 | VM pass | Both server presets disabled. The managed session opened one loopback listener. The standalone daemon stayed inactive. |
| WATCH-04 | Modules paired | Both kernels booted and their NVIDIA module versions and vermagic matched. The VM did not load the physical NVIDIA driver. |
| POLISH-01 | VM pass | Named Nautical entry, matching fallback loader and independent boot with blank firmware settings. Original physical firmware order still needs checking. |
| POLISH-02 | VM pass | 3,962 MiB zram in the guest with zswap disabled. See the pressure check above. |
| POLISH-03 | Physical test open | Earlier P17 tests used scaled 4K plus a simulated portrait display at 60 Hz. Actual refresh rates, hotplug and VRR remain open. |
| POLISH-04 | Image checked | Firefox, Vulkan diagnostics and cube are present on both live and installed systems. Software rendering cannot qualify NVIDIA. |
| POLISH-05 | Retained | X11 greeter and explicit fallback kept. The default graphical session is Hyprland. Greeter VRAM remains unmeasured on hardware. |
| POLISH-06 | Runtime checked | `--no-ui` and explicit cache settings are covered. Native GPU cold-start timing remains open. |
| POLISH-07 | Known warning | The current pinned Light and Full files log a control-token warning for `</s>`. Neither download was rewritten. The export change applies to future weights. |
| POLISH-08 | Partial | Firefox middle-click scrolling moved a tall test page. Test physical hold-to-scroll, middle paste and tab close separately. |

## Before using physical hardware

1. **Isolate the target.** Back up the intended drive and verify recovery access. Disconnect the existing OS drives and backup storage before installation. Match the intended disk by model, capacity and serial at each screen. Disk numbers can change. No physical USB write, USB boot, NVMe install, three-drive coexistence test or firmware change was performed here.
2. **Decide on browser isolation before browsing.** The NVIDIA compatibility default sets `MOZ_DISABLE_RDD_SANDBOX=1` for Gecko. To keep the decoder sandbox, run `mkdir -p ~/.config/nautical && touch ~/.config/nautical/disable-nvidia-vaapi` in the installed account and reboot before starting Firefox. Hardware decoding may be unavailable. See the [NVIDIA VA-API driver notes](https://github.com/elFarto/nvidia-vaapi-driver#firefox).
3. **Repeat physical checks.** Check both kernels, real keyboard and sudo, GPU selection, 4K/160 Hz at 1.5 scale with transform 2, 1080p/165 Hz portrait with transform 3, VRR, Firefox video, Vulkan, idle usage and GPU memory. Verify networking, headset and microphone, USB and display hotplug. Test lock, suspend and resume unloaded and then under VRAM load. Review DRM errors. The VirtIO workaround uses lock and host pause after a prior guest suspend failed. It provides no evidence about real sleep. See the [NVIDIA notifier options](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/620.85.02/kernel-open/nvidia/nv-reg.h#L526-L558).
4. **Check recovery instructions.** Run `sudo snapper -c root list` for privileged snapshot enumeration. The graphical manual checklist's multi-path `findmnt` example is unreliable. Use one mount per call. Do not change packages, drivers or add media from a temporary root. A root snapshot cannot recover the ESP, boot partition or personal files.
5. **Keep this candidate private.** Review corresponding source, notices, third-party vendor and artwork terms before redistribution. Light uses a [research and evaluation base](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/aa8e72537993ba99e69dfaafa59ed015b17504d1/LICENSE). A passing model check does not address licensing or training data rights.

The private signed handoff contains the physical checklist, recovery steps, package review and selected VM evidence. See the [hardware collector](../qa/hardware/README.md) and [qualification tools](../qa/qualification/README.md) in the source tree.
