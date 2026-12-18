#!/usr/bin/env bash
# Populate the live filesystem staging directory from any host checkout.
set -euo pipefail
[[ $# == 1 && -d $1 ]] || { echo 'Usage: apply-overlay.sh <staged-live-root>' >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd -P)
live=$(realpath -e -- "$1")
[[ "$live" != / && "$live" != /etc && "$live" != /usr && ! -e "$live/proc/self" ]] ||
    { echo 'Refusing a running system as staging directory.' >&2; exit 2; }
source_mark="$here/../desktop/overlay/usr/share/nautical/brand/nautical-star.svg"
source_starfield="$here/../desktop/overlay/usr/share/nautical/wallpapers/nautical-twilight.jpg"
[[ -s "$source_mark" ]] || { echo 'Missing the Nautical desktop mark.' >&2; exit 1; }
[[ -s "$source_starfield" ]] || { echo 'Missing the Nautical starfield wallpaper.' >&2; exit 1; }

cd "$here/overlay"
while IFS= read -r -d '' entry; do
    # A Python test run in the checkout may leave a __pycache__ directory.
    case "$entry" in
        ./usr/bin/nautical-install|./usr/lib/nautical-installer/start|./usr/lib/nautical-installer/eligible) mode=755 ;;
        ./etc/sudoers.d/20-nautical-installer) mode=440 ;;
        */__pycache__/*|*.pyc) continue ;;
        *) mode=644 ;;
    esac
    path="$live/${entry#./}"
    [[ "$(realpath -m -- "$path")" == "$live/"* ]] ||
        { echo 'Refusing a path outside the staged filesystem.' >&2; exit 1; }
    install -Dm"$mode" -- "$entry" "$path"
done < <(find . -type f -print0)
install -Dm644 "$source_mark" "$live/etc/calamares/branding/nautical/mark.svg"
install -Dm644 "$source_starfield" "$live/etc/calamares/branding/nautical/starfield.jpg"
if command -v visudo >/dev/null; then
    visudo -cf "$live/etc/sudoers.d/20-nautical-installer"
fi
