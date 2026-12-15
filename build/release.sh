#!/usr/bin/env bash
# One foreground build on a dedicated Arch builder. Never writes an OS disk.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
cd "$SRC"
mode=${1:-desktop}
case "$mode" in
    desktop|complete|both) ;;
    *) echo "Usage: build/release.sh desktop|complete|both" >&2; exit 2 ;;
esac
export BUILD_USER=${BUILD_USER:-shipyard}
export NAUTICAL_PKGREL=${NAUTICAL_PKGREL:-1}
if [[ -z ${NAUTICAL_REVISION:-} && -e .git ]] && git diff --quiet HEAD && [[ -z $(git ls-files --others --exclude-standard) ]]; then
    export NAUTICAL_REVISION=$(git rev-parse HEAD)
fi
[[ $NAUTICAL_PKGREL =~ ^[1-9][0-9]*$ && $(id -u "$BUILD_USER") != 0 ]]
mkdir -p "$WORK"
exec 9>"$WORK/release.lock"
flock -n 9 || { echo "A release build already owns this work directory" >&2; exit 1; }
catalog profile
if [[ $mode != desktop ]]; then
    catalog profile --complete >/dev/null
    for role in light full; do
        for f in "$PAYLOAD/models/$role.sha256" "$PAYLOAD/models/$role.sha256.sig" \
                 "$PAYLOAD/models/$role.gguf" "$PAYLOAD/models/$role/nautical-model.json"; do
            test -s "$f" || { echo "Stage both model exports first. Missing $f" >&2; exit 1; }
        done
    done
    if [[ ! -s "$PAYLOAD/runtime/runtime.sfs" ]]; then bash build/gpu-runtime.sh; fi
fi
if catalog modules | grep -x voice >/dev/null && [[ ! -s $ASSETS/ggml-base.en.bin || ! -s $ASSETS/WHISPER-LICENSE ]]; then
    bash build/voice.sh
fi
if [[ -z ${NAUTICAL_CALAMARES:-} ]]; then
    bash build/calamares.sh
    NAUTICAL_CALAMARES=$(cat "$WORK/calamares.last")
fi
[[ -f $NAUTICAL_CALAMARES && ! -L $NAUTICAL_CALAMARES ]]
[[ $(pacman -Qqp "$NAUTICAL_CALAMARES") == nautical-calamares ]]
bsdtar -xOf "$NAUTICAL_CALAMARES" usr/lib/calamares/nautical-disk-guard | grep -Fx 'dedicated-disk-v2'
bash build/target-root.sh
bash build/compile.sh
bash build/packages.sh "$NAUTICAL_CALAMARES"
bash build/target-image.sh
for kind in desktop complete; do
    [[ $mode == both || $mode == "$kind" ]] || continue
    bash build/image.sh "$kind"
    bash qa/verify-image.sh "$OUT/nautical-$V-$kind-x86_64.iso"
done
printf '\nBuild and verification finished in %s\n' "$OUT"
