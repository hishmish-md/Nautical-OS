# Try Nautical offline

Start with [Preview 17 Desktop](preview17.md) in an x86-64 UEFI virtual machine. The [Linux workflow](#verify-the-media) uses a fresh virtual disk with no network adapter, hardware passthrough or shared clipboard. You can install and try the desktop, diagnostics and local manuals offline. Preview 17 contains no LLM weights.

## On the prepared Windows PC (legacy Preview 14 launchers)

In File Explorer, open **Launch Nautical** beside the verified private release folder. The [launch menu](../tools/launcher/README.md) provides all four modes. The individual files below work directly on the prepared PC. Close one session before starting another.

| Goal | Launcher | What persists |
| --- | --- | --- |
| Try the installed desktop | **Try Nautical.cmd** | Sign in with the account shown in the launch window. Changes disappear on exit. |
| Walk through a fresh install | **Open Installer.cmd** | The Complete ISO gets a temporary 128 GiB disk. Closing or rebooting discards the installation. |
| Keep desktop work | **Details/Workspace/Practice Nautical.cmd** | Check the displayed free space requirement in WSL and Windows. Confirm creation of a separate installed copy. Use the initial account in **VM login.txt**. |
| Run Light or Full locally | **Details/Workspace/GPU Console.cmd** | A temporary NVIDIA session in WSL. Use `/quit` to release the GPU. |

The practice copy starts from the prepared desktop. To boot your own fresh installation afterward, follow the Linux workflow below. Keep test credentials private. Use **Power Off** in the guest and wait for the window to close before launching another session.

The prepared installer may display **UEFI (Secure Boot unknown)** in its virtual firmware. This message means the live system could not read the setting. If a physical trial reports an unknown state, check firmware independently before continuing. Review the [hardware precautions](hardware.md).

## Verify the media

On Linux, first obtain the builder's signing fingerprint and the intended image digest from an independent trusted record. Preview builds can share a filename. Use a separate folder for each build. Replace `/path/to/release` with the absolute path of the folder containing the ISO, its `.sig` and `.sha256` files and the binary public keyring `nautical.gpg`. The commands below select **Desktop**. Only for the [legacy Preview 14 pair](release.md), change `desktop` to `complete` to try bundled models.

Run these commands in Bash. Keep the same shell for the later VM steps.

```bash
release="/path/to/release"
iso=nautical-0.1.0-desktop-x86_64.iso
gpg --show-keys --fingerprint "$release/nautical.gpg"
```

Compare the full key fingerprint with your independent record. Stop on a mismatch or an unexpected key. Next, verify the actual ISO signer and checksum without creating files in the signed folder.

```bash
(
  cd -- "$release" &&
  gpgv --status-fd 1 --keyring "$PWD/nautical.gpg" --weak-digest SHA1 -- "$iso.sig" "$iso" &&
  sha256sum --check --strict -- "$iso.sha256" &&
  cat -- "$iso.sha256"
)
```

Require exactly one `[GNUPG:] VALIDSIG` line. Its first field after `VALIDSIG` is the actual signing fingerprint. Compare all 40 hexadecimal characters with the trusted record. Require the selected ISO filename followed by `OK` from the checksum check. Compare the printed digest with your intended build. Stop on any error, missing result or mismatch.

## Open a test machine

Use a Linux workstation with KVM access, Python, QEMU, the GTK viewer and OVMF. The helper expects Arch's `/usr/share/edk2/x64/OVMF_CODE.4m.fd` and `/usr/share/edk2/x64/OVMF_VARS.4m.fd`. See [the package list](../config/packages/build-deps.txt).

Run the helper as a regular user from the repository or extracted source tree containing `qa/guest.py`. Replace the paths below. The trial directory must be new. Use a short path without commas. Allow space for installation, snapshots and model files as the sparse 128 GiB disk grows.

```bash
trial="/path/to/new-nautical-trial"
cd -- "/path/to/extracted-source" &&
  python qa/guest.py "$trial" init &&
  python qa/guest.py "$trial" boot --iso "$release/$iso" --graphics virtio --window --ram 6144
```

The guest exits on reboot. Start it again without the ISO after installing. Use 8192 to 12288 MiB RAM for CPU model tests if the host has enough memory.

```bash
python qa/guest.py "$trial" boot --graphics virtio --window --ram 8192
```

Use `--temporary` for a throwaway session after installation. All guest disk and firmware changes in that session disappear on exit. Leave the flag off for any installation or test you want to keep. Optional `--speakers` adds a playback device through PulseAudio. It exposes no microphone. The launcher never maps your GPU to the guest. To check disk I/O from another terminal, run `python qa/guest.py "$trial" io`.

## Install

![Nautical live desktop and installer launcher](images/live.png)

1. Boot the verified image with Secure Boot off. Choose **Nautical live and install** or the **basic graphics** entry for display problems. The live desktop signs in automatically. **System Check** shows visible devices. The installer separately checks eligible targets.
2. Choose **Install Nautical**. This opens the privileged installer without a password. On **Location**, keep **Asia/Dubai** for Dubai time. English menus can still have Arabic date and number formats. To use English formats, click the **lower Change…** beside numbers and dates, choose `en_US.UTF-8` or `en_GB.UTF-8` and press **OK**. Test the keyboard layout before entering secrets.
3. On **Local AI**, leave **No model** selected or choose **Light** or **Full**. All three options on standard Preview 17 Desktop need at least 35 GiB. Light and Full save a download suggestion for Welcome. Skip the download in this offline VM.
4. Match the new 128 GiB virtual disk, serial `NAUTICAL-SCRATCH-01`, before choosing **Erase disk**. This removes all partitions on the target. Existing installations can appear in the list. Cancel if unsure and read the [hardware guide](hardware.md) before considering a physical trial.
5. Optional LUKS2 encryption covers the system, home and application data. EFI and boot stay readable. Keep the unlock passphrase separately. After each GRUB selection, enter it before signing in. When the installer pairs US with another layout, early unlock and console login use US. Switch back to US before setting passwords and test with harmless text.
6. Choose your own login name, avoiding `root` and `live`. Use a strong password of at least 10 characters. This account password is for login and sudo. The installed system disables root login and automatic login.
7. Review the disk summary, then confirm. Verification of the selected files can take time. Leave the ISO attached until setup finishes. Power off and start the installed virtual disk without the ISO using the boot command above.

### If setup cannot proceed

Confirm UEFI mode and check that the intended virtual disk is writable, internal and unmounted. An unmounted formatted disk can be selected in Preview 17. If the selected disk changed during setup, close the installer and review the disk list again.

**If setup stops after confirmation**, the selected disk may already be partially written. Check it before retrying. For another VM trial, keep the existing directory for inspection and choose a new one. Never clear signatures on an unfamiliar disk to make it appear.

### Boot the installed drive

![Installed Nautical GRUB menu with current and LTS kernels and text recovery](images/grub.png)

Preview 17 installs a fallback EFI loader and tries to append **Nautical** after existing firmware boot entries. Use the one-time firmware menu if needed. Start with **Nautical Linux**. The **Nautical Linux LTS** entry starts the alternate kernel with graphical login.

## First login

In SDDM, press **F1** to cycle sessions, **F2** to switch accounts and **Enter** to sign in. Choose **Hyprland** for the main desktop, or **Nautical Fallback (Openbox X11)** for virtual graphics compatibility. Each sign-in starts with Hyprland selected, including in a VM. Choosing Openbox applies to the current login only.

Preview 17 starts in Twilight. **Super + T** switches to Light. **Super + ,** opens Settings, where **Appearance** offers an optional schedule. **Super + /** shows the active session's shortcuts. **Super + C** closes the focused Hyprland window. If the host intercepts a shortcut, use the panel or desktop menu.

To take a break in a VirtIO graphics VM, lock with **Super + L**, verify the lock screen and pause the VM from the host. Guest suspend can lose the display.

Run `nautical diagnose --quick` for a local health report. Daily diagnosis is opt-in. Open **Nautical Handbook** from the launcher, or run `nautical-handbook` for an offline guide. The [hardware checker](../qa/hardware/README.md) separates detected components from features that need a physical test.

### Local AI

Run `nautical-model list` to see what is available. Without weights, try `nautical guide pacman-database` or open **Documentation → Quick reference**. The guest helper has no network access, so skip online downloads in this VM.

**Preview 17 on a connected installation** offers Light 3B (3.06 GiB) or Full 7B (5.82 GiB) in Welcome or Models. Review the model license before choosing **Download**. Once the transfer finishes, start it separately. The following example uses the downloaded Light GGUF on CPU. Substitute `nautical-full-7b` for Full. Omit `--cpu` to allow GPU acceleration on compatible hardware.

```sh
nautical-model start custom --name nautical-light-3b --cpu
nautical-model status
```

Repeat `nautical-model status` until you see `state: running` and `health: ready`. A model may still be loading when the start command returns.

```sh
nautical-model check
nautical ask -- "What is a Linux process group? Give a short example."
```

When finished, use `nautical-model stop` to release resources. See [custom models](../runtime/docs/CLI.md) and [assistant settings](../assistant/README.md).

**Legacy Preview 14 Complete** can install Light or Full from media on a drive of at least 80 GiB. With a bundled profile installed, use `nautical-model start light --cpu` for Light in a VM. On a supported NVIDIA system use `nautical-model start light` or `nautical-model start full`. Wait for healthy status before checking either model.

### Attach verified media after installation

Use the Linux helper with a persistent installed guest. For legacy Preview 14 model additions, verify the original Complete image. For updates, verify a later compatible release with the same signing key and installed component set. Use the ordinary installed kernel or LTS entry. Set `release` and `iso` to the image you just verified. With the VM off, boot the installed disk first.

```bash
python qa/guest.py "$trial" boot --installed-first --iso "$release/$iso" --graphics virtio --window --ram 8192
```

In the guest, check `lsblk -o PATH,TYPE,SIZE,FSTYPE,RO,MOUNTPOINTS`. Use the existing read-only ISO9660 mount if shown. Otherwise, **only for this VM**, if the verified disc is the sole optical device at `/dev/sr0`, use a new mount directory.

```sh
sudo mkdir /mnt/release &&
  sudo mount -t iso9660 -o ro,nosuid,nodev,noexec /dev/sr0 /mnt/release
```

Use the actual mount root containing `nautical/`. Keep it mounted until finished.

- For [legacy Complete model additions or removal](../installer/addons/README.md), begin with `nautical-media list --media /mnt/release`. Model files and the GPU runtime are separate additions.
- For [signed project updates](../installer/updates/README.md), start with `nautical-update preview --media /mnt/release`. Only installed Nautical packages can advance. Arch packages, kernels, model files and the GPU runtime use separate workflows. Apply requires a terminal, sudo and the displayed confirmation. Review the pacman prompt before approving.

If you mounted the disc manually, run `sudo umount /mnt/release` after closing every file on it. Power off before restarting the VM without the ISO.

### Recovery

Try **Nautical Linux LTS** or **Nautical Linux LTS - Text recovery** from GRUB. Text recovery uses your normal account. If neither kernel boots, shut down the guest and substitute `--media-first` for `--installed-first` in the command above. Choose **Nautical offline rescue (local root console)**. With only the installed 128 GiB test disk and ISO attached, run `nautical-rescue guide | less` before unlocking or mounting anything.

Follow the [read-only checks and optional one-boot clone procedure](../installer/rescue/README.md). Never copy these VM disk names onto physical hardware. A root snapshot excludes home, boot, EFI, logs, cache and the separate model store. Keep a [separate backup](../recovery/README.md) of files you need.

**GRUB snapshot boots and QEMU temporary mode behave differently.** In the Preview 17 GRUB snapshots submenu, the system root is temporary. Changes under `/home` can persist. An older snapshot may lack modules matching the kernels in `/boot`. Return to a normal installed boot before updating. With the guest helper’s `--temporary` option, the entire VM disk and firmware session are discarded on exit.
