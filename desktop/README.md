# Nautical OS — Hyprland 0.57.2+ Lua, Control Center & Openbox X11 Fallback

The complete, offline-ready desktop overlay for **Nautical OS** (Arch Linux, targeting **Hyprland 0.57.2+** native Lua configuration).
Designed around white translucent frosted glass with cool blue accents (**Light**, default) and a deep maritime dark counterpart (**Twilight**), original scalable SVG artwork, a GTK4 **Nautical Control Center** (`nautical-settings`), an X11 SDDM Qt6 greeter defaulting to Hyprland Wayland, and a matching Openbox X11 fallback session for low-GPU VMs.

## Installer & Locale Integration

- **Locale**: No fixed `LANG` or `LC_ALL` is hardcoded in Hyprland, `environment.d`, or Openbox; the system locale chosen during install (`/etc/locale.conf`) is inherited cleanly.
- **Keyboard Layout**: `hyprland.lua` loads installer keyboard choices via `local ok, keyboard = pcall(dofile, "/etc/nautical/keyboard.lua")` with fallback `{ layout = "us", variant = "" }`. Openbox `autostart` also mirrors `/etc/nautical/keyboard.lua` via `setxkbmap` when present.
- **First-Login Welcome**: Both Hyprland (`hl.on("hyprland.start", ...)`) and Openbox (`autostart`) invoke `nautical-launch-ui --welcome-once` after startup (silent no-op if `/usr/bin/nautical-ui` is absent).

## Nautical Control Center (`nautical-settings`)

Launch with **`SUPER + ,`**, from Waybar/SwayNC/Openbox menus, or via the `Nautical Settings` desktop entry (`org.nautical.Settings`). Built with Python 3 + GTK4 (`python-gobject`), offline, accessible, and requiring zero root privileges:

- **Appearance & Motion**: Switch between **Nautical Light** and **Nautical Twilight**, toggle **Animations**, **Transparency & Frosted Glass**, and **Reduced Motion**. Preferences are stored in user-owned `~/.config/nautical/desktop-settings.toml` (preserving unrelated user comments/sections) and applied live to both `hypr-theme.lua` and `waybar-theme.css` via `nautical-theme apply`.
- **Displays, Audio & Connectivity**: Dynamically detects installed tools only — Displays (`nwg-displays` / `wdisplays` on Wayland, `arandr` on X11), Audio (`pavucontrol`), Network (`nm-connection-editor`), Bluetooth (`blueman-manager`), and Printers (`system-config-printer`), plus Session & Default Apps summary.
- **Nautical Services & Support**: Shortcuts to Assistant Settings (`nautical-ui --settings`), System Recovery (`nautical-recovery` if available), Nautical Handbook (`nautical-handbook` if available), and System Diagnostics (`nautical-ui --diagnostics` or `nautical-fallback-diagnostics`).
- **Hotkeys Cheatsheet**: Built-in searchable shortcut browser loaded from `/usr/share/nautical/shortcuts.toml`, plus quick overlay trigger (`SUPER + /` or `SUPER + F1`).

## GTK App ID Window Rules (`hyprland.lua`)

- `org.nautical.Sidebar` — Floating, pinned, right edge with 12px margin, width `408`, height `90%`.
- `org.nautical.Float` — Floating, centered, `610x460`.
- `org.nautical.Settings` — Floating, centered, `920x640`.
- `org.nautical.Assistant` — Normal tiled window (no float override).

## System Completeness

- **File Manager & Default Browser**: `thunar` (`thunar-volman`, `gvfs`, `tumbler`) and `firefox` configured in `/etc/skel/.config/mimeapps.list` with `xdg-utils`.
- **Notifications & Agents**: `swaync` + `hyprpolkitagent` + XDG portals on Hyprland; `dunst` + `hyprpolkitagent` on Openbox X11 fallback.
- **Screens & Lock**: `nwg-displays`, `hyprlock`, `hypridle --grace 2`, and `hyprpaper` (current `wallpaper { ... }` block syntax) on Wayland; `arandr`, `i3lock`, `feh`, `tint2`, `rofi`, and `nautical-fallback-terminal` (`kitty` -> `xterm`) on Openbox X11.
- **SDDM**: X11 display server (`DisplayServer=x11`, no `weston`) with Qt6 + `qt6-5compat` frosted glass QML greeter and full keyboard login (`Tab`, `F1`, `F2`, `Enter`, `Esc`, `Ctrl+Alt+S/R/P`), defaulting to Hyprland Wayland.

## Running Offline Validation

```sh
python -B -m unittest discover -s tests -v
```

When packaging `overlay/` into an Arch image, apply executable permissions (`chmod 0755`) to `overlay/usr/bin/*` and `overlay/etc/skel/.config/openbox/autostart`.
