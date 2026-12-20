#!/usr/bin/env bash
# Compose in a private mount namespace. The clean template stays read-only.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
source "$SRC/build/signing.sh"
if [[ ${1:-} != --private-mounts ]]; then
    exec unshare --mount --propagation private bash "$0" --private-mounts
fi
[[ -f "$WORK/$base_id.template.done" && -s "$LOCAL_REPO/nautical.db.sig" ]]
sign_init
job=$(mktemp -d "$WORK/system.XXXXXX")
root="$job/root"
mkdir -p "$job/"{changes,overlay,root,payload}
printf '%s\n' "$job" > "$WORK/system.last"
mount -t overlay overlay -o "lowerdir=$TARGET,upperdir=$job/changes,workdir=$job/overlay" "$root"
trap 'umount "$root"' EXIT
test "$(findmnt -nro FSTYPE --target "$root")" = overlay
mapfile -t packages < <(catalog packages)
(( ${#packages[@]} > 0 ))
# Equal version numbers in independent workspaces can refer to distinct
# signed packages. Resolve project packages in this fresh overlay's cache.
# The base template can still use the shared cache for upstream Arch packages.
pacstrap -G -M -C "$WORK/pacman.conf" "$root" "${packages[@]}"
if [[ -f "$ASSETS/papirus-folders/papirus-folders" && -d "$root/usr/share/icons/Papirus-Dark" ]]; then
    printf '%s  %s\n' b30a6848a00690302accffc050549218b0b114d3178b28bd3a16891817821b06 \
        "$ASSETS/papirus-folders/papirus-folders" | sha256sum -c -
    if [[ -d "$root/usr/share/icons/Papirus-Light" ]]; then
        bash "$ASSETS/papirus-folders/papirus-folders" -o -C blue -t "$root/usr/share/icons/Papirus-Light"
    fi
    bash "$ASSETS/papirus-folders/papirus-folders" -o -C nordic -t "$root/usr/share/icons/Papirus-Dark"
    if [[ -x "$root/usr/bin/gtk-update-icon-cache" ]]; then
        for theme_dir in Papirus Papirus-Dark Papirus-Light; do
            if [[ -f "$root/usr/share/icons/$theme_dir/index.theme" ]]; then
                arch-chroot "$root" gtk-update-icon-cache -f -t "/usr/share/icons/$theme_dir" || true
            fi
        done
    fi
fi
if [[ -e "$root/etc/pacman.d/nautical.conf" ]]; then
    printf '\nInclude = /etc/pacman.d/nautical.conf\n' >> "$root/etc/pacman.conf"
fi
[[ -L "$root/etc/os-release" && -s "$root/usr/share/nautical/os-release" ]]
ln -sfn ../usr/share/nautical/os-release "$root/etc/os-release"
sed -i 's/^#ParallelDownloads/ParallelDownloads/;s/^#Color$/Color/' "$root/etc/pacman.conf"
cat > "$root/etc/pacman.d/mirrorlist" <<'EOF'
Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch
Server = https://mirror.rackspace.com/archlinux/$repo/os/$arch
EOF
cat > "$root/etc/issue" <<'EOF'
Nautical  \r  \l

EOF
sed -i 's/^#en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' "$root/etc/locale.gen"
printf 'LANG=en_US.UTF-8\n' > "$root/etc/locale.conf"
arch-chroot "$root" locale-gen
cat > "$root/etc/security/faillock.conf" <<'EOF'
# Nautical OS — Relaxed faillock thresholds (WATCH-02).
# Prevents accidental US/Arabic layout typos from silently locking out sudo
# while preserving brute-force protection.
deny = 8
fail_interval = 300
unlock_time = 120
EOF
for service in sddm NetworkManager bluetooth systemd-timesyncd nautical-session-default; do
    systemctl --root "$root" enable "$service.service"
done
# Both packaged open modules support kernel suspend notifications. Do not
# invoke the older /proc mechanism as well on freshly installed machines.
systemctl --root "$root" disable nvidia-{suspend,resume,hibernate,suspend-then-hibernate}.service
systemctl --root "$root" enable fstrim.timer
for user_unit in nautical-model.service nautical-model-idle.timer llama-server.service nautical-diagnostics.timer swaync.service; do
    if [[ -f "$root/usr/lib/systemd/user/$user_unit" ]]; then
        systemctl --root "$root" --global preset "$user_unit"
    fi
done
systemctl --root "$root" set-default graphical.target
# Cache only installed Nautical packages. Re-sign the smaller local database.
offline="$root/usr/share/nautical/repo"
install -dm755 "$offline"
# Signed packages were checked by pacstrap using the builder trust database.
# Query only the local package database before the new system creates its keys.
printf '[options]\nArchitecture = auto\n' > "$job/local.conf"
local_db=(pacman --config "$job/local.conf" --root "$root" --dbpath "$root/var/lib/pacman")
for pkg in "${packages[@]}"; do
    # Match the exact package/version to avoid including similarly named components.
    version=$("${local_db[@]}" -Q "$pkg" | cut -d' ' -f2)
    matches=("$LOCAL_REPO/$pkg-$version-"*.pkg.tar.zst)
    [[ ${#matches[@]} == 1 && -f ${matches[0]} ]]
    cp -p "${matches[0]}" "${matches[0]}.sig" "$offline/"
done
(
    cd "$offline"
    GNUPGHOME="$SIGN_HOME" repo-add -s -k "$KEY" --include-sigs nautical.db.tar.gz ./*.pkg.tar.zst
    sign_gpg --verify nautical.db.sig nautical.db
    # Offline updates use the installed-only database to keep Calamares out
    # of the installed cache. The full media repo also carries live packages.
    for archive in nautical.{db,files}.tar.gz; do
        gpgv --keyring "$KEYRING/nautical.gpg" "$archive.sig" "$archive"
        install -m644 "$archive" "$archive.sig" "$job/payload/"
    done
)
# Do not preserve any temporary machine identifiers, trust secrets or host logs.
for d in etc/pacman.d/gnupg var/lib/pacman/sync var/cache/pacman/pkg var/log/journal var/lib/systemd/random-seed; do
    if [[ -e $root/$d ]]; then
        [[ $(realpath -m "$root/$d") == "$root/"* ]]
        find "$root/$d" -xdev -mindepth 1 -delete
    fi
done
# Keep the exact public database snapshot used to build this root. This also
# makes pacman -Q and local package discovery work on an offline first boot.
syncdir="$root/var/lib/pacman/sync"
install -d "$syncdir"
for name in core extra; do
    install -pm644 "$TARGET/var/lib/pacman/sync/$name.db" "$syncdir/"
done
for name in nautical.db nautical.db.sig; do
    install -pm644 "$offline/$name" "$syncdir/$name"
done
rm -f -- "$root/var/lib/systemd/random-seed" "$root/var/lib/dbus/machine-id" \
    "$root/var/log/pacman.log" "$root/root/.bash_history"
install -m444 /dev/null "$root/etc/machine-id"
printf '# Managed by NetworkManager\n' > "$root/etc/resolv.conf"
mkdir -p "$root"/{dev,sys,proc,run,boot/efi,var/lib/nautical/models,opt/nautical,etc/nautical}
printf 'none\n' > "$root/etc/nautical/model-profile"
# Abort on unintended users, keys, incomplete tool packages or child mounts.
[[ $(findmnt -nr -R -o TARGET "$root" | wc -l) == 1 ]]
[[ ! -s "$root/etc/machine-id" && ! -e "$root/usr/bin/nautical-install" ]]
[[ ! -d "$root/etc/pacman.d/gnupg/private-keys-v1.d" ]]
! grep -Eq '^(live|shipyard):' "$root/etc/passwd" || exit 1
mapfile -t programs < <(catalog programs)
for bin in grub-install snapper "${programs[@]}"; do
    test -x "$root/usr/bin/$bin" || { echo "Missing $bin" >&2; exit 1; }
done
for k in linux linux-lts; do test -s "$root/boot/vmlinuz-$k"; done
for path in "$root"/usr/lib/modules/*/pkgbase; do
    module=$(find "$(dirname "$path")" -name 'nvidia.ko*' -print -quit)
    [[ -s "$module" ]] || { echo "Missing NVIDIA driver for $path" >&2; exit 1; }
    parameters=$(modinfo -F parm "$module")
    for param in UseKernelSuspendNotifiers PreserveVideoMemoryAllocations TemporaryFilePath; do
        grep -q "^NVreg_$param:" <<< "$parameters" || {
            echo "Missing NVreg_$param support in $module" >&2
            exit 1
        }
    done
done
"${local_db[@]}" -Q > "$job/payload/packages.txt"
catalog json > "$job/payload/profile.json"
cmp "$job/payload/profile.json" "$root/usr/share/nautical/profile.json"
printf 'Installed package count: %s\n' "$(wc -l < "$job/payload/packages.txt")"
"${local_db[@]}" -Dk
mksquashfs "$root" "$job/payload/target.sfs" -noappend -no-progress \
    -comp zstd -Xcompression-level 6 -b 1M -processors 4 -mem 768M
(
    cd "$job/payload"
    sha256sum target.sfs > target.sfs.sha256
    sign_file target.sfs.sha256
)
install -d "$PAYLOAD/x86_64"
for f in "$job/payload/"*; do mv -f "$f" "$PAYLOAD/x86_64/"; done
ls -lh "$PAYLOAD/x86_64/target.sfs"
