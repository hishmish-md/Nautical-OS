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
if [[ ! -s "$ASSETS/ggml-base.en.bin" ]]; then echo 'Missing offline voice assets' >&2; exit 1; fi
printf '%s  %s\n' a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002 "$ASSETS/ggml-base.en.bin" | sha256sum -c -
runuser -u "$BUILD_USER" -- python "$SRC/packaging/stage.py" \
  "$pkgdir" "$userhome/nautical" "$KEYRING" "$ASSETS" "$V" "$pkgrel"
printf '%s\n' "$pkgdir" > "$WORK/packages.last"
calamares=${1:?Pass a built, guarded nautical-calamares package}
bash "$SRC/build/repo.sh" "$calamares" "$pkgdir"/*/*.pkg.tar.zst
