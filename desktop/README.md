# Nautical OS — Hyprland 0.57.2+ Lua, Control Center & Openbox X11 Fallback

The complete, offline-ready desktop overlay for **Nautical OS** (Arch Linux, targeting **Hyprland 0.57.2+** native Lua configuration).
Preview 17 starts in **Twilight**. Switch to **Light** for white translucent surfaces with cool blue accents. The desktop includes original SVG artwork, a GTK4 **Nautical Control Center** (`nautical-settings`), opt-in clipboard history and an X11 SDDM Qt6 greeter. Hyprland Wayland is selected first. Press **F1** for the Openbox X11 fallback with `tint2` and `xcompmgr`.

## Installer & Locale Integration

- **Locale**: No fixed `LANG` or `LC_ALL` is hardcoded in Hyprland, `environment.d`, or Openbox; the system locale chosen during install (`/etc/locale.conf`) is inherited cleanly.
- **Keyboard layout** comes from Calamares. SDDM and Openbox use `/etc/X11/xorg.conf.d/00-keyboard.conf`. Hyprland reads the same layouts, variants and switching shortcut from `/etc/nautical/keyboard.lua`, with US as its fallback. For paired layouts such as US and Arabic, use the installer’s group shortcut (usually Alt + Shift) to return to US for a Latin password at the lock screen.
- **First-Login Welcome**: Both Hyprland (`hl.on("hyprland.start", ...)`) and Openbox (`autostart`) invoke `nautical-launch-ui --welcome-once` after startup (silent no-op if `/usr/bin/nautical-ui` is absent).
- **Installed OS Cleanliness**: No `/usr/bin/nautical-install` launcher or installer desktop shortcut is shipped in the installed OS overlay, and no duplicate launcher for `org.nautical.Assistant` is created.

## Nautical Control Center

Press **Super + ,** to open Settings or run `nautical-settings`. The Python GTK4 app runs as the signed-in user and works offline. Press **F1** to open the installed handbook. Use `--page` to open one of the pages below, including in an existing window.

| Page | Argument | What you can do |
| --- | --- | --- |
| Appearance | `--page appearance` | Switch between Light and Twilight, opt into an automatic morning/evening schedule, adjust blur strength, change transparency and turn on reduced motion. **Super + T** also changes theme. |
| Clipboard | `--page privacy` | Review recording status, storage mode and image capture. Clear saved items after confirmation. |
| Devices | `--page devices` | Configure displays, audio, network connections, Bluetooth and printers. Expand **Session details** to see the default browser and file manager. |
| System tools | `--page nautical` | Open diagnostics, Host overview, assistant preferences, local model setup, Recovery or the offline handbook when installed. |
| Shortcuts | `--page hotkeys` | Press **Ctrl + F** anywhere in Settings to search shortcuts. **Escape** clears an active search or closes Settings. |

To get online, choose **Devices → Connect to a network → Activate a connection**. This opens NetworkManager's `nmtui` in a visible terminal. Use **Network profiles** for the graphical editor if installed. The display editor is `nwg-displays` or `wdisplays` in Hyprland and `arandr` in Openbox. Sound, Bluetooth and printers use `pavucontrol`, `blueman-manager` and `system-config-printer`.

Nautical stores visual, schedule and clipboard preferences in `$XDG_CONFIG_HOME/nautical/desktop-settings.toml`, normally under `~/.config`. Shared blur presets and schedule defaults live in `/usr/share/nautical/appearance.toml`. Theme selection lives in `nautical/theme.toml` in the same configuration root. Reduced motion preserves your previous animation setting, and disabling transparency preserves your saved blur strength.

### Automatic Light / Twilight Schedule & Blur Strength

