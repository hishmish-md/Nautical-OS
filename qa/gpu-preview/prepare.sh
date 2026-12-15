#!/usr/bin/env bash
# Provision the optional console once on a dedicated Arch WSL builder.
# The caller supplies an independently recorded public signing fingerprint.
set -euo pipefail
umask 022
export PATH=/usr/bin
src=$(cd "$(dirname "$0")" && pwd -P)
base=/opt/nautical/gpu-console
fail() { printf '%s\n' "$*" >&2; exit 1; }
[[ $EUID == 0 && $# == 3 && $1 =~ ^[A-F0-9]{40}$ ]] ||
    fail 'Usage on the builder as root: prepare.sh FINGERPRINT WORK_DIRECTORY TRUSTED_CONSOLE_BINARY'
key=$1
work=$(realpath -e -- "$2")
console=$(realpath -e -- "$3")
[[ ! -e $base && ! -L $base && -d /home/shipyard/nautical-preview && -f $console &&
   -d /usr/lib/wsl/lib && -x /opt/nautical/runtime/gpu/bin/vllm && -c /dev/dxg ]] ||
    fail 'Verify the WSL environment, trusted console binary and unused destination first.'
for tool in bwrap ip curl jq flock bsdtar gpgv python; do command -v "$tool" >/dev/null; done
keyring=$work/out/nautical.gpg
verify() {
    [[ -f $1 && ! -L $1 && -f $1.sig && ! -L $1.sig ]]
    gpgv --status-fd=1 --keyring "$keyring" --weak-digest SHA1 -- "$1.sig" "$1" |
        awk -v key="$key" '$1 == "[GNUPG:]" && $2 == "VALIDSIG" { n++; signer=$3 }
                           END { exit !(n == 1 && signer == key) }'
}
verify "$work/out/verified.json"
release=$(jq -er --arg key "$key" 'select(.fingerprint==$key) | "\(.version)-\(.pkgrel)"' "$work/out/verified.json")
[[ $release =~ ^[0-9]+\.[0-9]+\.[0-9]+-[0-9]+$ ]]
assistant=$work/repo/nautical-assistant-$release-x86_64.pkg.tar.zst
runtime=$work/repo/nautical-model-$release-x86_64.pkg.tar.zst
verify "$assistant"
verify "$runtime"
cd "$work/payload/nautical/models"
for tier in light full; do
    verify "$tier.sha256"
    [[ -d $tier && ! -L $tier && -z $(find "$tier" \( ! -type f ! -type d \) -print -quit) ]]
    [[ $(grep -Ec "^[a-f0-9]{64}  $tier/" "$tier.sha256") == $(find "$tier" -type f | wc -l) ]]
    grep -E "^[a-f0-9]{64}  $tier/" "$tier.sha256" | sha256sum --check --strict --quiet -
done
# Stable paths under a dedicated root-owned directory. No writable host home
# or owner drive is exposed to the session. Keep the private key elsewhere.
mkdir -m755 "$base"
install -d -m755 "$base"/{bin,etc/nautical,models}
for tier in light full; do
    cp -al "$tier" "$base/models/"
    install -m644 "$tier.sha256" "$tier.sha256.sig" "$base/models/"
done
cd "$base"
bsdtar -xOf "$assistant" usr/bin/nautical > bin/nautical
bsdtar -xOf "$runtime" usr/bin/nautical-model > bin/nautical-model
chmod 755 bin/nautical bin/nautical-model
bsdtar -xOf "$runtime" etc/nautical/model-defaults.toml > "$base/etc/nautical/model-defaults.toml"
sed -i 's/^idle_unload_minutes = .*/idle_unload_minutes = 0/' etc/nautical/model-defaults.toml
grep -qx 'idle_unload_minutes = 0' etc/nautical/model-defaults.toml
printf 'root:x:0:0:Root:/root:/bin/false\npilot:x:%s:%s:Local console:/home/pilot:/bin/false\n' "$(id -u shipyard)" "$(id -g shipyard)" >etc/passwd
printf 'root:x:0:\npilot:x:%s:\n' "$(id -g shipyard)" >etc/group
printf '127.0.0.1 localhost nautical-sandbox\n::1 localhost\n' >etc/hosts
printf 'hosts: files\npasswd: files\ngroup: files\n' >etc/nsswitch.conf
printf '[options]\nArchitecture = auto\n' >etc/pacman.conf
ln -s /usr/lib/os-release etc/os-release
install -m644 /etc/ld.so.cache etc/ld.so.cache
install -m644 "$keyring" keyring.gpg
install -m755 "$console" bin/console
install -m755 "$src/session.sh" bin/session
install -m755 "$src/start.sh" start.sh
printf 'Prepared Nautical GPU console for %s. Launch as shipyard.\n' "$release"
