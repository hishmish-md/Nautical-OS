#!/usr/bin/env bash
# Foreground, disposable preview on a prepared KVM and GTK build computer.
set -euo pipefail
umask 077
base="$(cd "$(dirname "$0")" && pwd -P)"
cd "$base"
[[ $EUID != 0 ]] || { echo 'Use the unprivileged VM account.' >&2; exit 1; }
[[ -r /dev/kvm && -w /dev/kvm ]] || { echo 'KVM is unavailable in this VM account.' >&2; exit 1; }
[[ -n ${DISPLAY:-} || -n ${WAYLAND_DISPLAY:-} ]] || { echo 'Open this in a graphical desktop or WSLg.' >&2; exit 1; }
exec 9>"$base/preview.lock"
flock -n 9 || { echo 'A Nautical preview is already open. Close it before starting another.' >&2; exit 1; }

# All virtual disk and firmware writes go to temporary overlays.
export TMPDIR="$base/tmp"
mkdir -p "$TMPDIR"
args=(--window --temporary --graphics virtio)
if [[ -S /mnt/wslg/PulseServer && -n ${PULSE_SERVER:-} ]]; then
    args+=(--speakers)
fi
case ${1:-} in
    desktop)
        guest="$base/workstation"
        args+=(--ram 9216)
        echo 'Starting the isolated desktop. This session is temporary.'
        ;;
    install)
        guest="$base/installer"
        images=("$base"/media/nautical-*-complete-x86_64.iso)
        [[ ${#images[@]} == 1 && -f ${images[0]} ]] || { echo 'Expected one verified Complete ISO.' >&2; exit 1; }
        args+=(--ram 6144 --iso "${images[0]}")
        echo 'Opening the live installer with one temporary blank virtual disk.'
        ;;
    *)
        echo 'Usage: preview.sh desktop|install' >&2
        exit 2 ;;
esac
echo 'Changes disappear on shutdown. No host disks or network devices are attached.'
export GDK_BACKEND=x11
export LC_ALL=C.UTF-8
# Let flock stay alive while the graphical emulator owns the guest.
python -IB "$base/guest.py" "$guest" boot "${args[@]}"
