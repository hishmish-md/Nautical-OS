#!/usr/bin/env bash
# Run on a disposable Arch host after installing the tools in build-deps.txt.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
: "${BUILD_USER:=shipyard}"
id "$BUILD_USER" >/dev/null
[[ "$(id -u "$BUILD_USER")" != 0 ]]
userhome=$(getent passwd "$BUILD_USER" | cut -d: -f6)
project="$userhome/nautical"
install -dm755 -o "$BUILD_USER" "$project"
if (( $# == 0 )); then
    # Keep catalog failures distinct from a valid profile with no Rust crates.
    selected=$(catalog compile)
    if [[ -z $selected ]]; then
        echo "No Rust modules selected for $NAUTICAL_PROFILE"
        exit 0
    fi
    mapfile -t compiled <<< "$selected"
    set -- "${compiled[@]}"
fi
for module in "$@"; do
    case "$module" in app|assistant|runtime|workbench|host) ;; *) echo "Unknown module $module" >&2; exit 2 ;; esac
    echo "Compiling $module"
    install -d -o "$BUILD_USER" "$project/$module"
    rsync -a --delete --chown="$BUILD_USER:$BUILD_USER" --chmod=D755,F644 \
        --exclude=target/ --exclude=.git/ --exclude=__pycache__/ --exclude='*.pyc' \
        "$SRC/$module/" "$project/$module/"
    (
        cd "$project/$module"
        runuser -u "$BUILD_USER" -- env CARGO_BUILD_JOBS="${JOBS:-3}" \
            CARGO_TARGET_DIR="$project/target" cargo build --release --locked
    )
done
