#!/usr/bin/env bash
# Build a separate live root and inject an immutable offline target.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
source "$SRC/build/signing.sh"
flavour=${1:-complete}
name=$(nautical_image_name "$flavour")
case $flavour in
    preview) echo 'Developer preview only. No install payload.' ;;
    desktop) test -s "$PAYLOAD/x86_64/target.sfs.sha256" ;;
    complete)
        catalog profile --complete >/dev/null
        for item in x86_64/target.sfs.sha256 runtime/runtime.sfs.sha256 models/{light,full}.sha256; do
            test -s "$PAYLOAD/$item" || { echo "Missing $item" >&2; exit 1; }
        done ;;
    *) echo 'Usage image.sh [complete|desktop|preview]' >&2; exit 2 ;;
esac
test -f "$WORK/pacman.conf"
if [[ $flavour != preview ]]; then
    cmp "$PAYLOAD/x86_64/profile.json" <(catalog json)
fi
test -f "$LOCAL_REPO/nautical.db.sig"
sign_init
mkdir -p "$OUT" "$WORK/images"
job=$(mktemp -d "$WORK/images/$flavour.XXXXXX")
chmod 755 "$job"
profile="$job/profile"
staging="$job/work/iso/nautical"
live="$profile/airootfs"
mkdir -p "$staging" "$profile"
printf '%s\n' "$job" > "$WORK/$flavour.last"
echo "Image build directory $job"
cd "$SRC"
rsync -a --chmod=D755,F644 build/live-profile/ "$profile/"
sed -i "s/@VERSION@/$V-$flavour/g" "$profile/profiledef.sh"
install -Dm644 "$WORK/pacman.conf" "$profile/pacman.conf"
cat config/packages/{base,live,live-extra}.txt live/packages.txt | \
    sed -e 's/#.*//' -e '/^[[:space:]]*$/d' | sort -u > "$profile/packages.x86_64"
rsync -a --chmod=D755,F644 --exclude=__pycache__ --exclude='*.pyc' live/overlay/ "$live/"
bash installer/apply-overlay.sh "$live"
if [[ ${NAUTICAL_ALONGSIDE_ONLY:-0} == 1 ]]; then
    printf '%s\n' 'airootfs_image_tool_options+=("-e" "usr/lib/calamares/modules/partition")' >> "$profile/profiledef.sh"
    install -Dm644 /dev/null "$live/usr/share/nautical-installer/alongside-only"
fi
install -Dm755 installer/diagnostics/nautical-recovery-check "$live/usr/bin/nautical-recovery-check"
install -Dm755 qa/hardware/nautical-hardware-check "$live/usr/bin/nautical-hardware-check"
install -Dm644 qa/hardware/README.md "$live/usr/share/doc/nautical-hardware-check/README.md"
install -Dm755 installer/rescue/nautical-rescue "$live/usr/bin/nautical-rescue"
install -Dm644 installer/rescue/README.md "$live/usr/share/doc/nautical-rescue/README.md"
install -Dm644 desktop/overlay/usr/share/themes/Nautical-Light/openbox-3/themerc \
  "$live/usr/share/themes/Nautical-Light/openbox-3/themerc"
install -Dm644 desktop/overlay/usr/share/themes/Nautical-Twilight/openbox-3/themerc \
  "$live/usr/share/themes/Nautical-Twilight/openbox-3/themerc"
install -Dm644 desktop/overlay/usr/share/nautical/brand/nautical-star.svg \
  "$live/usr/share/icons/hicolor/scalable/apps/nautical-os.svg"
install -d "$live/root" "$live/usr/share/nautical/wallpapers" "$live/usr/share/pacman/keyrings" \
    "$live/usr/share/licenses/nautical-identity"