- Automatic theme switching is **off by default** (`[theme_schedule] enabled = false`). Nautical stays on **Twilight** until you switch manually or enable the schedule inside Nautical Control Center.
- **Clock format**: Morning (`light_time`, default `07:00`) and evening (`twilight_time`, default `19:00`) use **24-hour local wall-clock time (`HH:MM`)** with no network access, geolocation or privileged helpers. Both daytime (`07:00`–`19:00`) and overnight schedules are supported; morning and evening times must differ.
- **Manual toggle interaction**: Pressing **Super + T**, running `nautical-theme light|twilight|toggle`, or clicking Light/Twilight in Control Center switches immediately and records a per-period override in `$XDG_STATE_HOME/nautical/theme-schedule-state.json`. The scheduler will not revert your manual choice during the current window and resumes automatically at the next scheduled boundary. Applying new schedule times or toggling the schedule on clears any previous override and applies the scheduled theme right away; turning the schedule off stops the watcher and keeps your current theme.
- **Suspend / resume & session process**: While enabled inside a graphical session (Hyprland or Openbox) with a private, user-owned `XDG_RUNTIME_DIR`, `nautical-theme-schedule` runs a single dormant per-user session process protected by an advisory lock (`$XDG_RUNTIME_DIR/nautical/theme-schedule/worker.lock`, never falling back to `/tmp` and never following symlinks). It wakes in bounded intervals (`wake_check_seconds` from `appearance.toml`, default 60 s) so waking from suspend or local clock changes catch up cleanly without polling subprocesses or burning CPU. Stopping, toggling off/on, or signing into a new session uses zero process signaling: the worker self-stops cleanly when settings are disabled, the session changes, or the display socket closes. When disabled, no scheduler process runs.
- **Blur strength**: Choose **Off**, **Subtle**, **Balanced** (default), or **Frosted** in Appearance. In Hyprland 0.57+, `nautical-theme` writes the corresponding `blur_enabled`, `blur_size`, and `blur_passes` tokens into `generated/hypr-theme.lua` (also respected by `hyprland.lua` layer rules). Openbox uses `xcompmgr` without compositor blur; your blur choice is still saved for Hyprland sessions.
- **Preserving user preferences**: Settings edits patch only managed keys in `desktop-settings.toml` (preserving comments, unknown keys and other sections). Generated theme files are hash-checked via `$XDG_STATE_HOME/nautical/managed-files.json`, custom `overrides.toml` blur geometry is honored for the default preset, and non-Nautical Openbox themes are never overwritten.

**Super + /** and **Super + F1** show the shortcut reference for your session. Hyprland uses `/usr/share/nautical/shortcuts.toml` with nine workspaces. Openbox opens the four-workspace list in Settings. In both sessions, **Super + Return** opens a terminal. Openbox also supports **Ctrl + Alt + T**. To print the Hyprland reference from a terminal, run `nautical-shortcuts --print`.

### Snip a region in Hyprland

Press **Super + Shift + S** or **Print**, then drag to select a rectangle. **Esc** cancels. Nautical saves a PNG in `~/Pictures/Screenshots` by default and copies the image to the clipboard. **Shift + Print** captures the desktop. **Super + Print** captures the focused window. **Super + S** still opens the assistant sidebar.

The signed Preview 17 image predates the new shortcut. To add it to an existing account, check for conflicting bindings first, then add this line once to `~/.config/hypr/user.lua` and run `hyprctl reload` in Hyprland.

```lua
hl.bind("SUPER + SHIFT + S", hl.dsp.exec_cmd("nautical-screenshot region"))
```

## Clipboard history

Recording is **off by default**. On Hyprland, press **Super + V** and open Settings to enable it. Review the confirmation carefully. History can include passwords or private text. Saving images and switching to persistent storage each require confirmation.

- **Session only** stores items in `$XDG_RUNTIME_DIR/nautical/cliphist/db`. Session history lasts until the runtime directory is removed.
- **Keep after restart** uses `$XDG_STATE_HOME/nautical/cliphist/db`, normally under `~/.local/state`. Items remain until cleared.
- Turning off recording or switching modes leaves earlier entries in place. Choose **Manage or clear clipboard history → Clear history** and confirm to erase both Nautical stores. This leaves the current clipboard and any separate `~/.cache/cliphist/db` untouched.
- Openbox lacks the Wayland clipboard recorder. **Super + V** opens Clipboard privacy directly, where you can turn off recording or clear saved entries. The picker does not load a saved Wayland history in Openbox.

The service tracks its watchers in `$XDG_RUNTIME_DIR/nautical/cliphist/pids.json`. Settings checks the number of running watchers without reading their clipboard contents.

## Openbox X11 Fallback Session

Selectable from SDDM (`F1`) as **Nautical Fallback (Openbox X11)**:
- Uses `xcompmgr -n` compositing, `xset` blanking, `feh` wallpaper and the `polkit-gnome` authentication agent. SwayNC runs in Hyprland only.
- Polished `tint2` top bar with **Apps** button, quick launchers (Settings, Thunar, Terminal, Network Connections, Shortcuts), multi-desktop workspace switcher (1–4), system tray, battery, clock, and **Session (Power / Lock / Logout)** button.
- Consistent `Nautical-Light` (and `Nautical-Twilight`) Openbox themes, complete desktop right-click menu (`menu.xml`), and mirrored hotkeys (`SUPER + ,` Settings, `SUPER + L` Lock via `i3lock`, `SUPER + V` Clipboard privacy, `SUPER + Return` Terminal, `SUPER + Space` Rofi, `SUPER + E` Thunar, `SUPER + /` Shortcuts, `SUPER + Esc` Power Menu).

## Running Offline Validation

```sh
python -B -m unittest discover -s tests -v
```

When packaging `overlay/` into an Arch image, apply executable permissions (`chmod 0755`) to `overlay/usr/bin/*` and `overlay/etc/skel/.config/openbox/autostart`.
