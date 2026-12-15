# Try Nautical on a dedicated third SSD

**Keep the Windows and Arch disks physically disconnected throughout installation and hardware testing.** Use the new SSD alone. If you cannot isolate the existing drives, stay with the [disposable VM](try.md). A disk filter reduces mistakes but cannot guarantee that another connected operating system, firmware or desktop will leave a disk untouched.

This guide covers the private Nautical 0.1.0 preview. The reference hardware is a Ryzen 5 9600X, 32 GiB RAM and an RTX 5060 Ti with 16 GiB VRAM. Physical compatibility is unverified. You can [compare saved hardware reports](../qa/qualification/README.md) from several boot sessions without connecting the test system to a network.

## Before opening the installer

1. Back up important files independently and verify that you can read the backup. Keep recovery media and any BitLocker recovery key accessible away from the PC. Record the existing UEFI boot order and settings privately. Confirm Windows and Arch start from the firmware menu in their original configuration. They may share an EFI partition, so keep their original pair together.
2. [Verify the builder fingerprint, detached ISO signature and SHA-256](try.md#verify-the-media). Use **Desktop** or **Complete**. Write the verified image to an expendable USB with an image writer and verify the copy. Confirm the USB identity before writing it. Preview cannot install.
3. Shut down fully, remove power and disconnect both existing drives and backup storage. Fit a deliberately empty internal SSD. Start with one monitor connected to the GPU you want to test, a wired keyboard and no network cable. Leave Wi-Fi disconnected.
4. Use the one-time firmware menu to boot the USB in **64-bit UEFI** mode. This build requires Secure Boot off. If that conflicts with an existing system's policy or recovery requirements, stop. Avoid changing storage-controller modes, clearing firmware keys or deleting boot entries.
5. Choose **Nautical live and install**. If the screen stays blank, try **Nautical live and install (basic graphics)**. The live X11/Openbox desktop uses a separate graphics stack. A working installer says little about the installed NVIDIA driver.

In a live terminal, check the disk list and boot report locally.

```sh
lsblk -o NAME,MODEL,SIZE,TYPE,TRAN,FSTYPE,MOUNTPOINTS
nautical-hardware-check --no-gpu-query
```

Expect the USB, live-image devices and **one** internal SSD. Match its model and capacity to the intended target. Stop on ambiguity. The [guarded installer](../installer/README.md#disk-and-boot-boundaries) rejects partition tables, signatures, active volumes and nonzero first or last MiB. Data could still exist in the middle. Never erase an unfamiliar disk to make it appear.

## Install and prove independence

Choose **Install Nautical**, then region and keyboard. Test the selected layout with harmless characters. **No model** needs at least 35 GiB and is a useful first trial. **Light** or **Full** need Complete media and at least 80 GiB. Allow more room for snapshots, games, containers and projects.

Select **Erase disk** only after matching the new SSD in the summary. This destroys its entire contents. Expect a new GPT with a 512 MiB FAT EFI partition, a 2 GiB ext4 `/boot` and the remaining space for Btrfs. Optional LUKS2 protects Btrfs, including home and model data. EFI and boot remain readable. Keep the passphrase separately. The initramfs requests it after the GRUB selection, before the account login.

Keep the USB attached until installation completes. Power off, remove the USB and leave both original disks disconnected.

| Independent check | What to verify |
| --- | --- |
| SSD alone | Choose the SSD's UEFI entry from the one-time menu. GRUB uses `--no-nvram` and disables OS discovery. A permanent Nautical boot entry may be absent. |
| EFI paths | The disk fallback is `EFI/BOOT/BOOTX64.EFI`. If firmware offers **Boot from file**, launch it and `EFI/Nautical/grubx64.efi` separately on this SSD. Each should reach GRUB. Record unavailable file selection as skipped. Avoid registering a new boot entry. |
| Current kernel | Choose **Nautical Linux**, unlock if prompted and sign in at SDDM. Expect `linux` from the kernel check below. |
| LTS kernel | Reboot, explicitly choose **Nautical Linux LTS**, repeat unlock and graphical checks. Expect `linux-lts` and a different release. |
| Text recovery | Choose **Nautical Linux LTS - Text recovery**. Unlock if needed and sign in with your ordinary account at the console. This uses `nomodeset` and skips graphical login. Reboot normally afterward. |

On each graphical boot, open a terminal with **Super + Enter** and run these checks as your user.

```sh
uname -r
cat "/usr/lib/modules/$(uname -r)/pkgbase"
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS
systemctl --failed --no-pager
nautical-hardware-check
```

Confirm `/boot/efi`, `/boot` and the Btrfs mounts all trace to this SSD, through a crypt mapping when encrypted. Save separate reports with `nautical-hardware-check --json` if desired. Review warnings and skips. Keep identifiers, passphrases and raw logs private.

## Graphics, services and power

- **Desktop.** SDDM uses an X11 greeter. Physical machines normally start with Hyprland on Wayland selected. Press **F1** at login to cycle to **Nautical Fallback (Openbox X11)** if Hyprland returns to the greeter. If the greeter never appears, use text recovery and inspect `systemctl status sddm` locally.
- **GPU.** The target includes `nvidia-open`, `nvidia-open-lts` and `nvidia-utils`, with DRM modesetting and framebuffer support requested. Check driver binding, module versions, available VRAM and actual display output on both kernels. An active integrated GPU or a successful NVIDIA query alone cannot establish which GPU renders the desktop. Test one display first, then native refresh rates, additional monitors, local video, PipeWire audio and screen-sharing consent. Follow the [hardware checklist](../qa/hardware/README.md) before trying CUDA inference. Confirm the reported provider and stop the model after testing.
- **Network.** NetworkManager is enabled on the live desktop and installed system. Ethernet can connect automatically. Installed defaults also enable Bluetooth, time synchronization, periodic trim and Snapper cleanup. Review `nautical-host --text` and `systemctl is-enabled sshd docker ufw nftables` before connecting. Installed packages alone establish neither a running server nor an active firewall.
- **Power at this pin.** Hyprland's idle policy requests locking at five minutes, display sleep at five and a half, and system suspend at twenty. Keep long jobs attended. For hosting, review the last listener in `~/.config/hypr/hypridle.conf` before leaving a session idle. Openbox screen blanking does not establish a lock. Avoid unattended suspend. A later candidate is planned to remove idle suspend and guard Openbox sleep with a locker. Verify those changes on the exact image used.
- **Resume.** Save work, stop inference and services that must remain available, then verify **Super + L** really requires authentication. Only on an attended installed system, test suspend and resume twice. Require authentication after each wake and recheck displays, GPU, audio and input. Stop on any failure. No swap partition or hibernation path is configured by this installer.

## Recovery, updates and returning to the original systems

If both kernels fail, boot the verified USB's **Nautical offline rescue (local root console)** entry. Keep the other disks disconnected. Start with the [read-only recovery check](../installer/diagnostics/README.md). The [snapshot clone procedure](../installer/rescue/README.md) uses virtual device examples. Never copy those device names onto hardware. Snapper's root snapshots exclude the separate boot filesystems, home, cache, logs, Docker data and model store. Keep independent backups.

For a later signed release of the same profile, start with `nautical-update status` and `nautical-update preview --media /mnt/release`, substituting the actual read-only ISO mount. Review the [offline update procedure](../installer/updates/README.md) before applying. This updates existing project packages. Arch, kernels and NVIDIA drivers keep their normal full-system update workflow. Repeat both kernel checks afterward.

**To roll back the hardware trial**, shut down, remove power, disconnect the Nautical SSD and USB, restore the original drives to their original connections and restore recorded firmware settings. Verify Windows and Arch separately through their original boot choices. Stop if either fails or asks for unexpected recovery. Keep the Nautical SSD isolated while investigating. Permanent three-drive coexistence is a separate, unqualified test.

## Evidence available for this guide

| Build | Observed in isolated QEMU |
| --- | --- |
| `0.1.0-3` · `75c2f16` | A clean LUKS2 installation unlocked and booted current Linux 7.3.8 and LTS 6.18.68-1-lts text recovery with no failed services. |
| `0.1.0-4` · `f4af552` | Installation and boot with a second 96 GiB [synthetic EFI disk](../qa/witness/README.md) recorded zero writes and discards to it. Its fingerprint matched and its independent EFI marker booted before and after. The fixture contains no Windows installation. |

These results apply to those builds. The review of `b30de67` did not establish a signed upgrade, physical Windows or Arch coexistence, firmware behavior, NVIDIA acceleration, monitor handling, CUDA performance or successful suspend and resume.
