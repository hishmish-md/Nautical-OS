# Try Nautical on a dedicated third SSD

**Keep the Windows and Arch disks physically disconnected throughout installation and hardware testing.** Use the new SSD alone. If you cannot isolate the existing drives, stay with the [disposable VM](try.md). A disk filter reduces mistakes but cannot guarantee that another connected operating system, firmware or desktop will leave a disk untouched.

This guide covers a fresh [Preview 17 Desktop](preview17.md) installation. The reference hardware is a Ryzen 5 9600X, 32 GiB RAM and an RTX 5060 Ti with 16 GiB VRAM. Physical compatibility is unverified. You can [compare saved hardware reports](../qa/qualification/README.md) from several boot sessions offline.

## Before opening the installer

1. Back up important files independently and verify that you can read the backup. Keep recovery media and any BitLocker recovery key accessible away from the PC. Record the existing UEFI boot order and settings privately. Confirm Windows and Arch start from the firmware menu in their original configuration. They may share an EFI partition, so keep their original pair together.
2. [Verify the builder fingerprint, detached ISO signature and SHA-256](try.md#verify-the-media). Select the intended **Desktop** build by digest. Multiple previews share the filename. Write the verified image to an expendable USB with an image writer and verify the copy. Confirm the USB identity before writing it. A package update image cannot boot.
3. Shut down fully, remove power and disconnect both existing drives and backup storage. Fit the dedicated SSD whose contents you are prepared to erase. Start with one monitor connected to the GPU you want to test, a wired keyboard and no network cable. Leave Wi-Fi disconnected.
4. Use the one-time firmware menu to boot the USB in **64-bit UEFI** mode. This build requires Secure Boot off. If that conflicts with an existing system's policy or recovery requirements, stop. Avoid changing storage-controller modes, clearing firmware keys or deleting boot entries.
5. Choose **Nautical live and install**. If the screen stays blank, try **Nautical live and install (basic graphics)**. The live X11/Openbox desktop uses a separate graphics stack. A working installer says little about the installed NVIDIA driver.

In a live terminal, check the disk list and boot report locally.

```sh
lsblk -o NAME,MODEL,SERIAL,SIZE,TYPE,TRAN,FSTYPE,MOUNTPOINTS
ls -l /dev/disk/by-id/
nautical-hardware-check --no-gpu-query
```

Expect the USB, live-image devices and **one** internal SSD. Compare its model, physical serial and disk ID with the installer. Check the PCI address and partition layout as well. Stop on ambiguity. The [installer](../installer/README.md#disk-and-boot-boundaries) excludes live, removable, read-only and active drives. **An unmounted Windows, Arch or data disk can still appear and be erased.** There is no need to wipe a formatted drive before setup.

## Install and prove independence

Choose **Install Nautical**, then region and keyboard. For Dubai time with English formats, select **Asia/Dubai** and use the lower **Change…** on **Location** to select `en_US.UTF-8` or `en_GB.UTF-8`. Test harmless characters. With a paired layout such as US and Arabic, early disk unlock and the text console use US. Switch to US before setting passwords.

Standard Preview 17 Desktop needs **35 GiB** for any choice. **No model** is the default. **Light** or **Full** saves a suggestion in Welcome for an optional download after login. Allow extra space for models, snapshots and personal data. The **80 GiB** bundled-model minimum applies to [Preview 14 Complete](release.md).

Select **Erase disk** only after matching the new SSD in the summary. This destroys its entire contents. Expect a new GPT with a 512 MiB FAT EFI partition, a 2 GiB ext4 `/boot` and the remaining space for Btrfs. Optional LUKS2 protects Btrfs, including home and model data. EFI and boot remain readable. Keep the passphrase separately. The initramfs requests it after the GRUB selection, before the account login.

Keep the USB attached until installation completes. Power off, remove the USB and leave both original disks disconnected.

| Independent check | What to verify |
| --- | --- |
| SSD alone | Choose **Nautical** or the SSD's UEFI entry from the one-time menu. GRUB uses `--no-nvram` and disables OS discovery. The installer separately tries to append Nautical after existing firmware entries. A named entry may be absent. |
| EFI paths | The disk fallback is `EFI/BOOT/BOOTX64.EFI`. If firmware offers **Boot from file**, launch it and `EFI/Nautical/grubx64.efi` separately on this SSD. Each should reach GRUB. Record unavailable file selection as skipped. Avoid registering a new boot entry. |
| Current kernel | Choose **Nautical Linux**, unlock if prompted and sign in at SDDM. Expect `linux` from the kernel check below. |
| LTS kernel | Reboot, explicitly choose **Nautical Linux LTS**, repeat unlock and graphical checks. Expect `linux-lts` and a different release. |
| Text recovery | Choose **Nautical Linux LTS - Text recovery**. Unlock if needed and sign in with your ordinary account at the console. This uses `nomodeset` and skips graphical login. Reboot normally afterward. |

On each graphical boot, open a terminal with **Super + Enter** and run these checks as your user.

```sh
uname -r
cat "/usr/lib/modules/$(uname -r)/pkgbase"
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS
pacman -Q linux linux-lts nvidia-open nvidia-open-lts
swapon --show
systemctl --failed --no-pager
systemctl --user --failed --no-pager
nautical-hardware-check
```

Confirm `/boot/efi`, `/boot` and the Btrfs mounts all trace to this SSD, through a crypt mapping when encrypted. Expect compressed swap on `/dev/zram0`, sized to half of RAM up to 8 GiB. Review warnings and skips. To save results, run `nautical-hardware-check --json > "hardware-$(uname -r).json"` in a new folder for each trial. Keep identifiers, passphrases and raw logs private.

Check login and `sudo -v` with your account password. If it fails, pause before retrying. In Hyprland check the active keymap with `hyprctl devices`, confirm `wheel` membership with `groups` and review recent authentication failures with `faillock`.

## Graphics, services and power

- **Desktop.** SDDM uses an X11 greeter with Hyprland on Wayland selected first. The initial theme is Twilight. Press **F1** at login to cycle to **Nautical Fallback (Openbox X11)** if Hyprland returns to the greeter. If the greeter never appears, use text recovery and inspect `systemctl status sddm` locally.
- **GPU.** Check driver binding, module versions, available VRAM and actual display output on both kernels. A successful NVIDIA query alone cannot establish which GPU renders the desktop. Test one display first, then native refresh rates, additional monitors, local video, PipeWire audio and screen-sharing consent. Follow the [hardware checklist](../qa/hardware/README.md) before testing [optional local GGUF inference](try.md#local-ai). Confirm the reported provider and stop the model afterward.
- **Browser isolation.** The NVIDIA video-decoding defaults set `MOZ_DISABLE_RDD_SANDBOX=1`, disabling Gecko’s remote data decoder sandbox. To keep that isolation, create the opt-out file as your user and restart the system before browsing. Hardware video decoding may then be unavailable.

  ```sh
  config="${XDG_CONFIG_HOME:-$HOME/.config}/nautical"
  mkdir -p "$config" && touch "$config/disable-nvidia-vaapi"
  ```

- **Network and services.** NetworkManager is enabled in both environments. Ethernet can connect automatically. The installed system also enables Bluetooth, time synchronization, periodic trim and Snapper cleanup. Daily diagnosis needs opt-in. Docker and Podman are optional installations. Review `nautical-host --text` and `systemctl is-enabled sshd ufw nftables` before connecting.
- **Idle policy.** Hyprland requests locking after five minutes and display sleep after five and a half. Its supplied idle policy leaves the system running for long jobs. Openbox starts xss-lock with i3lock. Other policies can affect sleep. Verify that each session requires authentication on the exact hardware before relying on the lock.
- **NVIDIA 620 power settings.** The current defaults request `NVreg_UseKernelSuspendNotifiers=1`, `NVreg_PreserveVideoMemoryAllocations=1` and `NVreg_TemporaryFilePath=/var/tmp`. The legacy NVIDIA sleep services are disabled by design. Check `grep -E 'PreserveVideoMemoryAllocations|TemporaryFilePath|KernelSuspendNotifiers' /proc/driver/nvidia/params` and free space with `df -h /var/tmp`. Allow room for the driver's video memory backup.
- **Resume.** Save work, stop inference and services that must remain available, then verify **Super + L** really requires authentication. Only on an attended installed system, test suspend and resume twice. Require authentication after each wake and recheck displays, GPU, audio and input. Stop on any failure. This installer sets up no disk swap or hibernation path.

## Recovery, updates and returning to the original systems

GRUB snapshot boots use a temporary system root. Changes to home, cache, logs and the model store can persist. A snapshot from before a kernel upgrade may lack the modules for the kernels on the separate `/boot`. Keep independent backups of personal data, boot and EFI files.

If both kernels fail, boot the verified USB's **Nautical offline rescue (local root console)** entry. Keep the other disks disconnected. Start with the [read-only recovery check](../installer/diagnostics/README.md). The [snapshot clone procedure](../installer/rescue/README.md) uses virtual device examples. Never copy those device names onto hardware.

For a compatible later release, boot the installed system normally. Run `nautical-update status`, then `nautical-update preview --media /mnt/release` with the actual read-only ISO mount. The signer and installed package set must match. Review the [offline update procedure](../installer/updates/README.md) before applying. This updates existing project packages. Arch, kernels and NVIDIA drivers keep their normal full-system update workflow. Repeat both kernel checks afterward.

**To roll back the hardware trial**, shut down, remove power, disconnect the Nautical SSD and USB, restore the original drives to their original connections and restore recorded firmware settings. Verify Windows and Arch separately through their original boot choices. Stop if either fails or asks for unexpected recovery. Keep the Nautical SSD isolated while investigating. Permanent three-drive coexistence is a separate, unqualified test.

## Earlier previews only

See [Preview 17 qualification](preview17.md) for the current candidate. The historical checks below used different builds and installer rules.

| Build | Observed in isolated QEMU |
| --- | --- |
| `0.1.0-3` · `75c2f16` | A clean LUKS2 installation unlocked and booted current Linux 7.3.8 and LTS 6.18.68-1-lts text recovery with no failed services. |
| `0.1.0-4` · `f4af552` | Installation and boot with a second 96 GiB [synthetic EFI disk](../qa/witness/README.md) recorded zero writes and discards to it. Its fingerprint matched and its independent EFI marker booted before and after. The fixture contains no Windows installation. |

These results apply to those builds. The review of `b30de67` did not establish a signed upgrade, physical Windows or Arch coexistence, firmware behavior, NVIDIA acceleration, monitor handling, CUDA performance or successful suspend and resume.
