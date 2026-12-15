#!/usr/bin/env bash
# Use a dedicated build environment. This trusts the project public key there.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
source "$SRC/build/signing.sh"
sign_init
pacman-key --add "$KEYRING/nautical.gpg"
pacman-key --lsign-key "$KEY"
install -dm755 "$LOCAL_REPO"
(( $# )) || { echo "Pass all project package paths to include in the database." >&2; exit 2; }
# Build into a new directory and atomically publish individual files. Do not
# sign packages that happen to be lying around in the output directory.
stage=$(mktemp -d "$WORK/repo.XXXXXX")
chmod 755 "$stage"
for pkg in "$@"; do
    [[ -f $pkg && ${pkg##*/} == nautical-*.pkg.tar.zst ]]
    install -m644 "$pkg" "$stage/"
    sign_file "$stage/${pkg##*/}"
done
(
    cd "$stage"
    GNUPGHOME="$SIGN_HOME" repo-add --include-sigs --sign --key "$KEY" nautical.db.tar.gz ./*.pkg.tar.zst
    sign_gpg --verify nautical.db.sig nautical.db
)
rsync -a --delete -- "$stage/" "$LOCAL_REPO/"
# Build-time configuration stays in the builder and is never installed.
cat > "$WORK/pacman.conf" <<EOF
[options]
Architecture = auto
SigLevel = Required DatabaseOptional
LocalFileSigLevel = Required
ParallelDownloads = 6
HoldPkg = pacman glibc
[core]
Include = /etc/pacman.d/mirrorlist
[extra]
Include = /etc/pacman.d/mirrorlist
[nautical]
SigLevel = Required DatabaseRequired
Server = file://$LOCAL_REPO
EOF
printf 'Signed %s package(s) with %s\n' "$#" "$KEY"
