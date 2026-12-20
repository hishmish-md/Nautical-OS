#!/usr/bin/env sh
# Hypridle calls this only after the compositor reports a real lock transition.
# A loginctl lock request or an existing locker process alone is insufficient.
set -eu
case "${1:-}" in true|false) ;; *) exit 2 ;; esac
[ -n "${XDG_SESSION_ID:-}" ] || exit 1

# Applications started in the user manager can lack a logind "self" object.
# Resolve the graphical session inherited from SDDM via login1.
session="$(busctl --system --timeout=1s --json=short call org.freedesktop.login1 \
    /org/freedesktop/login1 org.freedesktop.login1.Manager GetSession s "$XDG_SESSION_ID" |
    jq -er '.data[0] | strings | select(startswith("/org/freedesktop/login1/session/"))')"
exec busctl --system --timeout=1s call org.freedesktop.login1 "$session" \
    org.freedesktop.login1.Session SetLockedHint b "$1"
