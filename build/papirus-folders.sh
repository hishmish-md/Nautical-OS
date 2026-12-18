#!/usr/bin/env bash
# Fetch pinned papirus-folders script and MIT license into $ASSETS for offline builds.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
url=https://raw.githubusercontent.com/PapirusDevelopmentTeam/papirus-folders/v1.14.0
install -d -m755 "$ASSETS/papirus-folders"
cd "$ASSETS/papirus-folders"
asset() {
    local sha=$1 path=$2 mode=$3 name=${2##*/} temporary
    if [[ ! -e $name && ! -L $name ]]; then
        temporary=$(mktemp ".${name}.XXXXXXXX")
        curl -fsSL --proto '=https' --retry 3 --max-time 90 --max-filesize 131072 \
            "$url/$path" -o "$temporary"
        printf '%s  %s\n' "$sha" "$temporary" | sha256sum -c -
        chmod "$mode" "$temporary"
        mv -T "$temporary" "$name"
    fi
    [[ -f $name && ! -L $name ]]
    printf '%s  %s\n' "$sha" "$name" | sha256sum -c -
    chmod "$mode" "$name"
}
asset b30a6848a00690302accffc050549218b0b114d3178b28bd3a16891817821b06 papirus-folders 755
asset 5c1dc4acbeecf6b39e5ecc72c9bab467b43d1d02fcb2c3aae10b3b6ad4f87909 LICENSE 644
