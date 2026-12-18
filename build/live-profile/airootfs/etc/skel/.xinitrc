#!/bin/sh
export XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=Openbox
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
export GDK_BACKEND=x11 GSK_RENDERER=cairo QT_X11_NO_MITSHM=1
export GTK_THEME=Adwaita
export XCURSOR_THEME=Bibata-Modern-Ice XCURSOR_SIZE=24
if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]; then
    exec dbus-run-session -- /usr/bin/nautical-live-session
fi
exec /usr/bin/nautical-live-session
