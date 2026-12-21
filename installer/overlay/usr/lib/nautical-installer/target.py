"""Validate Calamares mounts and configure only the new, isolated target."""
import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from disk_guard import DRIVE, InstallError, check, output

SUBVOLUMES = {"/": "/@", "/home": "/@home", "/var/cache": "/@cache",
             "/var/log": "/@log", "/var/lib/nautical/models": "/@models"}


def volumes(disk, partitions):
    check(DRIVE.fullmatch(disk), "The confirmed disk cannot be identified.")
    mounted = [p for p in partitions if p.get("mountPoint")]
    selected = {p["mountPoint"]: dict(p) for p in mounted}
    expected = {"/boot/efi": (1, {"fat32", "vfat"}), "/boot": (2, {"ext4"}), "/": (3, {"btrfs"})}
    check(len(mounted) == len(expected) and selected.keys() == expected.keys(),
          "The selected partitions differ from Nautical's layout.")
    prefix = disk + ("p" if disk[-1].isdigit() else "")
    for mount, (number, formats) in expected.items():
        part = selected[mount]
        check(part.get("claimed") and part["device"] == prefix + str(number)
              and part["fs"].lower() in formats, f"Unexpected partition assigned to {mount}.")
    return selected


def encryption(part):
    mapper, identifier = part.get("luksMapperName"), part.get("luksUuid")
    if mapper is None and identifier is None:
        return ""
    check(mapper and identifier and re.fullmatch(r"[A-Za-z0-9_+.-]{1,127}", mapper)
          and mapper not in (".", "..") and str(uuid.UUID(identifier)) == identifier,
          "Invalid LUKS mapping on the root volume.")
    return f"rd.luks.name={identifier}={mapper}"


def validate_mount(path, device, filesystem, subvolume="/"):
    result = json.loads(output("findmnt", "--json", "--output", "SOURCE,FSTYPE,FSROOT",
                               "--mountpoint", str(path)))["filesystems"]
    check(len(result) == 1, f"Missing or ambiguous mount at {path}.")
    item = result[0]
    source = item["source"].split("[", 1)[0]
    check(item["fstype"] == filesystem and item["fsroot"] == subvolume
          and os.path.samefile(device, source), f"Unexpected filesystem mounted at {path}.")


def mounted_target(storage, confirmed):
    root = Path(storage.value("rootMountPoint") or "")
    check(root.name.startswith("calamares-root-") and root.is_absolute()
          and root == root.resolve(), "Invalid target mount directory.")
    mounts = [("/boot", "ext4")]
    if confirmed.get("alongside"):
        import alongside
        parts = alongside.volumes(confirmed, storage.value("partitions"))
    else:
        parts = volumes(confirmed["node"], storage.value("partitions"))
        mounts.append(("/boot/efi", "vfat"))
    for mount, fs in mounts:
        validate_mount(root / mount[1:], parts[mount]["device"], fs)
    root_part = parts["/"]
    device = root_part["device"]
    if encryption(root_part):
        check(output("cryptsetup", "luksUUID", device) == root_part["luksUuid"],
              "The encrypted root partition is no longer the selected one.")
        device = "/dev/mapper/" + root_part["luksMapperName"]
    for mount, subvolume in SUBVOLUMES.items():
        validate_mount(root / mount[1:], device, "btrfs", subvolume)
    for mount in ("dev", "proc", "sys", "run"):
        check(os.path.ismount(root / mount), f"The /{mount} mount is missing.")
    return root, parts


def filesystem_id(path):
    return str(uuid.UUID(output("findmnt", "-n", "-o", "UUID", "--mountpoint", str(path))))


