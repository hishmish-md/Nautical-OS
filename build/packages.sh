#!/usr/bin/env bash
# Build individual signed pacman packages from versioned software components.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
source "$SRC/build/signing.sh"
sign_init
: "${BUILD_USER:=shipyard}"
[[ $(id -u "$BUILD_USER") -ne 0 ]]
userhome=$(getent passwd "$BUILD_USER" | cut -d: -f6)
pkgdir=$(runuser -u "$BUILD_USER" -- mktemp -d "$userhome/packages.XXXXXX")
pkgrel=${NAUTICAL_PKGREL:-1}
[[ $pkgrel =~ ^[1-9][0-9]*$ ]]
if catalog modules | grep -x desktop >/dev/null; then
    bash "$SRC/build/cursors.sh"
    bash "$SRC/build/papirus-folders.sh"
fi
if catalog modules | grep -x waterfox >/dev/null; then
    python -IB "$SRC/packaging/waterfox.py" "$ASSETS"
fi
if catalog modules | grep -x voice >/dev/null; then
    printf '%s  %s\n' a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002 "$ASSETS/ggml-base.en.bin" | sha256sum -c -
    printf '%s  %s\n' b5d65a59060e68c4ff940e1eddfa6f94b2d68fdf58ed7f4dd57721c997e35e9d "$ASSETS/WHISPER-LICENSE" | sha256sum -c -
fi
runuser -u "$BUILD_USER" -- env NAUTICAL_PROFILE="$NAUTICAL_PROFILE" \
  NAUTICAL_REVISION="${NAUTICAL_REVISION:-unversioned}" python -B "$SRC/packaging/stage.py" \
  "$pkgdir" "$userhome/nautical" "$KEYRING" "$ASSETS" "$V" "$pkgrel"
printf '%s\n' "$pkgdir" > "$WORK/packages.last"
calamares=${1:?Pass a built, guarded nautical-calamares package}
bash "$SRC/build/repo.sh" "$calamares" "$pkgdir"/*/*.pkg.tar.zst
