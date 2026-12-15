# Nautical OS — Hyprland 0.57.2+ Lua, Control Center & Openbox X11 Fallback

The complete, offline-ready desktop overlay for **Nautical OS** (Arch Linux, targeting **Hyprland 0.57.2+** native Lua configuration).
Designed around white translucent frosted glass with cool blue accents (**Light**, default) and a deep maritime dark counterpart (**Twilight**), original scalable SVG artwork, a GTK4 **Nautical Control Center** (`nautical-settings`), privacy-first opt-in clipboard history, an X11 SDDM Qt6 greeter defaulting to Hyprland Wayland, and a matching Openbox + `tint2` + `xcompmgr` X11 fallback session for low-GPU VMs.

## Installer & Locale Integration

- **Locale**: No fixed `LANG` or `LC_ALL` is hardcoded in Hyprland, `environment.d`, or Openbox; the system locale chosen during install (`/etc/locale.conf`) is inherited cleanly.
- **Keyboard Layout**: `hyprland.lua` loads installer keyboard choices via `local ok, keyboard = pcall(dofile, "/etc/nautical/keyboard.lua")` with fallback `{ layout = "us", variant = "" }`. Openbox `autostart` also mirrors `/etc/nautical/keyboard.lua` via `setxkbmap` when present.
- **First-Login Welcome**: Both Hyprland (`hl.on("hyprland.start", ...)`) and Openbox (`autostart`) invoke `nautical-launch-ui --welcome-once` after startup (silent no-op if `/usr/bin/nautical-ui` is absent).
- **Installed OS Cleanliness**: No `/usr/bin/nautical-install` launcher or installer desktop shortcut is shipped in the installed OS overlay, and no duplicate launcher for `org.nautical.Assistant` is created.

## Privacy-First Clipboard History (Off by Default)

- Clipboard history recording is **disabled by default** so passwords and sensitive text are never stored automatically.
- Pressing **`SUPER + V`** when disabled opens a helpful menu offering to launch **Nautical Settings → Clipboard & Privacy** (`nautical-settings --page privacy`).
- When explicitly opted in from `nautical-settings`:
  - **Session-only mode (default)**: stores `cliphist -db-path` strictly under `$XDG_RUNTIME_DIR/nautical/cliphist/db` (`0700` private directory), cleared automatically on logout/reboot.
  - **Persistent mode (opt-in)**: stores under `$XDG_STATE_HOME/nautical/cliphist/db` (`0700`).
  - **Never reads, modifies, or deletes** any existing user `~/.cache/cliphist/db`.
  - Managed via `/usr/bin/nautical-clipboard-service` using exact tracked PIDs in `$XDG_RUNTIME_DIR/nautical/cliphist/pids.json` (no `killall` or wildcard process kills).

## Nautical Control Center (`nautical-settings`)

Launch with **`SUPER + ,`**, from Waybar, SwayNC, `tint2`, or Openbox menus (`org.nautical.Settings`). Built with Python 3 + GTK4 (`python-gobject`), offline, accessible, and requiring zero root privileges:

- **Appearance & Motion**: Light/Twilight theme switch, **Animations**, **Transparency & Frosted Glass**, and **Reduced Motion** toggles persisted in user-owned `~/.config/nautical/desktop-settings.toml` (preserving unrelated user preferences) and applied live to `hypr-theme.lua` and `waybar-theme.css`.
- **Clipboard & Privacy**: Privacy notice, explicit opt-in switch, session vs. persistent mode selector, image recording toggle, and one-click **Clear Clipboard History** action.
- **Displays, Audio & Connectivity**: Launches available installed tools only — Displays (`nwg-displays` / `wdisplays` / `arandr`), Audio (`pavucontrol`), Network (`nm-connection-editor`), Bluetooth (`blueman-manager`), and Printers (`system-config-printer`).
- **Nautical Services & Support**: Assistant Settings (`nautical-ui --settings`), System Recovery (`nautical-recovery`), Nautical Handbook (`nautical-handbook`), and System Diagnostics.
- **Hotkeys Cheatsheet**: Built-in searchable shortcut reference loaded from `/usr/share/nautical/shortcuts.toml`.

## Openbox X11 Fallback Session

Selectable from SDDM (`F1`) as **Nautical Fallback (Openbox X11)**:
- Preserves active `xcompmgr -n` compositing, `xset` blanking, `feh` sea-horizon wallpaper, `dunst` notifications, and `hyprpolkitagent`.
- Polished `tint2` top bar with **Apps** button, quick launchers (Settings, Thunar, Terminal, Network Connections, Shortcuts), multi-desktop workspace switcher (1–4), system tray, battery, clock, and **Session (Power / Lock / Logout)** button.
- Consistent `Nautical-Light` (and `Nautical-Twilight`) Openbox themes, complete desktop right-click menu (`menu.xml`), and mirrored hotkeys (`SUPER + ,` Settings, `SUPER + L` Lock via `i3lock`, `SUPER + V` Clipboard, `SUPER + Return` Terminal, `SUPER + Space` Rofi, `SUPER + E` Thunar, `SUPER + /` Shortcuts, `SUPER + Esc` Power Menu).

## Running Offline Validation

```sh
python -B -m unittest discover -s tests -v
```

When packaging `overlay/` into an Arch image, apply executable permissions (`chmod 0755`) to `overlay/usr/bin/*` and `overlay/etc/skel/.config/openbox/autostart`.
