#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/vars.sh"
: "${BUILD_USER:=shipyard}"
[[ $(id -u "$BUILD_USER") -ne 0 ]]
home=$(getent passwd "$BUILD_USER" | cut -d: -f6)
tmpdir=$(runuser -u "$BUILD_USER" -- mktemp -d "$home/calamares.XXXXXX")
cd "$tmpdir"
install -o "$BUILD_USER" -m644 "$SRC"/installer/package/{PKGBUILD,*.patch} .
# makepkg validates the pinned source archive and the local guard patch.
runuser -u "$BUILD_USER" -- env NAUTICAL_BUILD_JOBS="${JOBS:-4}" makepkg --noconfirm
mkdir -p "$WORK/packages"
files=(nautical-calamares-*.pkg.tar.zst)
[[ ${#files[@]} == 1 && -s ${files[0]} ]]
install -m644 "${files[0]}" "$WORK/packages/"
printf '%s/%s\n' "$WORK/packages" "${files[0]}" > "$WORK/calamares.last"
