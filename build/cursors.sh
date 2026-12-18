#!/usr/bin/env bash
# Fetch pinned Bibata-Modern-Ice cursor release and GPL-3.0 license into $ASSETS.
# Offline builds reuse already-cached files after verifying SHA-256 checksums.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
release_url=https://github.com/ful1e5/Bibata_Cursor/releases/download/v2.0.7
raw_url=https://raw.githubusercontent.com/ful1e5/Bibata_Cursor/v2.0.7
install -d -m755 "$ASSETS/bibata"
cd "$ASSETS/bibata"
asset() {
    local sha=$1 url=$2 name=$3 max_bytes=$4 temporary
    if [[ ! -e $name && ! -L $name ]]; then
        temporary=$(mktemp ".${name}.XXXXXXXX")
        curl -fsSL --proto '=https' --retry 3 --max-time 120 --max-filesize "$max_bytes" \
            "$url" -o "$temporary"
        printf '%s  %s\n' "$sha" "$temporary" | sha256sum -c -
        chmod 644 "$temporary"
        mv -T "$temporary" "$name"
    fi
    [[ -f $name && ! -L $name ]]
    printf '%s  %s\n' "$sha" "$name" | sha256sum -c -
}
asset a68cae60c4dc706350e194ebc91c5fe48bc7bc9d59e119555834a2a7ee5078ef \
    "$release_url/Bibata-Modern-Ice.tar.xz" Bibata-Modern-Ice.tar.xz 4194304
asset fe92c7ac268ce17193b98298336d3793a843a94eba9efc7ad112f9f48ad9b214 \
    "$raw_url/LICENSE" LICENSE 131072
