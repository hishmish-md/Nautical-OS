# Manual Opt-In AUR Review Guide

AUR (Arch User Repository) packages are community-submitted build recipes
(`PKGBUILD` files), **not** official Arch Linux binary packages. Because
`makepkg` executes `PKGBUILD` as a `bash` script with your user privileges,
unreviewed AUR recipes are untrusted code.

## Opt-In Model
AUR review is **disabled by default**. To enable it for your non-root user:

```sh
nautical-workbench aur opt-in
```

This writes a per-user state file at:
`$XDG_CONFIG_HOME/nautical-workbench/aur-opt-in` (typically
`~/.config/nautical-workbench/aur-opt-in`).

To disable it again at any time:
```sh
nautical-workbench aur opt-out
```

Alternatively, you can pass `--opt-in` on a single `aur review` command.

## Read-Only PKGBUILD Inspection
From a **local interactive terminal** as a **non-root user**:

```sh
nautical-workbench aur review <package-name>
```

What `nautical-workbench` enforces:
1. Refuses to run as `root` (UID 0).
2. Refuses to run outside a local TTY (pipes, background daemons, SSH).
3. Strictly validates `<package-name>` (`[a-z0-9][a-z0-9@._+-]{0,63}`, no `..`).
4. Fetches only `https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=<name>`
   using `curl --disable` (no user `.curlrc`), HTTPS-only, TLS 1.2+, zero
   redirects, 10s connect timeout, 20s total timeout, and a 256 KiB size cap.
5. Renders ASCII/Unicode control characters and BiDi overrides harmlessly.
6. Never executes or installs downloaded code.

## Comparing Recipe, Git History, and Sources Before Building
`aur review` is only the first quick look. Before building any AUR package:

1. **Clone the AUR git repository into a clean working directory:**
   ```sh
   git clone https://aur.archlinux.org/<pkg>.git
   cd <pkg>
   ```
2. **Inspect git history and recent changes:**
   ```sh
   git log -p -n 5
   diff -u PKGBUILD <(git show HEAD~1:PKGBUILD)
   ```
3. **Inspect every file in the repository** (including `.install` scripts,
   systemd units, desktop entries, patches, and `.SRCINFO`):
   ```sh
   ls -la
   cat .SRCINFO
   ```
4. **Verify upstream sources and integrity:**
   - Check that `url=` and `source=()` point to the official upstream project.
   - Verify `sha256sums` / `b2sums` (be skeptical of `SKIP` entries).
   - Verify `validpgpkeys` against upstream's published signing keys.
5. **Build manually as a non-root user with standard `makepkg`:**
   ```sh
   makepkg -s
   tar -tf *.pkg.tar.*
   sudo pacman -U <reviewed-package>.pkg.tar.zst
   ```
