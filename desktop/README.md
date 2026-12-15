# Nautical OS — Hyprland 0.57.2+ Lua, Control Center & Openbox X11 Fallback

The complete, offline-ready desktop overlay for **Nautical OS** (Arch Linux, targeting **Hyprland 0.57.2+** native Lua configuration).
Designed around white translucent frosted glass with cool blue accents (**Light**, default) and a deep maritime dark counterpart (**Twilight**), original scalable SVG artwork, a GTK4 **Nautical Control Center** (`nautical-settings`), privacy-first opt-in clipboard history, an X11 SDDM Qt6 greeter defaulting to Hyprland Wayland, and a matching Openbox + `tint2` + `xcompmgr` X11 fallback session for low-GPU VMs.

## Installer & Locale Integration

- **Locale**: No fixed `LANG` or `LC_ALL` is hardcoded in Hyprland, `environment.d`, or Openbox; the system locale chosen during install (`/etc/locale.conf`) is inherited cleanly.
- **Keyboard Layout**: `hyprland.lua` loads installer keyboard choices via `local ok, keyboard = pcall(dofile, "/etc/nautical/keyboard.lua")` with fallback `{ layout = "us", variant = "" }`. Openbox `autostart` also mirrors `/etc/nautical/keyboard.lua` via `setxkbmap` when present.
- **First-Login Welcome**: Both Hyprland (`hl.on("hyprland.start", ...)`) and Openbox (`autostart`) invoke `nautical-launch-ui --welcome-once` after startup (silent no-op if `/usr/bin/nautical-ui` is absent).
- **Installed OS Cleanliness**: No `/usr/bin/nautical-install` launcher or installer desktop shortcut is shipped in the installed OS overlay, and no duplicate launcher for `org.nautical.Assistant` is created.

## Nautical Control Center

Press **Super + ,** to open Settings or run `nautical-settings`. The Python GTK4 app runs as the signed-in user and works offline. Press **F1** to open the installed handbook. Use `--page` to open one of the pages below, including in an existing window.

| Page | Argument | What you can do |
| --- | --- | --- |
| Appearance | `--page appearance` | Switch between Light and Twilight, change transparency and turn on reduced motion. **Super + T** also changes theme. |
| Clipboard | `--page privacy` | Review recording status, storage mode and image capture. Clear saved items after confirmation. |
| Devices | `--page devices` | Configure displays, audio, network connections, Bluetooth and printers. Expand **Session details** to see the default browser and file manager. |
| System tools | `--page nautical` | Open diagnostics, Host overview, assistant preferences, local model setup, Recovery or the offline handbook when installed. |
| Shortcuts | `--page hotkeys` | Press **Ctrl + F** anywhere in Settings to search shortcuts. **Escape** clears an active search or closes Settings. |

To get online, choose **Devices → Connect to a network → Activate a connection**. This opens NetworkManager's `nmtui` in a visible terminal. Use **Network profiles** for the graphical editor if installed. The display editor is `nwg-displays` or `wdisplays` in Hyprland and `arandr` in Openbox. Sound, Bluetooth and printers use `pavucontrol`, `blueman-manager` and `system-config-printer`.

Nautical stores visual and clipboard preferences in `$XDG_CONFIG_HOME/nautical/desktop-settings.toml`, normally under `~/.config`. Theme selection lives in `nautical/theme.toml` in the same configuration root. Reduced motion preserves your previous animation setting.

**Super + /** and **Super + F1** show the shortcut reference for your session. Hyprland uses `/usr/share/nautical/shortcuts.toml` with nine workspaces. Openbox opens the four-workspace list in Settings. In both sessions, **Super + Return** opens a terminal. Openbox also supports **Ctrl + Alt + T**. To print the Hyprland reference from a terminal, run `nautical-shortcuts --print`.

## Clipboard history

Recording is **off by default**. On Hyprland, press **Super + V** and open Settings to enable it. Review the confirmation carefully. History can include passwords or private text. Saving images and switching to persistent storage each require confirmation.

- **Session only** stores items in `$XDG_RUNTIME_DIR/nautical/cliphist/db`. Session history lasts until the runtime directory is removed.
- **Keep after restart** uses `$XDG_STATE_HOME/nautical/cliphist/db`, normally under `~/.local/state`. Items remain until cleared.
- Turning off recording or switching modes leaves earlier entries in place. Choose **Manage or clear clipboard history → Clear history** and confirm to erase both Nautical stores. This leaves the current clipboard and any separate `~/.cache/cliphist/db` untouched.
- Openbox lacks the Wayland clipboard recorder. **Super + V** opens Clipboard privacy directly, where you can turn off recording or clear saved entries. The picker does not load a saved Wayland history in Openbox.

The service tracks its watchers in `$XDG_RUNTIME_DIR/nautical/cliphist/pids.json`. Settings checks the number of running watchers without reading their clipboard contents.

## Openbox X11 Fallback Session

Selectable from SDDM (`F1`) as **Nautical Fallback (Openbox X11)**:
- Preserves active `xcompmgr -n` compositing, `xset` blanking, `feh` sea-horizon wallpaper, `dunst` notifications, and the `polkit-gnome` authentication agent.
- Polished `tint2` top bar with **Apps** button, quick launchers (Settings, Thunar, Terminal, Network Connections, Shortcuts), multi-desktop workspace switcher (1–4), system tray, battery, clock, and **Session (Power / Lock / Logout)** button.
- Consistent `Nautical-Light` (and `Nautical-Twilight`) Openbox themes, complete desktop right-click menu (`menu.xml`), and mirrored hotkeys (`SUPER + ,` Settings, `SUPER + L` Lock via `i3lock`, `SUPER + V` Clipboard privacy, `SUPER + Return` Terminal, `SUPER + Space` Rofi, `SUPER + E` Thunar, `SUPER + /` Shortcuts, `SUPER + Esc` Power Menu).

## Running Offline Validation

```sh
python -B -m unittest discover -s tests -v
```

When packaging `overlay/` into an Arch image, apply executable permissions (`chmod 0755`) to `overlay/usr/bin/*` and `overlay/etc/skel/.config/openbox/autostart`.
