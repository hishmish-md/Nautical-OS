#!/bin/sh
# Nautical OS — Sanity checks for art/ assets, SVGs, GRUB theme, and configs
# Usage: ./art/check.sh

set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
THEME_DIR="$SCRIPT_DIR/overlay/usr/share/grub/themes/nautical"
SVG_SRC="$THEME_DIR/src"
FAIL=0

pass() {
    printf '[PASS] %s\n' "$1"
}

fail() {
    printf '[FAIL] %s\n' "$1" >&2
    FAIL=1
}

# 1. Shell script syntax checks
for sh_file in "$SCRIPT_DIR/render.sh" "$SCRIPT_DIR/check.sh"; do
    if sh -n "$sh_file" 2>/dev/null; then
        pass "sh -n $sh_file"
    else
        fail "sh -n failed for $sh_file"
    fi
done

# 2. Scope & non-autostart guard (no bootloader configs, kernel/installer, or shell rc)
FORBIDDEN="$(find "$SCRIPT_DIR" -type f \( \
    -name 'grub.cfg' -o \
    -name 'grub' -o \
    -name '.bashrc' -o \
    -name '.zshrc' -o \
    -name '.profile' -o \
    -name '.bash_profile' -o \
    -name '*.desktop' \
\) 2>/dev/null || true)"
if [ -z "$FORBIDDEN" ]; then
    pass "No forbidden bootloader configs or autostart files in art/"
else
    fail "Found forbidden files in art/: $FORBIDDEN"
fi

# 3. Expected GRUB theme source SVGs exist
EXPECTED_SVGS="
background
star
boot_menu_nw boot_menu_n boot_menu_ne
boot_menu_w boot_menu_c boot_menu_e
boot_menu_sw boot_menu_s boot_menu_se
select_w select_c select_e
scrollbar_thumb_n scrollbar_thumb_c scrollbar_thumb_s
terminal_box_nw terminal_box_n terminal_box_ne
terminal_box_w terminal_box_c terminal_box_e
terminal_box_sw terminal_box_s terminal_box_se
"
MISSING_SVGS=""
for name in $EXPECTED_SVGS; do
    if [ ! -f "$SVG_SRC/$name.svg" ]; then
        MISSING_SVGS="$MISSING_SVGS $name.svg"
    fi
done
if [ -z "$MISSING_SVGS" ]; then
    pass "All 26 GRUB theme source SVGs present"
else
    fail "Missing GRUB theme source SVGs:$MISSING_SVGS"
fi

# 4. Python-backed deep checks (LF endings, SVG XML/attributes, theme.txt, JSONC)
PY_BIN=""
if command -v python3 >/dev/null 2>&1; then
    PY_BIN="python3"
elif command -v python >/dev/null 2>&1; then
    PY_BIN="python"
fi

if [ -n "$PY_BIN" ]; then
    if "$PY_BIN" - "$SCRIPT_DIR" <<'PYEOF'
import json
import os
import re
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

root = sys.argv[1]
errors = []

# A. Unix LF check across all text files (skip binary image assets)
binary_exts = (".png", ".jpg", ".jpeg", ".webp", ".ico")
for dirpath, _, filenames in os.walk(root):
    for fn in filenames:
        if fn.lower().endswith(binary_exts):
            continue
        path = os.path.join(dirpath, fn)
        with open(path, "rb") as f:
            data = f.read()
        if b"\r" in data:
            errors.append(f"CR/CRLF found in {os.path.relpath(path, root)}")

# B. SVG XML well-formedness & attribute sanity
svg_count = 0
for dirpath, _, filenames in os.walk(root):
    for fn in filenames:
        if not fn.endswith(".svg"):
            continue
        svg_count += 1
        path = os.path.join(dirpath, fn)
        rel = os.path.relpath(path, root)
        try:
            tree = ET.parse(path)
            el = tree.getroot()
        except Exception as exc:
            errors.append(f"Invalid XML in {rel}: {exc}")
            continue
        if el.tag != "{http://www.w3.org/2000/svg}svg":
            errors.append(f"Missing SVG namespace in {rel}")
        for attr in ("viewBox", "width", "height"):
            if not el.get(attr):
                errors.append(f"Missing {attr} attribute in {rel}")
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        for url in re.findall(r"https?://[^\s\"'<>]+", text):
            if url != "http://www.w3.org/2000/svg":
                errors.append(f"Unexpected external URL in {rel}: {url}")

# C. GRUB theme.txt checks
theme_path = os.path.join(root, "overlay", "usr", "share", "grub", "themes", "nautical", "theme.txt")
src_dir = os.path.join(os.path.dirname(theme_path), "src")
with open(theme_path, "r", encoding="utf-8") as f:
    theme_text = f.read()

if theme_text.count("{") != theme_text.count("}"):
    errors.append("Unbalanced braces in theme.txt")

for req in ('desktop-image: "background.png"', 'file = "star.png"', 'id = "__timeout__"', '@KEYMAP_MIDDLE@', '@TIMEOUT_NOTIFICATION_MIDDLE@', 'Unifont Regular 16'):
    if req not in theme_text:
        errors.append(f"Missing expected GRUB directive in theme.txt: {req}")