def write_subvolumes(root, part):
    """Expand Calamares' generic Btrfs row using the mounts validated by mounted_target."""
    # KPMcore can report "Btrfs". Calamares 3.4.3 mounts it correctly but
    # tests "btrfs" case-sensitively when deciding to write the subvolume rows.
    source = "UUID=" + filesystem_id(root)
    if encryption(part):
        # The mounted filesystem UUID belongs to the decrypted filesystem.
        # Keep the mapper used by crypttab and the initramfs for encrypted roots.
        source = "/dev/mapper/" + part["luksMapperName"]
    elif part.get("uuid"):
        check(source == "UUID=" + str(uuid.UUID(part["uuid"])),
              "The Btrfs filesystem UUID changed after partitioning.")
    path = root / "etc/fstab"
    check(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
          "Expected a regular filesystem table on the installation target.")
    previous = path.read_text()
    lines = []
    seen = set()
    for line in previous.splitlines(keepends=True):
        fields = line.partition("#")[0].split()
        if len(fields) < 2 or fields[1] not in SUBVOLUMES:
            lines.append(line)
            continue
        mount = fields[1]
        check(len(fields) == 6 and fields[0] == source and fields[2].lower() == "btrfs"
              and mount not in seen, f"Unexpected or duplicate filesystem entry for {mount}.")
        seen.add(mount)
        selected = [o for o in fields[3].split(",") if o.startswith(("subvol=", "subvolid="))]
        expected = SUBVOLUMES[mount]
        check(not selected or selected in (["subvol=" + expected], ["subvol=" + expected[1:]]),
              f"The configured subvolume for {mount} differs from the selected layout.")
        if mount == "/":
            options = [o for o in fields[3].split(",") if o not in selected]
            check(options and all(o in ("defaults", "noatime", "compress=zstd:1") for o in options),
                  "Unexpected Btrfs mount options.")
            for point, volume in SUBVOLUMES.items():
                flags = ",".join(["subvol=" + volume, *options])
                lines.append(f"{source} {point} btrfs {flags} 0 0\n")
    check(seen == {"/"} or seen == set(SUBVOLUMES), "Incomplete Btrfs mount table.")
    updated = "".join(lines)
    if updated != previous:
        pending = path.with_name(".fstab.nautical")
        with pending.open("x") as stream:
            stream.write(updated)
            os.fchmod(stream.fileno(), 0o644)
        pending.replace(path)


def command(*args):
    env = dict(PATH="/usr/bin", HOME="/root", USER="root", LANG="C.UTF-8", TERM="dumb")
    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env, text=True, errors="replace")
    if result.returncode:
        step = args[2] if args[0] == "chroot" else args[0]
        raise InstallError(f"{step} failed (exit {result.returncode}).\n{result.stdout[-1800:]}")


def paired_console(root):
    """Use the pair's US group on the console, including before LUKS unlock."""
    # Calamares can fall back to the XKB name (e.g. ara), which loadkeys
    # cannot load. sd-vconsole runs before sd-encrypt on both kernels.
    path = root / "etc/vconsole.conf"
    check(path.resolve() == path and (not path.exists() or (
        path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= 8192)),
        "Unexpected virtual console configuration path.")
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = [line for line in current.splitlines()
             if not re.match(r"^\s*KEYMAP\s*=", line)]
    updated = "\n".join([*lines, "KEYMAP=us", ""])
    if updated != current:
        pending = path.with_name(".vconsole.nautical")
        with pending.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(updated)
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), 0o644)
        pending.replace(path)


def write_keyboard(root, layout, variant):
    """Keep the final Calamares X11 keyboard groups in Hyprland and its locker."""
    layout = "us" if layout in (None, "") else layout
    variant = "" if variant is None else variant
    token = r"[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}"
    check(isinstance(layout, str) and re.fullmatch(token, layout)
          and isinstance(variant, str) and (not variant or re.fullmatch(token, variant)),
          "Invalid keyboard layout or variant.")

    # Global storage's keyboardLayout holds only the selected group. Read the
    # final X11 pair, since going Back can also leave stale additional keys.
    x11 = root / "etc/X11/xorg.conf.d/00-keyboard.conf"
    lua = root / "etc/nautical/keyboard.lua"
    check(x11.resolve() == x11 and x11.is_file() and x11.stat().st_nlink == 1
          and x11.stat().st_size <= 8192 and lua.resolve() == lua
          and (not lua.exists() or (lua.is_file() and lua.stat().st_nlink == 1)),
          "Unexpected keyboard configuration path.")
    text = x11.read_text(encoding="utf-8")
    fields = {}
    for line in text.splitlines():
        if not line.lstrip().startswith("Option"):
            continue
        match = re.fullmatch(r'\s*Option\s+"Xkb(Layout|Variant|Options)"\s+"([^"]*)"\s*', line)
        check(match and match[1] not in fields, "Unexpected or duplicate X11 keyboard option.")
        fields[match[1]] = match[2]

    options = ""
    if fields.get("Layout") == layout:
        check(fields.get("Variant") == variant and not fields.get("Options"),
              "The X11 keyboard differs from the selected layout.")
    else:
        # The pinned non-ascii-layouts table provides a default US first group.
        switch = fields.get("Options", "")
        check(layout != "us" and fields.get("Layout") == f"us,{layout}"
              and re.fullmatch(r"grp:[A-Za-z0-9_]{1,64}", switch),
              "Invalid keyboard pair or layout shortcut.")
        layout = f"us,{layout}"
        options = f', options = "{switch}"'
        paired_variant = f",{variant}" if variant else ""
        check(fields.get("Variant") in (variant, paired_variant),
              "The X11 keyboard variant differs from the selected variant.")
        # Calamares 3.4.3 removes empty variant slots. Keep the empty US
        # slot so a non-default variant applies only to the second group.
        if fields["Variant"] != paired_variant:
            corrected, count = re.subn(
                r'(?m)^([ \t]*Option[ \t]+"XkbVariant"[ \t]+")' + re.escape(variant) + '"',
                lambda m: m[1] + paired_variant + '"', text)
            check(count == 1, "Cannot align X11 keyboard variants.")
            pending = x11.with_name(".00-keyboard.nautical")
            with pending.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(corrected)
            pending.replace(x11)
        variant = paired_variant
        paired_console(root)

    lua.write_text(f'return {{ layout = "{layout}", variant = "{variant}"{options} }}\n',
                   encoding="ascii", newline="\n")


