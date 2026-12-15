# First console on the removable medium only.
if [ "$(id -u)" = 1000 ] && [ -z "${DISPLAY:-}" ] && [ "$(tty)" = /dev/tty1 ]; then
    export XAUTHORITY="$HOME/.Xauthority"
    export XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=Openbox
    printf '\n\033[1;36mNautical\033[0m    Starting the offline installer environment…\n'
    (umask 077; touch "$XAUTHORITY" "$HOME/.nautical-xorg.log")
    if ! startx "$HOME/.xinitrc" -- :0 vt1 -keeptty -nolisten tcp >"$HOME/.nautical-xorg.log" 2>&1; then
        tail -n 12 "$HOME/.nautical-xorg.log"
        printf 'Graphics failed. Restart and choose the basic graphics entry.\n'
    fi
    printf '\nLive desktop closed. Run startx to reopen it. Log in ~/.nautical-xorg.log\n'
fi
