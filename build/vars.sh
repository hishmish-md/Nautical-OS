#!/usr/bin/env bash
# Source from a build script. Never point at a live system.
[[ $EUID == 0 && $(uname -m) == x86_64 ]] || { echo 'Use a disposable x86_64 Arch builder as root.' >&2; exit 1; }
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
WORK="$(realpath -m "${NAUTICAL_WORK:-/var/tmp/nautical-build}")"
[[ "$WORK" =~ ^/[a-zA-Z0-9._/-]+/[a-zA-Z0-9._-]+$ && $WORK != /usr/* && $WORK != /etc/* && $WORK != /dev/* ]] || { echo 'Unsafe work directory' >&2; exit 1; }
base_id=$(cat "$SRC"/config/packages/{base,target}.txt "$SRC/desktop/packages.txt" | sha256sum | cut -c1-12)
TARGET="$WORK/roots/$base_id"
ASSETS="${NAUTICAL_ASSETS:-$WORK/assets}"
OUT="$WORK/out"
PAYLOAD="$WORK/payload/nautical"
LOCAL_REPO="$WORK/repo"
V=$(awk -F'"' '/^version =/ {print $2;exit}' "$SRC/config/project.toml")
export LC_ALL=C.UTF-8
