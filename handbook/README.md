# Nautical OS — Offline User Handbook

Self-contained, offline HTML user handbook, printable one-page hotkey reference, `xdg-open` launcher, and `.desktop` entry for **Nautical OS**.

## Layout

- `overlay/usr/share/nautical/handbook/` — Offline HTML handbook and local assets:
  - `index.html` — Overview, concise hands-on first hour (No Model, Light/Full, Custom GGUF), offline/opt-in defaults table, and chapter map
  - `install.html` — Dedicated empty 64-bit UEFI drive rules, disk minimums (35/80 GiB), dual-boot firmware boot menu (`--no-nvram`, `EFI/BOOT/BOOTX64.EFI`), and optional LUKS2 encryption with unencrypted `/boot`
  - `desktop.html` — Hyprland Lua, Nautical Control Center (`nautical-settings`), opt-in clipboard history privacy, Waybar, Kitty, and Openbox X11 fallback (`tint2` + `xcompmgr`)
  - `development.html` — Read-only GTK4/CLI `nautical-host` overview, minimal Python/Rust/Compose starter tutorials via `nautical-workbench`, editors, and loopback-first self-hosting
  - `packages-containers.html` — `pacman` basics, `pacman -Syu` and avoiding partial updates, opt-in AUR review (`nautical-workbench aur review`) + non-root `makepkg`, Docker root-privilege safety (service off by default), and `ufw` firewall basics
  - `recovery.html` — Snapshots vs. backups, read-only System Maintenance (`nautical-recovery maintenance`), offline root audit (`nautical-recovery-check`), and live-media one-boot recovery clone overview (`nautical-rescue`)
  - `assistant.html` — `nautical` CLI & `nautical-ui`, Light/Full/No-AI profiles, GGUF CPU (`llama-server`), NVIDIA measured VRAM headroom defaults, adding signed ISO payloads later via `nautical-media`, master prompt & preferences, and privacy of memory/voice
  - `troubleshooting.html` — `nautical diagnose`, flat GRUB Linux LTS & `Nautical Linux LTS - Text recovery`, UEFI boot workaround, SDDM F1/F2 & VM Openbox X11 session, NVIDIA notes, audio, network, and portals
  - `hotkeys.html` — Printable one-page reference for all 29 canonical shortcuts plus Nautical UI controls
  - `assets/` — Local CSS matching Nautical Light/Twilight tokens, zero-dependency local search/theme JS, generated `search-index.js` & `search-index.json`, Navigation Star SVG, and 5 original SVG diagrams under `assets/illustrations/`
- `overlay/usr/bin/nautical-handbook` — POSIX `sh` launcher using `xdg-open` (supports `--hotkeys`, `--page <name>`, `--section <id>`, `--print-path`)
- `overlay/usr/share/applications/nautical-handbook.desktop` — Desktop entry with a `Printable One-Page Hotkeys` action
- `tools/build_search_index.py` — Zero-dependency Python 3 stdlib script that regenerates `assets/search-index.js` and `assets/search-index.json`
- `tests/test_handbook.py` — Offline Python `unittest` validation suite
- `Makefile` — Convenience targets (`make index`, `make test`, `make check`)

## Design Guarantees

- **100% Offline:** Zero external JavaScript, zero remote fonts, zero remote images, and zero network requests. Works directly over `file://`.
- **Theme Parity:** Uses the exact Light (default) and Twilight color tokens from `desktop/overlay/usr/share/nautical/themes/{light,twilight}.toml`.
- **Accessible & Keyboard-First:** Semantic HTML5 landmarks, skip link, high-contrast palettes, `/` to search, `t` to toggle Light/Twilight, `p` to print, and `Esc` to close overlays.
- **Print-Ready:** Clean `@media print` styling on all chapters and a dedicated single-page layout for `hotkeys.html`.

## Running Validation Locally

```sh
# Rebuild search index and run all tests
make check

# Or invoke directly with Python 3 (works on Linux, macOS, and Windows)
python3 tools/build_search_index.py
python3 -m unittest discover -s tests -v
```

Note: When packaging `overlay/` into an Arch Linux image, ensure `overlay/usr/bin/nautical-handbook` has executable permissions (`chmod 0755`).
