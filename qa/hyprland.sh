#!/usr/bin/env bash
# Validate the actual user Lua file on the exact compositor from the target.
set -euo pipefail
source "$(dirname "$0")/../build/vars.sh"
if [[ ${1:-} != --mounts ]]; then
    exec unshare --mount --propagation private bash "$0" --mounts
fi
mount -t tmpfs -o size=48M,nosuid,nodev tmpfs "$TARGET/tmp"
mount -t proc -o nosuid,noexec,nodev proc "$TARGET/proc"
mount --bind /dev "$TARGET/dev"
home="$TARGET/tmp/user"
mkdir -p "$home" "$TARGET/tmp/xdg"
rsync -a --chmod=D755,F644 "$SRC/desktop/overlay/etc/skel/" "$home/"
chown -R 65534:65534 "$home" "$TARGET/tmp/xdg"
chmod 700 "$home" "$TARGET/tmp/xdg"
chroot --userspec=65534:65534 "$TARGET" /usr/bin/env -i HOME=/tmp/user LANG=C.UTF-8 \
    USER=nobody PATH=/usr/bin XDG_RUNTIME_DIR=/tmp/xdg \
    Hyprland --verify-config -c /tmp/user/.config/hypr/hyprland.lua
