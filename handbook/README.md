# Nautical OS — Offline User Handbook

Self-contained, offline HTML user handbook, printable one-page hotkey reference, `xdg-open` launcher, and `.desktop` entry for **Nautical OS**.

## Layout

- `overlay/usr/share/nautical/handbook/` — Offline HTML handbook and local assets:
  - `index.html` — Overview, concise hands-on first hour (No Model, Light/Full, Custom GGUF), offline/opt-in defaults table, and chapter map
  - `recipes.html` — Quick-start multi-component journey, 5 practical offline recipes (`host-demo` loopback demo, diagnosing with model off, adding/checking/removing signed models, safe undo & empty-directory restore, manual `nautical-hardware-check`), and known limitations
  - `install.html` — Dedicated empty 64-bit UEFI drive rules, disk minimums (35/80 GiB), dual-boot firmware boot menu (`--no-nvram`, `EFI/BOOT/BOOTX64.EFI`), and optional LUKS2 encryption with unencrypted `/boot`
  - `desktop.html` — Hyprland Lua, Nautical Control Center (`nautical-settings`), opt-in clipboard history privacy, Waybar, Kitty, and Openbox X11 fallback (`tint2` + `xcompmgr`)
  - `development.html` — Read-only GTK4/CLI `nautical-host` overview, `host-demo` & Python/Rust/Compose starter tutorials via `nautical-workbench`, opt-in user-session rootless Docker (`nautical-workbench docker preflight|start|verify|stop`), editors, and loopback-first self-hosting
  - `packages-containers.html` — `pacman` basics, `pacman -Syu` and avoiding partial updates, opt-in AUR review (`nautical-workbench aur review`) + non-root `makepkg`, Docker root-privilege safety (service off by default), and `ufw` firewall basics
  - `recovery.html` — Snapshots vs. backups, read-only System Maintenance (`nautical-recovery maintenance`), offline root audit (`nautical-recovery-check`), and live-media one-boot recovery clone overview (`nautical-rescue`)
  - `assistant.html` — `nautical` CLI & `nautical-ui` (including `--tools`), Light/Full/No-AI profiles, GGUF CPU (`llama-server`), NVIDIA measured VRAM headroom defaults, `nautical-model check --json` & `forget`, `nautical-media list|add|remove`, master prompt & preferences, and privacy of memory/voice
  - `troubleshooting.html` — `nautical diagnose`, flat GRUB Linux LTS & `Nautical Linux LTS - Text recovery`, UEFI boot workaround, SDDM F1/F2 & VM Openbox X11 session, NVIDIA notes, audio, network, and portals
  - `hotkeys.html` — Printable one-page reference for all 29 canonical shortcuts plus Nautical UI controls
  - `assets/` — Local CSS matching Nautical Light/Twilight tokens, zero-dependency local search/theme JS, generated `search-index.js` & `search-index.json`, Navigation Star SVG, and 5 original SVG diagrams under `assets/illustrations/`
- `overlay/usr/bin/nautical-handbook` — POSIX `sh` launcher that prefers the native GTK4 offline reader for `/usr/share/nautical/handbook`, with `--browser` override, `--print-path`, `--print-uri`, `--hotkeys`, `--page <name>`, `--section <id>`, and `xdg-open` fallback
- `overlay/usr/lib/nautical-handbook/viewer` & `nautical_handbook_viewer.py` — Self-contained GTK4 + WebKitGTK 6.0 native offline reader (Python 3 stdlib + PyGObject)
- `overlay/usr/share/applications/nautical-handbook.desktop` — Desktop entry with a `Printable One-Page Hotkeys` action
- `tools/build_search_index.py` — Zero-dependency Python 3 stdlib script that regenerates `assets/search-index.js` and `assets/search-index.json`
- `tests/test_handbook.py` & `tests/test_viewer.py` — Offline Python `unittest` validation suites
- `Makefile` — Convenience targets (`make index`, `make test`, `make check`)

## Native GTK4 + WebKitGTK 6.0 Offline Reader

To avoid launching Firefox's first-run/network tabs on an offline system while preserving Firefox and user settings untouched, `nautical-handbook` prefers `/usr/lib/nautical-handbook/viewer` for the packaged handbook under `/usr/share/nautical/handbook`:

- **Fixed Trusted Root & Custom URI Scheme:** Serves only allowlisted static files (`.html`, `.css`, `.js`, `.svg`, `.json`, max 1 MiB) from `/usr/share/nautical/handbook` via `nautical-handbook://local/<path>`. Rejects symlinks (`lstat`/`O_NOFOLLOW`), path traversal, query strings, and all other schemes (`http`, `https`, `file`, `data`, `javascript`, etc.).
- **Ephemeral & Sandboxed:** Uses `WebKit.NetworkSession.new_ephemeral()` (memory-only, no persistent cookies or cache), preserves the default WebKit sandbox, denies all permission requests (camera, microphone, geolocation, clipboard), cancels downloads, blocks popups/new windows, and disables WebRTC/media streams/file URL access.
- **Minimal Chrome & Shortcuts:** Compact GTK4 header with **Back** (`Alt+Left`), **Forward** (`Alt+Right`), **Home** (`Alt+Home`), and an explicit **Open in Browser** button for printing or browser tools. Supports `Ctrl+W` (close) and `Ctrl++`/`Ctrl+-`/`Ctrl+0` (zoom). In-page Print attempts `WebKit.PrintOperation` and falls back gracefully to a non-modal banner offering **Open in Browser** without unexplained errors.
- **Browser Mode Preserved:** Pass `nautical-handbook --browser` (or open any HTML file directly) to use a standard browser unchanged. No system service is used.

## Packaging & Arch Verification Note

- Runtime dependencies packaged by the parent build: `gtk4`, `python-gobject`, and `webkitgtk-6.0`.
- When packaging `overlay/` into an Arch Linux image, set executable permissions (`chmod 0755`) on both `overlay/usr/bin/nautical-handbook` and `overlay/usr/lib/nautical-handbook/viewer`.
- **Verification boundary:** `tests/test_viewer.py` validates all URI parsing, symlink/path/MIME/size guards, policy helpers, browser handoff, and script contracts offline using Python stdlib only. Actual GTK4 / WebKitGTK 6.0 graphical rendering, WebKit sandbox behavior, and native print dialog verification are left to the maintainer on Arch Linux.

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

Note: See **Packaging & Arch Verification Note** above for executable permissions and runtime dependencies.
