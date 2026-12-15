# Nautical Live Welcome

Polished, offline-first GTK4 welcome application for the Nautical Arch Linux 64-bit UEFI live ISO (X11 + Openbox).

## Overview

`nautical-welcome` presents a frameless, low-noise, centered frosted white editorial card (`840×530` default for `1024×768+`, responsive compact scaling for `800×600` and smaller screens, and software-rendering friendly under X11) over the live session wallpaper.

### Included Capabilities

- **Signature Brand & Horizon Artwork**: Loads `/usr/share/nautical/wallpapers/nautical-light.svg` (3840×2160) and `/usr/share/nautical/brand/nautical-star.svg` with bounded HiDPI-aware `GdkPixbuf`/`Gdk.Texture` decoding, plus bundled SVG and Cairo fallbacks.
- **Primary Installer CTA**: **Install Nautical** launches `/usr/bin/nautical-install` with zero arguments as the current live user (no `sudo`, `pkexec`, or privilege escalation in Welcome), monitors its exit status/stderr asynchronously, and displays clear error explanations if the installer stops.
- **Accurate Installation Expectations**:
  - Dedicated **empty internal disk** installer only (35 GiB+ base, 80 GiB+ with AI; removable and partitioned disks are excluded).
  - **64-bit UEFI** required (Secure Boot off); separate Windows disks and existing installations are preserved; GRUB uses `--no-nvram` for manual firmware boot choice.
  - Optional **LUKS2 encryption** encrypts the **Btrfs system (`/`), home (`/home`), and data** subvolumes, while **`/boot` (ext4) and `/boot/efi` stay unencrypted**.
- **Strict Read-Only Media & Hardware Preflight**:
  - **Firmware**: Mirrors `disk_guard.check_firmware()` (`/sys/firmware/efi`, `fw_platform_size == 64`, `efivars`, Secure Boot flag).
  - **Memory**: Reads real `MemTotal` and `MemAvailable` from `/proc/meminfo`.
  - **Payload Validation**: Mirrors `/usr/lib/nautical-installer/media.py` structural checks on `/run/archiso/bootmnt/nautical` (`x86_64/target.sfs` + `.sha256`, `runtime/runtime.sfs` + `.sha256`, and `models/{light,full}.sha256` + regular weight files) without hashing multi-GiB files (the installer verifies SHA-256 on selection).
  - **Honest Full Model Disclosure**: Inspects `models/full/nautical-model.json`; when `fine_tuned` is literal boolean `false`, presents Full as **Full · Qwen 7B** (*Upstream Qwen 7B Instruct, not fine-tuned for Nautical*).
  - **Desktop-Only ISO Recognition**: Recognizes Desktop-only (`target.sfs` only, No-model) vs Complete ISO vs Live-only media.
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
