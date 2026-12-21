#!/usr/bin/env bash
# Authenticate the finished ISO before any mount. Keep mounts private.
set -euo pipefail
source "$(dirname "$0")/../build/vars.sh"
if [[ ${1:-} != --private ]]; then
    exec unshare --mount --propagation private bash "$0" --private "$@"
fi
iso=$(realpath -e "${2:?Pass a signed Nautical ISO}")
[[ -f $iso ]]
alongside_build=
if [[ ${iso##*/} =~ ^nautical-([0-9]+\.[0-9]+\.[0-9]+)-([1-9][0-9]*)-alongside-x86_64\.iso$ ]]; then
    alongside_version=${BASH_REMATCH[1]}
    alongside_build=${BASH_REMATCH[2]}
    flavour=desktop
else
    [[ ${iso##*/} =~ ^nautical-[0-9]+\.[0-9]+\.[0-9]+-(desktop|complete)-x86_64\.iso$ ]]
    flavour=${BASH_REMATCH[1]}
fi
key="$WORK/keyring/nautical.gpg"
[[ -s $key && -s "$iso.sig" ]]
gpgv --keyring "$key" "$iso.sig" "$iso"
(
    cd "$(dirname "$iso")"
    [[ $(cat "$iso.sha256") == "$(sha256sum "${iso##*/}")" ]]
)
dir=$(mktemp -d "$WORK/verify.XXXXXX")
trap 'if mountpoint -q "$dir"; then umount "$dir"; fi; rmdir "$dir"' EXIT
mount -t iso9660 -o loop,ro,nodev,noexec,nosuid "$iso" "$dir"
media="$dir/nautical"
test -s "$dir/EFI/BOOT/BOOTx64.EFI" || test -s "$dir/EFI/BOOT/BOOTX64.EFI"
cmp "$WORK/signing-fingerprint.txt" "$media/signing-fingerprint.txt"
jq -e --arg flavour "$flavour" --arg signer "$(cat "$WORK/signing-fingerprint.txt")" \
    '.schema == 1 and .edition == $flavour and .signing_key == $signer' "$media/release.json" >/dev/null
if [[ -n ${NAUTICAL_REVISION:-} ]]; then
    jq -e --arg source "$NAUTICAL_REVISION" '.source == $source' "$media/release.json" >/dev/null
fi
if [[ -n ${NAUTICAL_PKGREL:-} ]]; then
    jq -e --arg v "$V" --arg profile "$NAUTICAL_PROFILE" \
        '.version == $v and .profile == $profile' "$media/release.json" >/dev/null
    awk -v expected="$V-$NAUTICAL_PKGREL" '
        $1 ~ /^nautical-/ {
            if (NF != 2 || $2 != expected || names[$1]++) bad=1
            if ($1 == "nautical-identity") found=1
        }
        END { exit (bad || !found) }
    ' "$media/x86_64/packages.txt" || {
        echo "Installed package release differs from the requested build" >&2; exit 1
    }
fi
gpgv --keyring "$key" "$media/repo/nautical.db.sig" "$media/repo/nautical.db"
for f in "$media/repo/"*.pkg.tar.zst; do
    gpgv --keyring "$key" "$f.sig" "$f"
done
live="$media/x86_64/airootfs.sfs"
root="$media/x86_64/target.sfs"
if [[ -n $alongside_build ]]; then
    jq -e --arg build "$alongside_build" --arg version "$alongside_version" \
        '.installer == "alongside-only" and (.installer_build | tostring) == $build
         and .version == $version and .profile == "standard"' "$media/release.json" >/dev/null
    # The destructive Calamares plugin must be absent, even if a config is edited.
    unsquashfs -ls "$live" | awk '
        $0 == "squashfs-root/usr/share/nautical-installer/alongside-only" { flag=1 }
        $0 == "squashfs-root/usr/lib/calamares/modules/nauticalalongside/main.py" { job=1 }
        $0 ~ /^squashfs-root\/usr\/lib\/calamares\/modules\/partition(\/|$)/ { erase=1 }
        END { exit !(flag && job && !erase) }
    ' || { echo 'Unsafe alongside-only installer contents' >&2; exit 1; }
    (cd "$media/x86_64" && sha512sum --check airootfs.sha512)
elif jq -e '.installer == "alongside-only"' "$media/release.json" >/dev/null; then
    echo 'Use the distinct alongside ISO filename for this installer' >&2
    exit 1
fi
for archive in nautical.{db,files}.tar.gz; do
    subset="$media/x86_64/$archive"
    gpgv --keyring "$key" "$subset.sig" "$subset"
    unsquashfs -cat "$root" "usr/share/nautical/repo/$archive" | cmp - "$subset"
done
# The live USB is also a diagnostics environment. Verify the actual tools on
# both filesystems before users need them for display and playback checks.
for image in "$live" "$root"; do
    for tool in firefox vulkaninfo vkcube; do
        unsquashfs -ll "$image" "usr/bin/$tool" |
            awk -v file="squashfs-root/usr/bin/$tool" '
                $NF == file && $1 ~ /^-..x/ && $3 > 0 { found=1 }
                END { exit !found }
            ' || { echo "Missing executable $tool in $image" >&2; exit 1; }
    done
done
if catalog modules | grep -x waterfox >/dev/null; then
    unsquashfs -cat "$root" usr/share/applications/waterfox.desktop |
        cmp - "$SRC/packaging/waterfox/usr/share/applications/waterfox.desktop"
    unsquashfs -cat "$root" usr/bin/waterfox | cmp - "$SRC/packaging/waterfox/usr/bin/waterfox"
    unsquashfs -ll "$root" opt/waterfox/waterfox |
        awk '$NF == "squashfs-root/opt/waterfox/waterfox" && $1 ~ /^-..x/ && $3 > 0 { ok=1 } END { exit !ok }'
fi
unsquashfs -cat "$live" usr/lib/calamares/nautical-disk-guard | grep -Fx 'dedicated-disk-v3'
unsquashfs -cat "$live" usr/share/pacman/keyrings/nautical.gpg | cmp - "$key"
unsquashfs -cat "$live" usr/share/nautical/release.json | cmp - "$media/release.json"
unsquashfs -cat "$live" usr/bin/nautical-hardware-check | python -IB -c \
    'import sys; source = sys.stdin.buffer.read(); assert source; compile(source, "nautical-hardware-check", "exec")'
unsquashfs -cat "$root" usr/share/nautical/profile.json | cmp - "$media/x86_64/profile.json"
unsquashfs -cat "$root" usr/share/nautical/source-revision | cmp - <(jq -r '.source' "$media/release.json")
unsquashfs -cat "$root" etc/passwd | awk -F: '$1=="live" || $1=="shipyard" {bad=1} $1=="root"{seen=1} END{exit bad || !seen}'
python -IB "$SRC/qa/verify-payloads.py" "$media" "$flavour" "$key"
printf 'Authenticated %s (%s bytes)\n' "${iso##*/}" "$(stat -c %s "$iso")"
