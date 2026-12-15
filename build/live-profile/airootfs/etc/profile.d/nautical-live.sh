# First console on the removable medium only.
if [ "$(id -u)" = 1000 ] && [ -z "${DISPLAY:-}" ] && [ "$(tty)" = /dev/tty1 ]; then
    export XAUTHORITY="$HOME/.Xauthority"
    export XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=Openbox
    startx "$HOME/.xinitrc" -- :0 vt1 -keeptty -nolisten tcp
    printf '\nNautical live session closed. Run startx to reopen it.\n'
fi