# Verify every .png reference in theme.txt maps to src/*.svg
for match in re.findall(r'"([a-zA-Z0-9_.*-]+\.png)"', theme_text):
    if "*" in match:
        prefix = match.replace("*.png", "")
        if prefix in ("boot_menu_", "terminal_box_"):
            suffixes = ("nw", "n", "ne", "w", "c", "e", "sw", "s", "se")
        elif prefix == "select_":
            suffixes = ("w", "c", "e")
        elif prefix == "scrollbar_thumb_":
            suffixes = ("n", "c", "s")
        else:
            errors.append(f"Unknown wildcard pixmap style in theme.txt: {match}")
            continue
        for s in suffixes:
            svg_p = os.path.join(src_dir, f"{prefix}{s}.svg")
            if not os.path.isfile(svg_p):
                errors.append(f"Missing source SVG for {match}: {prefix}{s}.svg")
    else:
        svg_p = os.path.join(src_dir, match[:-4] + ".svg")
        if not os.path.isfile(svg_p):
            errors.append(f"Missing source SVG for {match}")

# Check the independently packaged icons, including marks embedded in larger SVGs.
# An isolated art/ source package only contains the banner and boot theme.
repo = Path(root).parent
paths = [
    "art/nautical-banner.svg",
    "art/overlay/usr/share/grub/themes/nautical/src/star.svg",
]
if (repo / "desktop").is_dir():
    paths.extend([
        "app/packaging/org.nautical.Assistant.svg",
        "desktop/overlay/usr/share/icons/hicolor/scalable/apps/nautical-os.svg",
        "desktop/overlay/usr/share/icons/hicolor/scalable/apps/nautical-star.svg",
        "desktop/overlay/usr/share/nautical/brand/nautical-star.svg",
        "desktop/overlay/usr/share/nautical/brand/nautical-star-light.svg",
        "desktop/overlay/usr/share/nautical/brand/nautical-star-mono.svg",
        "handbook/overlay/usr/share/nautical/handbook/assets/nautical-star.svg",
        "installer/overlay/etc/calamares/branding/nautical/welcome.svg",
        "live/overlay/usr/share/nautical/live/assets/star-fallback.svg",
        "recovery/overlay/usr/share/icons/hicolor/scalable/apps/nautical-recovery.svg",
    ])

def contours(svg):
    return {p.get("d") for p in ET.parse(svg).iter("{http://www.w3.org/2000/svg}path")
            if p.get("fill-rule") == "evenodd"}

echo = contours(Path(root) / "nautical-icon.svg")
if len(echo) != 2 or None in echo:
    errors.append("Echo requires both the outer rim and inner star")
for rel in paths:
    if not echo.issubset(contours(repo / rel)):
        errors.append(f"Echo shape differs from nautical-icon.svg in {rel}")

# D. Fastfetch config.jsonc validity
ff_path = os.path.join(root, "overlay", "etc", "skel", ".config", "fastfetch", "config.jsonc")
with open(ff_path, "r", encoding="utf-8") as f:
    lines = [line for line in f if not line.lstrip().startswith("//")]
try:
    cfg = json.loads("".join(lines))
    if "logo" not in cfg or "modules" not in cfg:
        errors.append("Fastfetch config.jsonc missing logo or modules")
    logo = cfg["logo"]
    if logo.get("type") != "file" or logo.get("source") != "~/.config/fastfetch/logo.txt":
        errors.append("Fastfetch must load the per-user Nautical logo")
    with open(os.path.join(os.path.dirname(ff_path), "logo.txt"), encoding="ascii") as fh:
        star = fh.read()
    if not star.strip() or not set(re.findall(r"\$([0-9])", star)) <= set(logo["color"]):
        errors.append("Missing Fastfetch logo or unknown color slot")
    if len(star.splitlines()) != 19:
        errors.append("Expected 19 Fastfetch logo rows")
    if any(len(re.sub(r"\$[0-9]", "", line)) > 40 for line in star.splitlines()):
        errors.append("Fastfetch logo exceeds 40 columns")
except Exception as exc:
    errors.append(f"Invalid Fastfetch configuration or logo: {exc}")

if errors:
    for e in errors:
        print(f"[FAIL] {e}", file=sys.stderr)
    sys.exit(1)

print(f"[PASS] Unix LF, {svg_count} SVGs, theme.txt references, and fastfetch JSONC verified")
PYEOF
    then
        :
    else
        FAIL=1
    fi
else
    # POSIX fallback LF check if python is unavailable
    if LC_ALL=C grep -rn "$(printf '\r')" "$SCRIPT_DIR" >/dev/null 2>&1; then
        fail "CR/CRLF line endings detected"
    else
        pass "Unix LF check (POSIX fallback)"
    fi
fi

if [ "$FAIL" -ne 0 ]; then
    exit 1
fi

printf 'All art/ sanity checks passed.\n'
