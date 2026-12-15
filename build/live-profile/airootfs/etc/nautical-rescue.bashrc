# Loaded only by the root console on the explicitly selected rescue medium.
set +o history
umask 077
export PS1='(Nautical rescue) \w # '
printf '\n\033[1;36mNautical  /  Offline recovery\033[0m\n\n'
printf '%s\n' \
    'Live root shell on tty1. No disk was selected or unlocked.' \
    'Confirm each drive by size and serial before mounting. Begin read-only.' \
    '  lsblk -o PATH,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS' \
    '  nautical-rescue guide | less   # Walkthrough for a single VM disk' \
    '  less /usr/share/doc/nautical-rescue/README.md' \
    '  nautical-rescue --help' \
    'Unmount filesystems and close encryption mappings before exiting.' \
    'Type exit to power off.' ''
