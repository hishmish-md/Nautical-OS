# Nautical OS — `art/`

![Nautical OS Banner](nautical-banner.svg)

Polished visual identity assets for **Nautical OS**: boot theme (GRUB2), opt-in terminal identity (Fastfetch + gentle text graphics), and local repository branding (`nautical-banner.svg` and `nautical-icon.svg`).

All tokens and geometry are coordinated read-only with `desktop/overlay/usr/share/nautical/{brand,wallpapers,themes}` around the **Twilight Horizon** aesthetic: deep maritime twilight over sea, crisp white horizon seam, sunlit translucent cloud veils, and the Polaris Echo navigation star mark.

---

## Design Tokens (Coordinated with `twilight.toml`)

| Token | Hex | Role |
|---|---|---|
| Deep Sky / Canvas | `#050B18` → `#11284B` → `#29649E` | Twilight sky backdrop |
| Ocean Plane | `#1D4E89` → `#0A1B36` → `#040A17` | Calm twilight sea |
| White Horizon | `#FFFFFF` / `#E0F2FE` | Luminous horizon seam & ripples |
| Sunlit Cloud Veil | `#F8FBFF` / `#FEF3C7` (translucent) | Soft backlit horizon clouds |
| Panel Surface | `#071224` (86% alpha) | High-contrast dark boot menu card |
| Active Highlight | `#16355B` + `#38BDF8` bar | Selected boot entry row |
| Foreground Text | `#F8FBFF` / `#CBD5E1` | Crisp legible text on dark surfaces |
| Accent Sky | `#38BDF8` / `#7DD3FC` | Progress fill, scrollbar, borders |

---

## Contents

```text
art/
├── README.md
├── nautical-banner.svg                              # 1280x360 README header banner
├── nautical-icon.svg                                # 256x256 standalone medallion icon
├── render.sh                                        # Build-time SVG -> PNG renderer (rsvg-convert)
├── check.sh                                         # Static sanity checks (LF, SVG, theme, JSONC)
└── overlay/
    ├── etc/skel/.config/fastfetch/
    │   ├── config.jsonc                             # Opt-in Fastfetch theme (never autostarted)
    │   └── logo.txt                                 # Polaris Echo in three-color ASCII
    └── usr/share/
        ├── grub/themes/nautical/
        │   ├── theme.txt                            # GRUB2 theme definition
        │   └── src/                                 # 26 source SVGs (background, star, 9/3-slices)
        └── nautical/terminal/
            └── nautical-banner.txt                  # Opt-in plain UTF-8 terminal crest
```

---

## 1. GRUB2 Theme

- **Install path**: `/usr/share/grub/themes/nautical/theme.txt`
- **Resolutions**: Responsive percentage + offset layout verified for both **1024×768 (4:3)** and **1920×1080 (16:9)**. `background.png` (`1920×1080`) uses `desktop-image-scale-method: "crop"` with centered focal geometry so neither aspect ratio stretches or clips the horizon.
- **Non-English & Unicode labels**: Uses GRUB's stock Unicode font (`Unifont Regular 16`) for menu rows, progress bar, terminal box, and navigation hints, plus GRUB's built-in localized macros (`@TIMEOUT_NOTIFICATION_MIDDLE@` and `@KEYMAP_MIDDLE@`).
- **Title font**: Uses `Nautical Title 28` when compiled at build time via `grub-mkfont` from `/usr/share/fonts`, and falls back cleanly to `Unifont Regular 16` if `grub-mkfont` or a host font is unavailable.
- **No bootloader/kernel/installer edits**: This directory ships only theme assets. Enable the theme in your own GRUB configuration with:

```sh
GRUB_THEME="/usr/share/grub/themes/nautical/theme.txt"
```

### Build-Time Rendering (`render.sh`)

Run `art/render.sh DESTDIR` during package build to rasterize all GRUB PNGs using `rsvg-convert` (from `librsvg`):

```sh
./art/render.sh "$DESTDIR"
```

Optional environment variables:

- `RSVG_CONVERT` — override `rsvg-convert` binary path.
- `GRUB_MKFONT` — override `grub-mkfont` binary path (optional; falls back to stock `Unifont Regular 16` if missing).
- `FONT_DIR` — host font directory to scan for a bold sans-serif title font (default: `/usr/share/fonts`).
- `RENDER_PREVIEWS=1` — also render `nautical-banner.png` (`1280×360`) and `nautical-icon.png` (`256×256`) into `$DESTDIR/usr/share/nautical/art-previews/`.

---

## 2. Terminal Identity (Opt-In Only)

- `/etc/skel/.config/fastfetch/config.jsonc` and `/etc/skel/.config/fastfetch/logo.txt` display a three-color ASCII version of the [Nautical navigation star](nautical-icon.svg) when you run `fastfetch` in a new account. Existing accounts can preview it from the repository with `fastfetch --file art/overlay/etc/skel/.config/fastfetch/logo.txt`. Keep any personal configuration when updating the logo.
- `/usr/share/nautical/terminal/nautical-banner.txt` provides a plain UTF-8 text crest without ANSI escape codes.
- **Never autostarted**: No `.bashrc`, `.zshrc`, `.profile`, or `/etc/profile.d` hooks are included. Users invoke `fastfetch` manually when desired.

---

## 3. Repository Banner & Standalone Icon

- [`nautical-banner.svg`](nautical-banner.svg) (`1280×360`): Self-contained local SVG banner for project READMEs (no external fonts or URLs).
- [`nautical-icon.svg`](nautical-icon.svg) (`256×256`): Polaris Echo, a four-point outline and a floating inner star, coordinated with `desktop/overlay/usr/share/nautical/brand/nautical-star.svg`.

---

## 4. Packaging & Verification

To stage `art/` into a package root `$DESTDIR`:

```sh
cp -a art/overlay/. "$DESTDIR/"
./art/render.sh "$DESTDIR"
# Optionally remove build-time SVG sources from the installed package:
rm -rf "$DESTDIR/usr/share/grub/themes/nautical/src"
```

Run sanity checks (Unix LF endings, XML/SVG attribute validation, GRUB `theme.txt` reference completeness, Fastfetch JSONC syntax, `sh -n`, and scope/non-autostart guards):

```sh
./art/check.sh
```

All files are plain text/SVG with Unix LF (`\n`) line endings and are completely reversible by removing `art/` or uninstalling the staged overlay files.