def boot_theme(root, encrypted):
    folder = Path("usr/share/grub/themes/nautical")
    source = root / folder
    if not (source / "theme.txt").is_file():
        return None
    if encrypted:
        # GRUB cannot read encrypted /usr before the initramfs unlocks root.
        # Copy only public theme assets, never anything referenced by a link.
        folder = Path("boot/grub/themes/nautical")
        for item in source.rglob("*"):
            if item.suffix.lower() not in (".txt", ".png", ".jpg", ".jpeg", ".tga", ".pf2"):
                continue
            check(item.is_file() and item.resolve() == item, "Unexpected GRUB theme link.")
            dest = root / folder / item.relative_to(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, dest)
    return "/" + str(folder / "theme.txt")


def boot_settings(root, part):
    unlock = encryption(part)
    hooks = ["base", "systemd", "autodetect", "microcode", "modconf", "kms",
             "keyboard", "sd-vconsole", "block"]
    if unlock:
        hooks.append("sd-encrypt")
    hooks += ["filesystems", "fsck"]
    directory = root / "etc/mkinitcpio.conf.d"
    directory.mkdir(exist_ok=True)
    (directory / "90-nautical.conf").write_text(
        "MODULES+=(btrfs ext4 overlay)\n"
        "BINARIES+=(/usr/lib/systemd/systemd-volatile-root /usr/bin/sed)\n"
        "FILES+=(/usr/lib/systemd/system/systemd-volatile-root.service /usr/lib/systemd/system/systemd-volatile-root.service.d/nautical.conf /usr/lib/nautical/snapshot-fstab)\n"
        "HOOKS=(" + " ".join(hooks) + ")\n")
    # Snapper snapshots stay read-only. Give logind and other desktop services
    # a volatile upper layer on snapshot boots only.
    snapshot_config = root / "etc/default/grub-btrfs/config"
    check(snapshot_config.is_file() and not snapshot_config.is_symlink(),
          "Missing grub-btrfs configuration.")
    with snapshot_config.open("a") as config:
        # The temporary overlay is not a Btrfs subvolume and /boot is read-only.
        # Keep root cleanup and GRUB writes on the ordinary installed boot.
        config.write('\nGRUB_BTRFS_SNAPSHOT_KERNEL_PARAMETERS="ro systemd.volatile=overlay nautical.snapshot=1 '
                     'systemd.mask=snapper-cleanup.timer systemd.mask=grub-btrfsd.service"\n')
    # /boot is a separate ext4 filesystem. The initramfs prompts for LUKS2.
    grub = root / "etc/default/grub"
    check(grub.is_file() and not grub.is_symlink(), "GRUB defaults are missing.")
    theme = boot_theme(root, bool(unlock))
    with grub.open("a") as config:
        config.write("\n# Installed by Nautical\nGRUB_DISTRIBUTOR=Nautical\n"
                     "GRUB_DEFAULT=0\nGRUB_TOP_LEVEL=/boot/vmlinuz-linux\n"
                     "GRUB_DISABLE_SUBMENU=true\nGRUB_DISABLE_RECOVERY=true\n"
                     "GRUB_DISABLE_OS_PROBER=true\nGRUB_DISABLE_BOOTNEXT=true\n"
                     "GRUB_TIMEOUT_STYLE=menu\nGRUB_TIMEOUT=6\n")
        # Zram is already a compressed swap device. Do not cache its pages
        # in a second compressed RAM pool on the installed desktop.
        if (root / "etc/systemd/zram-generator.conf").is_file():
            config.write('GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX zswap.enabled=0"\n')
        if unlock:
            config.write('GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX ' + unlock + '"\n')
        if theme:
            config.write(f'GRUB_THEME="{theme}"\n')


