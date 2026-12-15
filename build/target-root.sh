#!/usr/bin/env bash
# Create a clean target template in a disposable directory on an Arch builder.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
cd "$SRC"
mkdir -p "$WORK"
exec > >(tee "$WORK/target-root.log") 2>&1
if [[ -f "$WORK/$base_id.template.done" ]]; then
    echo 'Matching template exists. Use a fresh NAUTICAL_WORK to refresh Arch packages.'
    exit 0
fi
if [[ -e "$TARGET" && ! -f "$WORK/$base_id.template.inprogress" ]]; then
    echo "Refusing to overwrite an unknown target $TARGET" >&2; exit 1
fi
touch "$WORK/$base_id.template.inprogress"
install -dm755 "$TARGET/etc/mkinitcpio.conf.d"
# Keep hardware autodetection out of an unrelated disposable builder.
cat > "$TARGET/etc/mkinitcpio.conf.d/00-nautical-build.conf" <<'EOF'
HOOKS=(base systemd microcode modconf block filesystems keyboard)
COMPRESSION=zstd
COMPRESSION_OPTIONS=(-3 -T3)
EOF
mapfile -t requested < <(catalog requested)
(( ${#requested[@]} > 0 ))
# Early package install hooks may consult vercmp. Request pacman first so
# those hooks can run on an empty root as well as during a full upgrade.
ordered=(pacman)
for package in "${requested[@]}"; do
    [[ "$package" == pacman ]] || ordered+=("$package")
done
pacstrap -G -M -c "$TARGET" "${ordered[@]}"
rm -f -- "$TARGET/etc/mkinitcpio.conf.d/00-nautical-build.conf"
# The installer generates both images after mounting the real target volumes.
rm -f -- "$TARGET/boot/initramfs-linux.img" "$TARGET/boot/initramfs-linux-lts.img"
pacman -Q --sysroot "$TARGET" >"$WORK/installed-packages.txt"
for kernel in linux linux-lts; do
    test -s "$TARGET/boot/vmlinuz-$kernel"
done
test -x "$TARGET/usr/bin/Hyprland"
test -x "$TARGET/usr/bin/sddm"
touch "$WORK/$base_id.template.done"
echo "Target template in $TARGET"
