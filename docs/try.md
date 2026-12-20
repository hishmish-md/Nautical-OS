# Try Nautical offline

Nautical boots on x86-64 UEFI. Start with a virtual machine. The project helper creates a fresh virtual disk with no network adapter, hardware passthrough or shared clipboard.

## On the prepared Windows PC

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

On Linux, first obtain the builder's signing fingerprint from a separate trusted record. Replace `/path/to/release` with the absolute path of the folder containing the ISO, its `.sig` and `.sha256` files and the supplied binary public keyring `nautical.gpg`. Change `desktop` to `complete` for the image with bundled models.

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
  sha256sum --check --strict -- "$iso.sha256"
)
```

Require exactly one `[GNUPG:] VALIDSIG` line. Its first field after `VALIDSIG` is the actual signing fingerprint. Compare all 40 hexadecimal characters with the trusted record. Require the selected ISO filename followed by `OK` from the checksum check. Stop on any error, missing result or mismatch.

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
3. On **Local AI**, **No model** is the default and needs at least 35 GiB of disk capacity. Complete can also offer **Light** or **Full** with an eligible 80 GiB or larger disk. Only the selected model is copied.
4. Match the new 128 GiB virtual disk before choosing **Erase disk**. It replaces the entire target. Cancel on any uncertainty. The installer rejects partitioned disks, detected signatures, active volumes and data at either end. A disk can still contain data in the middle. For physical trials [disconnect existing drives first](hardware.md).
5. Optional LUKS2 encryption covers the system, home and application data. EFI and boot stay readable. Keep the unlock passphrase separately. After each GRUB selection, enter it before signing in.
6. Choose your own login name, avoiding `root` and `live`. Use a strong password of at least 10 characters. This account password is for login and sudo. The installed system disables root login and automatic login.
7. Review the disk summary, then confirm. Verification of the selected files can take time. Leave the ISO attached until setup finishes. Power off and start the installed virtual disk without the ISO using the boot command above.

### If setup cannot proceed

The installer requires an empty target. An existing Nautical installation also counts as occupied. For a new trial, create another guest in a fresh directory. Leave the existing disk intact.

![The installer declines to start with two occupied virtual disks](images/occupied.png)

**If setup stops after confirmation**, the selected disk may already be partially written. Check it before retrying. For another VM trial, keep the existing directory for inspection and choose a new one. Never clear signatures on an unfamiliar disk to make it appear.

### Boot the installed drive

![Installed Nautical GRUB menu with current and LTS kernels and text recovery](images/grub.png)

## First login

In SDDM, press **F1** to cycle sessions, **F2** to switch accounts and **Enter** to sign in. Choose **Hyprland** for the main desktop, or **Nautical Fallback (Openbox X11)** for virtual graphics compatibility. New installations select Hyprland first, including in a VM. Later sign-ins remember your choice.

The installed desktop starts in Twilight (Deep Space Minimal). **Super + T** switches to Light. **Super + ,** opens Settings, where **Appearance** offers an optional schedule. **Super + /** shows the active session's shortcuts. If Windows intercepts a shortcut, use the panel or desktop menu.

Run `nautical diagnose --quick` for a deterministic health report. Open **Nautical Handbook** from the launcher, or run `nautical-handbook` for an offline guide. The [hardware checker](../qa/hardware/README.md) separates detected components from features that need a physical test.

### Local AI

Run `nautical-model list` before selecting a profile. The selection during installation makes files available. It leaves the model stopped. In a VM with Light installed, use the following sequence.

```sh
nautical-model start light --cpu
nautical-model status
```

Repeat `nautical-model status` until you see `state: running` and `health: ready`. A model may still be loading when the start command returns.

```sh
nautical-model check
nautical ask -- "What is a Linux process group? Give a short example."
```

When finished, use `nautical-model stop` to release resources. The quick reference also works with the server stopped. Try `nautical guide pacman-database` or open **Documentation → Quick reference**.

On a supported NVIDIA system use `nautical-model start light` or `nautical-model start full`. The runtime may spend time checking model hashes and initializing the provider. Wait for a healthy status before comparing performance. Keep services on loopback. See [adding a signed model](../installer/addons/README.md), [custom models](../runtime/docs/CLI.md) and [assistant settings](../assistant/README.md).

### Attach verified media after installation

Use the Linux helper with a persistent installed guest. For model additions, verify the original Complete image. For updates, verify a later Desktop or Complete release with the same signing key and installed component set. Set `release` and `iso` to the image you just verified. With the VM off, boot the installed disk first.

```bash
python qa/guest.py "$trial" boot --installed-first --iso "$release/$iso" --graphics virtio --window --ram 8192
```

In the guest, check `lsblk -o PATH,TYPE,SIZE,FSTYPE,RO,MOUNTPOINTS`. Use the existing read-only ISO9660 mount if shown. Otherwise, **only for this VM**, if the verified disc is the sole optical device at `/dev/sr0`, use a new mount directory.

```sh
sudo mkdir /mnt/release &&
  sudo mount -t iso9660 -o ro,nosuid,nodev,noexec /dev/sr0 /mnt/release
```

Use the actual mount root containing `nautical/`. Keep it mounted until finished.

- For [model additions or removal](../installer/addons/README.md), begin with `nautical-media list --media /mnt/release`. Model files and the GPU runtime are separate additions.
- For [signed project updates](../installer/updates/README.md), start with `nautical-update preview --media /mnt/release`. Only installed Nautical packages can advance. Arch packages, kernels, model files and the GPU runtime use separate workflows. Apply requires a terminal, sudo and the displayed confirmation. Review the pacman prompt before approving.

If you mounted the disc manually, run `sudo umount /mnt/release` after closing every file on it. Power off before restarting the VM without the ISO.

### Recovery

Try **Nautical Linux LTS** or **Nautical Linux LTS - Text recovery** from GRUB. Text recovery uses your normal account. If neither kernel boots, shut down the guest and substitute `--media-first` for `--installed-first` in the command above. Choose **Nautical offline rescue (local root console)**. With only the installed 128 GiB test disk and ISO attached, run `nautical-rescue guide | less` before unlocking or mounting anything.

Follow the [read-only checks and optional one-boot clone procedure](../installer/rescue/README.md). Never copy these VM disk names onto physical hardware. A root snapshot excludes home, boot, EFI, logs, cache, Docker data and model weights. Keep a [separate backup](../recovery/README.md) of files you need.