install -m644 "$KEYRING"/nautical* "$live/usr/share/pacman/keyrings/"
install -m644 CREDITS.md "$live/usr/share/licenses/nautical-identity/CREDITS.md"
install -m644 LICENSES/* "$live/usr/share/licenses/nautical-identity/"
if [[ -f "$ASSETS/bibata/Bibata-Modern-Ice.tar.xz" ]]; then
    python -B -c "import sys; from pathlib import Path; sys.path.insert(0, 'packaging'); from stage import stage_bibata_cursor; stage_bibata_cursor(Path(sys.argv[1]), Path(sys.argv[2]))" \
        "$ASSETS/bibata/Bibata-Modern-Ice.tar.xz" "$live/usr/share/icons"
    install -Dm644 "$ASSETS/bibata/LICENSE" "$live/usr/share/licenses/nautical-desktop/bibata/LICENSE"
fi
install -m644 desktop/overlay/usr/share/nautical/wallpapers/nautical-light.png \
    "$live/usr/share/nautical/wallpapers/nautical-light.png"
install -m644 desktop/overlay/usr/share/nautical/wallpapers/nautical-twilight.jpg \
    "$live/usr/share/nautical/wallpapers/nautical-twilight.jpg"
rsvg-convert -w 2560 -h 1440 desktop/overlay/usr/share/nautical/wallpapers/nautical-light.svg \
    -o "$live/usr/share/nautical/wallpapers/live.png"
ln -s ../usr/share/zoneinfo/UTC "$live/etc/localtime"
units="$live/etc/systemd/system"
install -d "$units/multi-user.target.wants"
for unit in NetworkManager.service; do
    ln -s "/usr/lib/systemd/system/$unit" "$units/multi-user.target.wants/$unit"
done
for f in pacman-init.service etc-pacman.d-gnupg.mount; do
    install -m644 "/usr/share/archiso/configs/releng/airootfs/etc/systemd/system/$f" "$units/"
done
ln -s ../pacman-init.service "$units/multi-user.target.wants/pacman-init.service"
# Never insert credentials, builder paths or signing material into the target.
install -m644 "$WORK/nautical-builder.asc" "$staging/"
install -m644 "$WORK/signing-fingerprint.txt" "$staging/"
cp -al "$LOCAL_REPO" "$staging/repo"
if [[ $flavour != preview ]]; then
    mkdir -p "$staging/x86_64"
    cp -al "$PAYLOAD/x86_64/." "$staging/x86_64/"
fi
if [[ $flavour == complete ]]; then
    cp -al "$PAYLOAD/models" "$PAYLOAD/runtime" "$staging/"
fi
if [[ $flavour == complete ]]; then
    for profile_name in light full; do
        install -Dm644 "$PAYLOAD/notices/$profile_name-LICENSE" "$staging/notices/$profile_name-LICENSE"
    done
fi
revision=${NAUTICAL_REVISION:-unversioned}
[[ $revision == unversioned || $revision =~ ^[a-f0-9]{40}$ ]]
jq -n --arg revision "$revision" --arg version "$V" --arg edition "$flavour" \
    --arg profile "$NAUTICAL_PROFILE" --arg signer "$KEY" \
    --arg archiso "$(pacman -Q archiso | cut -d' ' -f2)" \
    --arg built "$(date -u '+%FT%TZ')" \
    '{schema:1, version:$version, edition:$edition, profile:$profile, source:$revision,
      archiso:$archiso, built_utc:$built, signing_key:$signer}' > "$staging/release.json"
if [[ ${NAUTICAL_ALONGSIDE_ONLY:-0} == 1 ]]; then
    jq --argjson build "${NAUTICAL_INSTALLER_BUILD:-${NAUTICAL_PKGREL:-1}}" \
        '. + {installer:"alongside-only", installer_build:$build, installer_source:.source,
              installer_built_utc:.built_utc}' "$staging/release.json" >"$job/alongside.json"
    mv "$job/alongside.json" "$staging/release.json"
fi
install -Dm644 "$staging/release.json" "$live/usr/share/nautical/release.json"
mkarchiso -v -w "$job/work" -o "$job" "$profile"
if [[ $name != "nautical-$V-$flavour-x86_64.iso" ]]; then
    mv "$job/nautical-$V-$flavour-x86_64.iso" "$job/$name"
fi
test -s "$job/$name"
cd "$job"
sha256sum "$name" > "$name.sha256"
sign_file "$name"
mv "$name" "$name.sha256" "$name.sig" "$OUT/"
echo "$OUT/$name"