def write_recovery(root, part, template=Path("/usr/share/nautical-installer/11_nautical_recovery.in")):
    unlock = encryption(part)
    device = "/dev/mapper/" + part["luksMapperName"] if unlock else "UUID=" + filesystem_id(root)
    # Insert only UUIDs and a validated mapper name. Never copy the passphrase.
    script = (template.read_text().replace("@BOOT_UUID@", filesystem_id(root / "boot"))
              .replace("@ROOT_DEVICE@", device).replace("@UNLOCK@", unlock))
    entry = root / "etc/grub.d/11_nautical_recovery"
    with entry.open("x") as stream:
        stream.write(script)
    entry.chmod(0o755)


def label_boot_menu(root):
    """Normalize only the two default Arch titles, preserving GRUB IDs and commands."""
    path = root / "boot/grub/grub.cfg"
    menu = path.read_text()
    for kernel, title in (("linux", "Nautical Linux"), ("linux-lts", "Nautical Linux LTS")):
        menu = menu.replace(
            f"menuentry 'Nautical Linux, with Linux {kernel}' ",
            f"menuentry '{title}' ",
        )
    path.write_text(menu)


def check_boot_files(root, part):
    config = (root / "boot/grub/grub.cfg").read_text()
    for kernel in ("linux", "linux-lts"):
        for name in (f"vmlinuz-{kernel}", f"initramfs-{kernel}.img"):
            check((root / "boot" / name).stat().st_size and name in config,
                  f"GRUB has no bootable entry for {name}.")
    check(encryption(part) in config and re.search(r"rootflags=subvol=/?@(?:\s|$|,)", config),
          "GRUB did not include the selected Btrfs or encryption settings.")
    kernels = re.findall(r"^\s*linux\s+\S*/vmlinuz-(linux(?:-lts)?)\s", config, re.MULTILINE)
    check(kernels and kernels[0] == "linux" and kernels.count("linux-lts") >= 2
          and "nautical-text-recovery" in config, "GRUB is missing a normal or LTS recovery entry.")
    fstab = (root / "etc/fstab").read_text()
    for mount, subvolume in SUBVOLUMES.items():
        check(any(len(fields) >= 4 and fields[1:3] == [mount, "btrfs"]
                  and "subvol=" + subvolume in fields[3].split(",")
                  for fields in (line.split() for line in fstab.splitlines())),
              f"Missing Btrfs mount for {mount} in fstab.")


def _efi_record(listing, partuuid):
    """Return the entry for this ESP, ignoring other disks and stale GUIDs."""
    record = re.compile(
        r"^Boot([0-9a-f]{4})\*?\s+Nautical\s+.*?HD\(1,GPT,"
        + re.escape(partuuid)
        + r",[^)]*\)/(?:File\()?\\EFI\\Nautical\\grubx64\.efi(?:\)|\s|$)",
        re.IGNORECASE | re.MULTILINE,
    )
    match = record.search(listing)
    return match[1].upper() if match else None


def _efi_order(listing):
    match = re.search(r"(?mi)^BootOrder:[ \t]*([0-9a-f]{4}(?:,[0-9a-f]{4})*)[ \t]*$", listing)
    return match[1].upper().split(",") if match else []


