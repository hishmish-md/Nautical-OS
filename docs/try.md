# Try Nautical offline

Nautical boots on x86-64 UEFI. The first trial belongs in a virtual machine with a fresh virtual disk. This guide uses KVM with OVMF firmware. The test helper accepts regular files, creates its own virtual disk and supplies no network interface, hardware passthrough or shared clipboard.

## Verify the media

Use a trusted copy of the builder's public key. Compare the entire fingerprint against your builder record or a separate trusted channel. A matching checksum alone identifies a file and says nothing about who made it.

Run the following from the directory containing the ISO and its adjacent `.sig` and `.sha256` files. Change the filename if you chose Complete.

```bash
iso=nautical-0.1.0-desktop-x86_64.iso
gpg --show-keys --fingerprint nautical-builder.asc
gpg --batch --dearmor --output nautical-builder.gpg nautical-builder.asc
gpgv --keyring "$PWD/nautical-builder.gpg" "$iso.sig" "$iso"
sha256sum --check "$iso.sha256"
```

Stop if the fingerprint, signature or checksum differs. Keep private keys on the build host.

## Open a test machine

On a Linux workstation with KVM access, install the QEMU, firmware and GTK viewer packages from [the dependency list](../config/packages/build-deps.txt). Run the helper from the repository as a regular user. The example creates an independent sparse 128 GiB virtual disk. Allow room for the actual installation, snapshots and model files.

```bash
trial="$HOME/nautical-trial"
python qa/guest.py "$trial" init
python qa/guest.py "$trial" boot --iso /path/to/verified.iso --graphics virtio --window --ram 6144
```

The guest exits on reboot. Start it again without the ISO after installing. Use 8192 to 12288 MiB RAM for CPU model tests if the host has enough memory.

```bash
python qa/guest.py "$trial" boot --graphics virtio --window --ram 8192
```

Use `--temporary` for a throwaway session after installation. All guest disk and firmware changes in that session disappear on exit. Leave the flag off for any installation or test you want to keep. Optional `--speakers` adds a playback device through PulseAudio. It exposes no microphone. The launcher never maps your GPU to the guest. To check disk I/O from another terminal, run `python qa/guest.py "$trial" io`.

## Install

![Nautical live desktop and installer launcher](images/live.png)

1. Boot the verified image with Secure Boot off in the VM. Choose the regular boot entry. Basic graphics is available if the live display is unusable.
2. Select **Install Nautical**. Choose your keyboard and region, then **No model**, **Light** or **Full** according to which image you booted. The default works offline without a model.
3. Check the proposed target. In this VM it should be the new 128 GiB disk. **Erase disk** replaces all contents. If anything is unfamiliar, cancel. A disk with data, a removable drive or a shared Windows disk is outside the supported layout.
4. Optionally turn on encryption and keep a separate copy of the passphrase. LUKS2 covers the system, home and application data. The EFI and boot partitions remain readable.
5. Create your user, review the summary and confirm. Leave the ISO attached until the installer finishes. Power off, then boot just the virtual disk.

![Installed Nautical GRUB menu with current and LTS kernels and text recovery](images/grub.png)

## First login

Choose **Hyprland** in SDDM for the main desktop. The VM initially favors **Openbox** for broader virtual graphics support. The two sessions have different shortcut lists. Open **Nautical Settings** or press Super + / for the current reference. If Windows intercepts a Super shortcut while using a VM, use the panel or desktop menu.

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

### Recovery

GRUB offers the current and LTS kernels and a text recovery entry. If neither kernel boots, the ISO includes a [local rescue console](../installer/rescue/README.md). Check snapshot compatibility before cloning an older root. A root snapshot does not include the home directory, boot partition or model store. Keep a [separate backup](../recovery/README.md) of files you need.
