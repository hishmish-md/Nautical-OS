# Calling `nautical-workbench` from the Nautical Launcher

Nautical Arch Linux ships `fuzzel`, `hyprland`, `kitty`, `xterm`, and `openbox`
(see `config/packages/base.txt` and `config/packages/target.txt`). This guide
explains how desktop launchers, quick-action menus, or GUI wrappers should
invoke `nautical-workbench` safely.

## 1. Non-Interactive Queries (`--json`)
For status panels, dashboard cards, or launcher action lists, call the read-only
JSON endpoints directly without a terminal:

```sh
nautical-workbench status --json
nautical-workbench catalog --json
nautical-workbench catalog --profile development --json
nautical-workbench docker status --json
nautical-workbench docker preflight --json
nautical-workbench aur status --json
```

Properties:
- Performs **zero** network access and **zero** administrative actions.
- Always exits `0` with deterministic UTF-8 JSON on stdout.
- Never fabricates tool or service states.

## 2. Interactive Terminal Actions (`kitty` / `xterm`)
Commands that display human-readable output or require a local TTY (especially
`aur review`) **must** be launched inside a local terminal emulator so the user
can read the full output and safety warnings.

Example desktop/launcher command lines:

- **Show offline workbench status in a terminal:**
  ```sh
  kitty --title "Nautical Workbench Status" --hold nautical-workbench status
  ```
- **Browse the defensive audit or hosting catalog:**
  ```sh
  kitty --title "Nautical Hosting Catalog" --hold nautical-workbench catalog --profile hosting
  ```
- **Scaffold a new starter project (prompting for a new empty directory):**
  ```sh
  kitty --title "Create Nautical Starter" sh -c '
    read -r -p "Template (rust|python|web|compose|host-demo): " tpl
    read -r -p "New empty directory path: " dir
    nautical-workbench create --template "$tpl" "$dir"
    read -r -p "Press Enter to close..." _
  '
  ```
- **Manual AUR PKGBUILD review (MUST run in a local TTY):**
  ```sh
  kitty --title "Nautical AUR Review" --hold sh -c '
    read -r -p "AUR package name to review: " pkg
    nautical-workbench aur review "$pkg"
  '
  ```
  > **Note**: Do not pipe stdout (e.g. `| less`) when launching `aur review`;
  > `nautical-workbench` requires both `stdin` and `stdout` to be attached to
  > a local TTY so untrusted recipes cannot be silently processed by background
  > scripts. The terminal's own scrollback preserves the sanitized output.

## 3. Launcher Safety Rules
- Never invoke `nautical-workbench` via `sudo`, `pkexec`, or `polkit`.
- Never pass `--opt-in` automatically on the user's behalf; let the user opt in
  explicitly after reading the untrusted-code warning.
- Never parse `aur review` output to auto-run `makepkg` or `pacman`.
