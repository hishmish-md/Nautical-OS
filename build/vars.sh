#!/usr/bin/env bash
# Source from a build script. Never point at a live system.
[[ $EUID == 0 && $(uname -m) == x86_64 ]] || { echo 'Use a disposable x86_64 Arch builder as root.' >&2; exit 1; }
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
WORK="$(realpath -m "${NAUTICAL_WORK:-/var/tmp/nautical-build}")"
[[ "$WORK" =~ ^/[a-zA-Z0-9._/-]+/[a-zA-Z0-9._-]+$ && $WORK != /usr/* && $WORK != /etc/* && $WORK != /dev/* ]] || { echo 'Unsafe work directory' >&2; exit 1; }
export NAUTICAL_PROFILE="${NAUTICAL_PROFILE:-standard}"
catalog() { python -IB "$SRC/packaging/catalog.py" "$@"; }
base_id=$(catalog template)
TARGET="$WORK/roots/$base_id"
ASSETS="${NAUTICAL_ASSETS:-$WORK/assets}"
OUT="$WORK/out"
PAYLOAD="$WORK/payload/nautical"
LOCAL_REPO="$WORK/repo"
V=$(catalog version)
export LC_ALL=C.UTF-8
