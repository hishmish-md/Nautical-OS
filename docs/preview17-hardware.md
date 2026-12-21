# Preview 17 Desktop hardware follow-up · 21 December 2026

**Owner verdict — pass with minor notes.** The owner reported no critical, high or medium blockers for Desktop `0.1.0-21` on this machine. This is a summary of the supplied report. The owner used a mix of hands-on checks and configuration inspection across BUG-01–13, WATCH-01–04 and POLISH-01–08. Some cases have VM evidence only. The [signed image and original qualification](preview17.md) remain unchanged. Distribution review remains open.

## Owner-reported physical results

Hardware included a Ryzen 5 9600X, RTX 5060 Ti 16 GB, 32 GB of system RAM and a FireCuda 510 250 GB NVMe. The system ran Linux `7.3.9-arch1-1`, Hyprland `0.57.2-5` and NVIDIA `620.85.02`.

| Gate | Observed on this system |
| --- | --- |
| 0 · Install | Live USB and plain Btrfs install succeeded with all three drives connected. The owner reported Windows and Arch remained untouched. This was a single coexistence test (P17-02). |
| 1 · Boot | Nautical EFI entry active. First sudo challenge succeeded. Zero failed system and user units. Quick diagnostics 5/5. Hardware check 20 passed, zero warnings or failures, five skips. 8 GiB zram active. |
| 2 · Resources | About 2.0 GiB idle without Firefox or inference. 3.2–3.4 GiB with Firefox, Gemini and YouTube. Reported 0.7% CPU and 46 °C, with no observed spikes. No timed sample series was provided. |
| 3 · Desktop | 4K at 160 Hz with scale 1.5 and transform 2, plus portrait 1080p at about 165 Hz with transform 3. VRR, Super+C, launcher, notifications, lock, US/Arabic switching, middle-click scrolling and writable Hyprland files passed. |
| 4 · Hardware | Vulkan selected the RTX as GPU 0. Wayland cube, Firefox 4K60 NVIDIA decode, audio, microphone, mixer, Wi-Fi, Bluetooth, USB mount and eject, clipboard, sharing and terminal screenshot passed. The original browser sandbox caveat still applies. |
| 5 · Assistant | Both downloads completed. Full 7B passed 4/4 in about 1.4 s at 7.2 GiB VRAM. Light 3B passed 4/4 in about 785 ms at 4.6 GiB. One loopback listener on port 8787. Ask, voice and speech output worked. Authentication and cross-origin checks have separate VM evidence. |
| 6 · Suspend and update | Suspend and resume succeeded. A 16-package upgrade rebuilt both initramfs images. Snapper created pre #2 and post #3, GRUB refreshed automatically and user config persisted. Inspection found matching LTS NVIDIA modules. |

## Open physical checks

- **P17-01, low priority.** The first screenshot key press showed no apparent result. The terminal command `nautical-screenshot screen` later worked. The original cause is unknown. On the installed image, **Print** starts a selection and **Shift+Print** captures the whole desktop. Check for the saved file and paste it into an image editor after dragging on each display.
- Physical LTS and GRUB snapshot boots were skipped. A normal reboot after the upgrade and resume under sustained VRAM load were not confirmed. The original VM record covers both kernels and snapshot boot.
- This P17 hardware run did not cover LUKS2 or drive removal and reconnection. The encrypted install was exercised in a VM. No reinstall is needed to try the shortcut.
- A third-party temporary GGUF import and the 30-minute idle unload wait were deferred. The installed machine lacked the optional `checks/` collection scripts. The prior VM import used the catalog Light model. The previous pinned-model token warning remains documented.

## Super+Shift+S after the image freeze

[Change 12b7d07](https://github.com/hishmish-md/Nautical/commit/12b7d07c162999a82a4a922756c54bb695d27abc) adds a second way to select a region in Hyprland. The signed ISO predates this change. See the [existing-account instructions](../desktop/README.md#snip-a-region-in-hyprland) to enable it without reinstalling.

In a separate, offline P17 VM, the original Print, Shift+Print and Super+Print actions saved a region, the desktop and the focused window. The new shortcut worked with the per-user override after reload and a new login, and separately with the updated default configuration alone. The selected 481 × 271 PNG matched the clipboard byte for byte. A notification appeared. Escape preserved both the file count and clipboard, and Super+S opened the sidebar. Region capture also worked with the Arabic layout active. The 53 desktop, 21 handbook and 8 portable tests passed. Physical testing of the new shortcut remains open.
