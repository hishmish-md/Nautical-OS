#!/usr/bin/env bash
# Optional foreground preview on the prepared builder. The VM stays offline.
set -euo pipefail
umask 077
ulimit -c 0
export PATH=/usr/bin
base=/opt/nautical/gpu-console
preview=/home/shipyard/nautical-preview
fail() { printf '%s\n' "$*" >&2; exit 1; }
[[ $EUID -ne 0 && $(id -un) == shipyard ]] || fail 'Use the unprivileged preview account.'
[[ $# == 1 && ( $1 == light || $1 == full ) ]] || fail 'Choose light or full.'
[[ -c /dev/dxg && -x /usr/lib/wsl/lib/nvidia-smi ]] || fail 'WSL GPU access is unavailable.'
[[ -x $base/bin/console && -x $base/bin/session && -x /usr/bin/bwrap && -d $base/models/$1 ]] ||
    fail 'The console or the selected local payload is missing.'
cd "$preview"
exec 9>preview.lock
flock -n 9 || fail 'Close the open Nautical VM or GPU console first.'
echo 'This session uses the real NVIDIA GPU. It cannot access the VM or administer Windows.'
echo 'The model stays loaded until you exit. Use /quit to finish.'
# A foreground parent owns the lock while bwrap closes inherited descriptors.
# Nothing on the host is writable here except the WSL GPU device.
term=xterm-256color
if [[ -n ${NO_COLOR+x} || ${TERM:-} == dumb ]]; then term=dumb; fi
/usr/bin/bwrap --unshare-all --die-with-parent --new-session --cap-drop ALL \
    --hostname nautical-sandbox --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/bin /sbin \
    --symlink usr/lib /lib --symlink usr/lib /lib64 \
    --ro-bind "$base/etc" /etc --ro-bind "$base/bin" /lab \
    --ro-bind /opt/nautical/runtime /opt/nautical/runtime \
    --ro-bind "$base/models/$1" "/var/lib/nautical/models/$1" \
    --ro-bind /var/lib/pacman/local /var/lib/pacman/local \
    --proc /proc --ro-bind /sys /sys --dev /dev --dev-bind /dev/dxg /dev/dxg \
    --tmpfs /dev/shm --tmpfs /run --tmpfs /tmp --tmpfs /home/pilot \
    --setenv HOME /home/pilot --setenv USER pilot --setenv LOGNAME pilot \
    --setenv LC_ALL C.UTF-8 --setenv TERM "$term" \
    --setenv PATH /usr/bin:/usr/lib/wsl/lib --setenv LD_LIBRARY_PATH /usr/lib/wsl/lib \
    --setenv TRITON_LIBCUDA_PATH /usr/lib/wsl/lib \
    --setenv VLLM_HOST_IP 127.0.0.1 --setenv VLLM_NO_USAGE_STATS 1 \
    --setenv CUDA_VISIBLE_DEVICES 0 --setenv OMP_NUM_THREADS 4 \
    --setenv HF_HUB_OFFLINE 1 --setenv HF_HUB_DISABLE_TELEMETRY 1 \
    --setenv DO_NOT_TRACK 1 --setenv PYTHONDONTWRITEBYTECODE 1 \
    --chdir /home/pilot -- /lab/session "$1"
