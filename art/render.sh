#!/bin/sh
# Nautical OS — Build-time asset renderer for art/
# Usage: ./art/render.sh DESTDIR
#
# Renders GRUB theme PNGs from source SVGs into:
#   $DESTDIR/usr/share/grub/themes/nautical/
# Optionally compiles a 28px title font via grub-mkfont from /usr/share/fonts,
# falling back cleanly to GRUB's stock Unicode font (Unifont Regular 16) if
# grub-mkfont or a host font is unavailable.
#
# This script never edits bootloader configs, kernel files, or host paths
# outside DESTDIR.

set -eu

usage() {
    cat <<'EOF'
Usage: render.sh DESTDIR

Render Nautical OS GRUB theme PNG assets into DESTDIR using rsvg-convert.

Environment variables:
  RSVG_CONVERT    Path to rsvg-convert (default: rsvg-convert)
  GRUB_MKFONT     Path to grub-mkfont (default: grub-mkfont)
  FONT_DIR        System font root to search (default: /usr/share/fonts)
  RENDER_PREVIEWS Set to 1 to also render banner/icon PNG previews into
                  DESTDIR/usr/share/nautical/art-previews/
EOF
}

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    usage
    exit 0
fi

if [ $# -ne 1 ] || [ -z "${1:-}" ]; then
    usage >&2
    exit 2
fi

DESTDIR="$1"
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
THEME_SRC="$SCRIPT_DIR/overlay/usr/share/grub/themes/nautical"
SVG_SRC="$THEME_SRC/src"
THEME_OUT="$DESTDIR/usr/share/grub/themes/nautical"

RSVG_CONVERT="${RSVG_CONVERT:-rsvg-convert}"
GRUB_MKFONT="${GRUB_MKFONT:-grub-mkfont}"
FONT_DIR="${FONT_DIR:-/usr/share/fonts}"

if ! command -v "$RSVG_CONVERT" >/dev/null 2>&1; then
    printf 'render.sh: error: %s not found in PATH\n' "$RSVG_CONVERT" >&2
    exit 1
fi

if [ ! -f "$THEME_SRC/theme.txt" ] || [ ! -d "$SVG_SRC" ]; then
    printf 'render.sh: error: GRUB theme sources not found under %s\n' "$THEME_SRC" >&2
    exit 1
fi

mkdir -p "$THEME_OUT"

# Install theme.txt if destination differs from source
if [ "$THEME_SRC/theme.txt" != "$THEME_OUT/theme.txt" ]; then
    cp "$THEME_SRC/theme.txt" "$THEME_OUT/theme.txt"
fi

render_svg() {
    name="$1"
    width="$2"
    height="$3"
    in_file="$SVG_SRC/$name.svg"
    out_file="$THEME_OUT/$name.png"
    if [ ! -f "$in_file" ]; then
        printf 'render.sh: error: missing source SVG %s\n' "$in_file" >&2
        exit 1
    fi
    "$RSVG_CONVERT" -w "$width" -h "$height" -o "$out_file" "$in_file"
}

# Canvas background (prefer heic1215a-rendered starfield PNG; fall back to SVG) and Navigation Star mark
if [ -f "$SCRIPT_DIR/grub-background.png" ]; then
    cp "$SCRIPT_DIR/grub-background.png" "$THEME_OUT/background.png"
else
    render_svg background 1920 1080
fi
render_svg star 56 56

# 9-slice boot menu panel
for slice in nw n ne w c e sw s se; do
    render_svg "boot_menu_$slice" 12 12
done

# 3-slice selected row highlight
for slice in w c e; do
    render_svg "select_$slice" 12 40
done

# 3-slice scrollbar thumb
render_svg scrollbar_thumb_n 8 6
render_svg scrollbar_thumb_c 8 8
render_svg scrollbar_thumb_s 8 6

# 9-slice GRUB terminal / editor box
for slice in nw n ne w c e sw s se; do
    render_svg "terminal_box_$slice" 10 10
done

# Optional 28px title font via grub-mkfont; simple fallback to stock Unifont if missing
find_title_font() {
    for candidate in \
        "$FONT_DIR/TTF/IBMPlexSans-Bold.ttf" \
        "$FONT_DIR/ibm-plex/IBMPlexSans-Bold.ttf" \
        "$FONT_DIR/truetype/inter/Inter-Bold.ttf" \
        "$FONT_DIR/opentype/inter/Inter-Bold.otf" \
        "$FONT_DIR/TTF/DejaVuSans-Bold.ttf" \
        "$FONT_DIR/truetype/dejavu/DejaVuSans-Bold.ttf" \
        "$FONT_DIR/dejavu/DejaVuSans-Bold.ttf" \
        "$FONT_DIR/noto/NotoSans-Bold.ttf" \
        "$FONT_DIR/truetype/noto/NotoSans-Bold.ttf" \
        "$FONT_DIR/liberation/LiberationSans-Bold.ttf" \
        "$FONT_DIR/truetype/liberation/LiberationSans-Bold.ttf" \
        "$FONT_DIR/gnu-free/FreeSansBold.ttf" \
        "$FONT_DIR/truetype/freefont/FreeSansBold.ttf"
    do
        if [ -f "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    if [ -d "$FONT_DIR" ]; then
        found="$(find "$FONT_DIR" -type f \( -name 'IBMPlexSans-Bold.ttf' -o -name 'DejaVuSans-Bold.ttf' -o -name 'NotoSans-Bold.ttf' -o -name 'Inter-Bold.ttf' -o -name 'LiberationSans-Bold.ttf' \) 2>/dev/null | head -n 1 || true)"
        if [ -n "$found" ]; then
            printf '%s\n' "$found"
            return 0
        fi
    fi
    return 1
}

if command -v "$GRUB_MKFONT" >/dev/null 2>&1; then
    if FONT_SRC="$(find_title_font)"; then
        if "$GRUB_MKFONT" \
            --output="$THEME_OUT/nautical-title-28.pf2" \
            --name="Nautical Title 28" \
            --size=28 \
            "$FONT_SRC" >/dev/null 2>&1; then
            printf 'render.sh: built title font from %s\n' "$FONT_SRC"
        else
            printf 'render.sh: notice: grub-mkfont failed; GRUB will fall back to Unifont Regular 16\n' >&2
            rm -f "$THEME_OUT/nautical-title-28.pf2"
        fi
    else
        printf 'render.sh: notice: no bold sans font found under %s; GRUB will fall back to Unifont Regular 16\n' "$FONT_DIR" >&2
    fi
else
    printf 'render.sh: notice: %s not found; GRUB will fall back to Unifont Regular 16\n' "$GRUB_MKFONT" >&2
fi

# Optional README banner & icon preview PNGs
if [ "${RENDER_PREVIEWS:-0}" = "1" ]; then
    PREVIEW_OUT="$DESTDIR/usr/share/nautical/art-previews"
    mkdir -p "$PREVIEW_OUT"
    if [ -f "$SCRIPT_DIR/nautical-banner.svg" ]; then
        "$RSVG_CONVERT" -w 1280 -h 360 -o "$PREVIEW_OUT/nautical-banner.png" "$SCRIPT_DIR/nautical-banner.svg"
    fi
    if [ -f "$SCRIPT_DIR/nautical-icon.svg" ]; then
        "$RSVG_CONVERT" -w 256 -h 256 -o "$PREVIEW_OUT/nautical-icon.png" "$SCRIPT_DIR/nautical-icon.svg"
    fi
fi

printf 'render.sh: rendered Nautical GRUB theme assets into %s\n' "$THEME_OUT"