def register_efi_entry(esp_device):
    """Add this ESP at the end of BootOrder, preserving other OS records."""
    if not Path("/sys/firmware/efi/efivars").is_dir() or not shutil.which("efibootmgr"):
        return
    match = re.fullmatch(r"(/dev/(?:nvme\d+n\d+|mmcblk\d+))p1|(/dev/[a-z]+)1", esp_device)
    if not match:
        return
    disk = match.group(1) or match.group(2)
    try:
        guid = str(uuid.UUID(output("blkid", "-s", "PARTUUID", "-o", "value", esp_device)))
        listing = output("efibootmgr")
        entry = _efi_record(listing, guid)
        order = _efi_order(listing)
        if not entry:
            output("efibootmgr", "--create-only", "--disk", disk, "--part", "1",
                   "--label", "Nautical", "--loader", r"\EFI\Nautical\grubx64.efi")
            after = output("efibootmgr")
            entry = _efi_record(after, guid)
            if _efi_order(after) != order:
                return
        if order and entry and entry not in order:
            output("efibootmgr", "--bootorder", ",".join([*order, entry]))
    except (OSError, InstallError, subprocess.SubprocessError, ValueError):
        # The disk also has the standard EFI fallback loader.
        return


def configure(root, parts, storage, progress, dual=None):
    def inside(*args):
        command("chroot", root, *args)

    part = parts["/"]
    write_subvolumes(root, part)
    write_keyboard(root, storage.value("keyboardLayout"), storage.value("keyboardVariant"))
    boot_settings(root, part)
    inside("visudo", "-c")
    progress(0.05)

    rings = ["archlinux"]
    keyrings = root / "usr/share/pacman/keyrings"
    if (keyrings / "nautical.gpg").is_file():
        check((keyrings / "nautical-trusted").is_file(), "Missing Nautical keyring trust file.")
        rings.append("nautical")
    inside("pacman-key", "--init")
    inside("pacman-key", "--populate", *rings)
    inside("gpgconf", "--homedir", "/etc/pacman.d/gnupg", "--kill", "all")
    progress(0.25)

    inside("mkinitcpio", "-P")
    progress(0.65)
    if dual:
        import alongside
        import alongside_efi as efi
        esp_info = dual["review"]["esp"]
        efi.configure_menu(root, esp_info)
    else:
        inside("grub-install", "--target=x86_64-efi", "--efi-directory=/boot/efi",
               "--bootloader-id=Nautical", "--no-nvram")
        # The firmware disk menu can boot this disk without changing BootOrder.
        esp = root / "boot/efi/EFI"
        fallback = esp / "BOOT"
        fallback.mkdir(exist_ok=True)
        shutil.copyfile(esp / "Nautical/grubx64.efi", fallback / "BOOTX64.EFI")
        # Use the same ESP validated against the confirmed disk and live mounts.
        register_efi_entry(parts["/boot/efi"]["device"])
    write_recovery(root, part)
    inside("grub-mkconfig", "-o", "/boot/grub/grub.cfg")
    label_boot_menu(root)
    inside("grub-script-check", "/boot/grub/grub.cfg")
    check_boot_files(root, part)
    progress(0.85)

    command("systemctl", "--root", root, "enable", "NetworkManager.service",
            "sddm.service", "snapper-cleanup.timer", "grub-btrfsd.service")
    command("systemctl", "--root", root, "set-default", "graphical.target")
    snapper = ("snapper", "--no-dbus", "-c", "root")
    inside(*snapper, "create-config", "/")
    inside(*snapper, "set-config", "TIMELINE_CREATE=no", "NUMBER_CLEANUP=yes",
           "NUMBER_LIMIT=10", "NUMBER_LIMIT_IMPORTANT=3")
    # create-config may enable the global timer even for manual snapshots.
    command("systemctl", "--root", root, "disable", "snapper-timeline.timer")
    inside(*snapper, "create", "--description", "Nautical initial installation")
    inside("grub-mkconfig", "-o", "/boot/grub/grub.cfg")
    label_boot_menu(root)
    inside("grub-script-check", "/boot/grub/grub.cfg")
    check_boot_files(root, part)
    if dual:
        efi.verify_menu(root, esp_info)
        alongside.verify_new(dual)
        with efi.staging(root):
            inside("grub-install", "--target=x86_64-efi", "--efi-directory=/boot/efi",
                   "--bootloader-id=Nautical", "--no-nvram")
            command("sync", "-f", root, root / "boot", root / "boot/efi")
            alongside.verify_new(dual)
            efi.finish(root, dual["review"]["disk"]["node"], esp_info)
    else:
        command("sync", "-f", root, root / "boot", root / "boot/efi")
    progress(1.0)
