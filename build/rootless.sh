#!/usr/bin/env bash
# Arch packages dockerd separately from Moby's rootless launcher.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
url=https://raw.githubusercontent.com/moby/moby/docker-v29.10.2
install -d -m755 "$ASSETS/moby"
cd "$ASSETS/moby"
asset() {
    local sha=$1 path=$2 name=${2##*/} temporary
    if [[ ! -e $name && ! -L $name ]]; then
        temporary=$(mktemp ".${name}.XXXXXXXX")
        curl -fsSL --proto '=https' --retry 3 --max-time 90 --max-filesize 131072 \
            "$url/$path" -o "$temporary"
        printf '%s  %s\n' "$sha" "$temporary" | sha256sum -c -
        chmod 644 "$temporary"
        mv -T "$temporary" "$name"
    fi
    [[ -f $name && ! -L $name ]]
    printf '%s  %s\n' "$sha" "$name" | sha256sum -c -
}
asset 200203633806081a401e60aefdf68a8fa73fc7dc80aa854c52a69d47710a3488 contrib/dockerd-rootless.sh
asset 7c87873291f289713ac5df48b1f2010eb6963752bbd6b530416ab99fc37914a8 LICENSE
asset a249c4197359eee43031d16cecb172326f92ee7b6701af99dfe5c3e5b3d5eca9 NOTICE
