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
nautical_image_name "$mode" >/dev/null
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
    # A valid signature alone can also describe an earlier dependency set.
    lock=$PAYLOAD/runtime/requirements.txt
    if [[ ! -f "$lock" || -L "$lock" ]] ||
       ! cmp -s "$SRC/packaging/runtime/gpu-requirements.txt" "$lock"; then
        echo "Runtime dependency lock mismatch. Rebuild on a clean builder with these pins." >&2
        exit 1
    fi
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
bsdtar -xOf "$NAUTICAL_CALAMARES" usr/lib/calamares/nautical-disk-guard | grep -Fx 'dedicated-disk-v3'
bash build/target-root.sh
bash build/compile.sh
bash build/packages.sh "$NAUTICAL_CALAMARES"
bash build/target-image.sh
for kind in desktop complete; do
    [[ $mode == both || $mode == "$kind" ]] || continue
    bash build/image.sh "$kind"
    bash qa/verify-image.sh "$OUT/$(nautical_image_name "$kind")"
done
if [[ $mode == both && $NAUTICAL_PROFILE == standard && -n ${NAUTICAL_REVISION:-} ]]; then
    # Generate the companion only from this pair, under the same release lock.
    # Both ISO signatures, hashes, revisions, installed profiles and versions
    # have just been verified against their embedded files above.
    source "$SRC/build/signing.sh"
    KEY=$(cat "$WORK/signing-fingerprint.txt")
    [[ $KEY =~ ^[A-F0-9]{40}$ ]]
    tmp=$(mktemp -d "$WORK/handoff.XXXXXXXX")
    for kind in desktop complete; do
        iso="$OUT/nautical-$V-$kind-x86_64.iso"
        jq -n --arg edition "$kind" --arg filename "${iso##*/}" \
            --argjson bytes "$(stat -c %s "$iso")" --arg sha256 "$(cut -d' ' -f1 "$iso.sha256")" \
            '{edition:$edition,filename:$filename,bytes:$bytes,sha256:$sha256}' >"$tmp/$kind.json"
    done
    jq -s --arg version "$V" --argjson pkgrel "$NAUTICAL_PKGREL" \
        --arg revision "$NAUTICAL_REVISION" --arg fingerprint "$KEY" \
        '{version:$version,pkgrel:$pkgrel,revision:$revision,fingerprint:$fingerprint,images:.}' \
        "$tmp/desktop.json" "$tmp/complete.json" >"$tmp/verified.json"
    python -IB docs/handoff/render.py --input "$tmp/verified.json" --output "$tmp/Start Here.html"
    install -m644 tools/verify_media.py "$tmp/verify_media.py"
    for companion in 'verified.json' 'Start Here.html' 'verify_media.py'; do
        sign_file "$tmp/$companion"
        gpgv --keyring "$KEYRING/nautical.gpg" "$tmp/$companion.sig" "$tmp/$companion"
        mv -- "$tmp/$companion" "$tmp/$companion.sig" "$OUT/"
    done
    install -m644 "$WORK/signing-fingerprint.txt" "$WORK/nautical-builder.asc" "$KEYRING/nautical.gpg" "$OUT/"
    unlink "$tmp/desktop.json"
    unlink "$tmp/complete.json"
    rmdir "$tmp"
fi
printf '\nBuild and verification finished in %s\n' "$OUT"
