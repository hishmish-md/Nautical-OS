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
             "/var/log": "/@log", "/var/lib/docker": "/@docker",
             "/var/lib/nautical/models": "/@models"}


def volumes(disk, partitions):
    check(DRIVE.fullmatch(disk), "The confirmed disk cannot be identified.")
    selected = {p["mountPoint"]: p for p in partitions if p.get("mountPoint")}
    expected = {"/boot/efi": (1, {"fat32", "vfat"}), "/boot": (2, {"ext4"}), "/": (3, {"btrfs"})}
    check(selected.keys() == expected.keys(), "The selected partitions differ from Nautical's layout.")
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
    parts = volumes(confirmed["node"], storage.value("partitions"))
    for mount, fs in (("/boot", "ext4"), ("/boot/efi", "vfat")):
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
    return root, root_part


def command(*args):
    env = dict(PATH="/usr/bin", HOME="/root", USER="root", LANG="C.UTF-8", TERM="dumb")
    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env, text=True, errors="replace")
    if result.returncode:
        step = args[2] if args[0] == "chroot" else args[0]
        raise InstallError(f"{step} failed (exit {result.returncode}).\n{result.stdout[-1800:]}")


def write_keyboard(root, layout, variant):
    layout, variant = layout or "us", variant or ""
    check(re.fullmatch(r"[a-zA-Z0-9_,+-]+", layout) and re.fullmatch(r"[a-zA-Z0-9_,+-]*", variant),
          "Invalid keyboard layout.")
    (root / "etc/nautical/keyboard.lua").write_text(
        f'return {{ layout = "{layout}", variant = "{variant}" }}\n')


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
        "MODULES+=(btrfs ext4)\nHOOKS=(" + " ".join(hooks) + ")\n")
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
        if unlock:
            config.write('GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX ' + unlock + '"\n')
        if theme:
            config.write(f'GRUB_THEME="{theme}"\n')


def write_recovery(root, part, template=Path("/usr/share/nautical-installer/11_nautical_recovery.in")):
    def identifier(path):
        return str(uuid.UUID(output("findmnt", "-n", "-o", "UUID", "--mountpoint", str(path))))

    unlock = encryption(part)
    device = "/dev/mapper/" + part["luksMapperName"] if unlock else "UUID=" + identifier(root)
    # Insert only UUIDs and a validated mapper name. Never copy the passphrase.
    script = (template.read_text().replace("@BOOT_UUID@", identifier(root / "boot"))
              .replace("@ROOT_DEVICE@", device).replace("@UNLOCK@", unlock))
    entry = root / "etc/grub.d/11_nautical_recovery"
    with entry.open("x") as stream:
        stream.write(script)
    entry.chmod(0o755)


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


def configure(root, part, storage, progress):
    def inside(*args):
        command("chroot", root, *args)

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
    inside("grub-install", "--target=x86_64-efi", "--efi-directory=/boot/efi",
           "--bootloader-id=Nautical", "--no-nvram")
    # The firmware disk menu can boot this disk without changing BootOrder.
    esp = root / "boot/efi/EFI"
    fallback = esp / "BOOT"
    fallback.mkdir(exist_ok=True)
    shutil.copyfile(esp / "Nautical/grubx64.efi", fallback / "BOOTX64.EFI")
    write_recovery(root, part)
    inside("grub-mkconfig", "-o", "/boot/grub/grub.cfg")
    inside("grub-script-check", "/boot/grub/grub.cfg")
    check_boot_files(root, part)
    progress(0.85)

    command("systemctl", "--root", root, "enable", "NetworkManager.service",
            "sddm.service", "snapper-cleanup.timer")
    command("systemctl", "--root", root, "set-default", "graphical.target")
    snapper = ("snapper", "--no-dbus", "-c", "root")
    inside(*snapper, "create-config", "/")
    inside(*snapper, "set-config", "TIMELINE_CREATE=no", "NUMBER_CLEANUP=yes",
           "NUMBER_LIMIT=10", "NUMBER_LIMIT_IMPORTANT=3")
    inside(*snapper, "create", "--description", "Nautical initial installation")
    command("sync", "-f", root, root / "boot", root / "boot/efi")
    progress(1.0)
