# Nautical OS — Offline User Handbook

Self-contained, offline HTML user handbook, printable one-page hotkey reference, `xdg-open` launcher, and `.desktop` entry for **Nautical OS**.

## Layout

- `overlay/usr/share/nautical/handbook/` — Offline HTML handbook and local assets:
  - `index.html` — Overview, role-based quick starts (novice, developer, server/admin), and chapter map
  - `install.html` — Dedicated empty 64-bit UEFI drive rules, partition layout, and LUKS2 encryption considerations
  - `desktop.html` — Hyprland vs. Openbox X11, Light/Twilight themes, Waybar, Kitty, settings, projects, editors, and offline tool learning
  - `packages-containers.html` — `pacman` basics, `pacman -Syu` and avoiding partial updates, opt-in non-root AUR with `makepkg`, Docker root-privilege safety (service off by default), and firewall basics
  - `recovery.html` — Snapshots vs. backups, `nautical-recovery` CLI, and `linux-lts` boot fallback
  - `assistant.html` — Offline Light/Full/No-AI profiles, `nautical-model` loopback runtime, private `0600` SQLite memory, microphone consent & local `whisper-cli`, and offline documentation indexing
  - `troubleshooting.html` — Diagnostics, live fallback vs. installed Openbox vs. Hyprland, `linux-lts`, NVIDIA open driver notes, audio, network, and portals
  - `hotkeys.html` — Printable one-page canonical keyboard shortcut reference
  - `assets/` — Local CSS matching Nautical Light/Twilight tokens, zero-dependency local search/theme JS, generated `search-index.js` & `search-index.json`, Navigation Star SVG, and 4 original SVG diagrams under `assets/illustrations/`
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
