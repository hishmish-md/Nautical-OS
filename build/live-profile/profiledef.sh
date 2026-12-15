#!/usr/bin/env bash
# shellcheck disable=SC2034
iso_name="nautical"
iso_label="NAUTICAL_001"
iso_publisher="Nautical"
iso_application="Nautical live environment and offline installer"
iso_version="@VERSION@"
install_dir="nautical"
bootmodes=('uefi.systemd-boot')
pacman_conf="pacman.conf"
airootfs_image_type="squashfs"
airootfs_image_tool_options=('-comp' 'zstd' '-Xcompression-level' '6' '-b' '1M' '-processors' '4')
file_permissions=(
  ["/etc/shadow"]="0:0:400"
  ["/etc/gshadow"]="0:0:400"
  ["/root"]="0:0:750"
  ["/usr/bin/nautical-recovery-check"]="0:0:755"
  ["/usr/bin/nautical-hardware-check"]="0:0:755"
  ["/usr/bin/nautical-rescue"]="0:0:755"
  ["/usr/bin/nautical-live-session"]="0:0:755"
  ["/usr/bin/nautical-welcome"]="0:0:755"
  ["/usr/bin/nautical-install"]="0:0:755"
  ["/usr/lib/nautical-installer/start"]="0:0:755"
  ["/usr/lib/nautical-installer/eligible"]="0:0:755"
  ["/etc/sudoers.d/20-nautical-installer"]="0:0:440"
  ["/etc/skel/.xinitrc"]="0:0:755"
)
