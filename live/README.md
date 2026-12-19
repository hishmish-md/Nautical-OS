# Nautical Live Welcome

Polished, offline-first GTK4 welcome application for the Nautical Arch Linux 64-bit UEFI live ISO (X11 + Openbox).

## Overview

`nautical-welcome` presents a frameless, low-noise, centered frosted white editorial card (`840×530` default for `1024×768+`, responsive compact scaling for `800×600` and smaller screens, and software-rendering friendly under X11) over the live session wallpaper.

### Included Capabilities

- **Signature Brand & Horizon Artwork**: Loads `/usr/share/nautical/wallpapers/nautical-light.svg` (3840×2160) and `/usr/share/nautical/brand/nautical-star.svg` with bounded HiDPI-aware `GdkPixbuf`/`Gdk.Texture` decoding, plus bundled SVG and Cairo fallbacks.
- **Install Nautical** runs `/usr/bin/nautical-install` without arguments. Welcome runs as the live user. The launcher uses a restricted sudo rule to start the privileged installer. Welcome discards standard output and maps known initial errors to fixed messages. It never displays the process log. A failure after confirmation can leave a partially written target.
- **Installation** requires 64-bit UEFI with Secure Boot off and an eligible unmounted internal target drive (empty, RAW, MBR, GPT, or previously formatted). Test in a virtual machine first, double-check the target disk's serial number, PCI address, and `/dev/disk/by-id` path, and disconnect Windows, Arch and backup drives when unsure. The installer erases the entire selected target. Allow 35 GiB for No model or 80 GiB with AI. GRUB uses `--no-nvram`. Select the disk in the one-time firmware menu.
- **LUKS2 encryption** protects Btrfs system, home and data when enabled. `/boot` and `/boot/efi` remain readable.
- **System Check** reads hardware and media information without changing disks. The installer checks target eligibility separately.
  - **Firmware** shows UEFI width and flags unavailable Secure Boot information.
  - **Memory** shows `MemTotal` and `MemAvailable` from `/proc/meminfo`. This does not measure VRAM.
  - **Detected Storage & Disk IDs** reads `/sys/block` and `/dev/disk/by-id` symlinks read-only to display each disk's device node, size, model, serial number, PCI address, stable `/dev/disk/by-id/...` path, partition count, and removable status so identical disk models can be disambiguated before erasing.
  - **Media** lists image files, model files and checksum lists under `/run/archiso/bootmnt/nautical`. The installer verifies selected signatures and SHA-256 digests before partitioning.
  - **Honest Full Model Disclosure**: Inspects `models/full/nautical-model.json`; when `fine_tuned` is literal boolean `false`, presents Full as **Full · Qwen 7B** (*Upstream Qwen 7B Instruct, not fine-tuned for Nautical*).
  - **Media availability** reflects the detected files. Use verified Desktop or Complete media to install.
- **Offline Handbook & Live Utilities**: Built-in five-topic offline handbook plus launchers for `xterm`, `thunar`, and `nm-connection-editor` (all included in `packages.txt`—no browser or external desktop tools needed).
- **Power Menu with Confirmations**: Close Welcome, Restart Live System, and Power Off (`systemctl reboot` / `systemctl poweroff`), with modal confirmations defaulting focus to **Cancel**.

## Directory Layout

```text
.
├── packages.txt
├── README.md
├── tests/
│   └── test_live_welcome.py
└── overlay/
    └── usr/
        ├── bin/
        │   └── nautical-welcome
        └── share/
            └── nautical/
                └── live/
                    ├── __init__.py
                    ├── app.py
                    ├── artwork.py
                    ├── handbook_data.py
                    ├── launcher.py
                    ├── preflight.py
                    ├── style.css
                    ├── window.py
                    ├── assets/
                    │   ├── horizon-fallback.svg
                    │   └── star-fallback.svg
                    └── views/
                        ├── __init__.py
                        ├── details_view.py
                        ├── handbook_view.py
                        └── welcome_view.py
```

## Archiso Integration

1. **Copy overlay into `airootfs/`**:
   Copy the contents of `overlay/` into your Archiso profile's `airootfs/` directory.

2. **Set executable permission in `profiledef.sh`**:

   ```bash
   file_permissions=(
     ["/usr/bin/nautical-welcome"]="0:0:755"
   )
   ```

3. **Add packages**:
   Merge the non-comment lines from `packages.txt` into your Archiso `packages.x86_64`.

4. **Openbox Autostart, Window Centering & Fallbacks**:
   Launch `/usr/bin/nautical-welcome &` from your Openbox autostart script after setting the wallpaper. Basic Openbox X11 fallbacks are **right-click on the desktop** for the menu, **`Super+Space`** to reopen Welcome, and **`Super+Enter`** for a terminal (`xterm`). For centered frameless placement in `rc.xml`:

   ```xml
   <application class="org.nautical.LiveWelcome">
     <decor>no</decor>
     <position force="yes">
       <x>center</x>
       <y>center</y>
     </position>
     <focus>yes</focus>
   </application>
   ```

## Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+1` / `Alt+1` | Welcome view |
| `Ctrl+2` / `Alt+2` | System Check (Preflight details) |
| `Ctrl+3` / `Alt+3` / `F1` | Offline Handbook |
| `Alt+I` / `Ctrl+Enter` | Launch **Install Nautical** (`/usr/bin/nautical-install`) |
| `Alt+T` / `Super+Enter` | Open Terminal (`xterm`) |
| `Alt+F` | Open File Manager (`thunar`) |
| `Alt+N` | Open Network Connections (`nm-connection-editor`) |
| `F5` / `Ctrl+R` | Refresh hardware and payload preflight |
| `Alt+P` | Open Power menu |
| `Esc` | Dismiss banner/dialog or return to Welcome |
| `Ctrl+Q` | Close Welcome application (`Super+Space` reopens in Openbox) |

## Local Verification Tests

Run the local Python unit test suite (requires only Python 3 standard library, no GTK/WSL/network):

```bash
python -m unittest discover -s tests -v
```

## Testing Environment Overrides

- `NAUTICAL_MEDIA_DIR`: Override `/run/archiso/bootmnt/nautical`
- `NAUTICAL_WALLPAPER_SVG`: Override `/usr/share/nautical/wallpapers/nautical-light.svg`
- `NAUTICAL_STAR_SVG`: Override `/usr/share/nautical/brand/nautical-star.svg`
