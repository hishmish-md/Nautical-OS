"""Choice and final confirmation for the separate Windows path."""
import html
import json
from pathlib import Path
import shutil
import subprocess

import yaml

import alongside
from disk_guard import ALONGSIDE_ONLY, GIB, InstallError, check, session


def dialog(*args):
    proc = subprocess.run(["/usr/bin/zenity", "--title=Install alongside Windows", "--width=530", *args],
                          stdout=subprocess.PIPE, text=True)
    if proc.returncode == 1:
        raise InstallError("Setup cancelled before making any disk changes.")
    check(proc.returncode == 0, "Cannot show the storage review. No changes made.")
    return proc.stdout.strip()


def choose(disks):
    dedicated = [] if ALONGSIDE_ONLY.exists() else [d for d in disks if not d["windows_protected"]]
    windows = [d for d in disks if d["windows_protected"] and d["pttype"] == "gpt"]
    if not windows:
        check(dedicated, "No supported Windows GPT disk was found. This installer cannot erase a Windows drive.")
        return dedicated, None
    if len(windows) == 1 and not dedicated:
        pick = windows[0]["node"]
    else:
        rows = []
        for d in windows:
            rows.extend([d["node"], "Keep Windows", d["dropdown_label"]])
        if dedicated:
            rows.extend(["dedicated", "Erase a separate disk", "Only drives without Windows signatures"])
        pick = dialog("--list", "--height=390", "--text=Choose the installation method",
                      "--column=ID", "--column=Method", "--column=Target", "--hide-column=1",
                      "--print-column=1", *rows)
        if pick == "dedicated" and dedicated:
            return dedicated, None
    matches = [d for d in windows if d["node"] == pick]
    check(len(matches) == 1, "No Windows disk was selected.")
    disk = matches[0]
    review = alongside.inspect(disk)
    maximum = review["capacity"]
    text = (f'{disk["dropdown_label"]}\n\n{maximum} GiB contiguous unallocated space detected.\n'
            "Choose how many GiB to give Nautical, including 2 GiB for boot.\n"
            "Linux will be unencrypted.\nExisting partitions will not be resized or formatted.\n\n"
            "Have a backup and any BitLocker key available offline.")
    value = dialog("--entry", "--text=" + html.escape(text),
                   "--entry-text=" + str(min(maximum, 80)), "--ok-label=Review alongside setup")
    check(value.isascii() and value.isdigit() and len(value) <= 6, "Enter a whole number of GiB.")
    state = alongside.prepare(review, int(value))
    with (session() / "alongside.json").open("x") as f:
        json.dump(state, f)
    return [], state


def options(folder, state):
    """No partition plugin is loaded. The dedicated helper also rejects this session."""
    config = folder / "config"
    shutil.copytree("/etc/calamares", config)
    settings = config / "settings.conf"
    doc = yaml.safe_load(settings.read_text())
    show, jobs, end = doc["sequence"]
    show["show"].remove("partition")
    tasks = jobs["exec"]
    check(tasks[:3] == ["nauticalverify", "partition", "mount"], "Unknown installer sequence.")
    tasks[1] = "nauticalalongside"
    check("partition" not in tasks + show["show"] + end["show"], "Unsafe installation steps.")
    settings.write_text(yaml.safe_dump(doc, sort_keys=False))
    (config / "modules/partition.conf").unlink()
    brand = config / "branding/nautical/branding.desc"
    data = yaml.safe_load(brand.read_text())
    for field in ("productName", "shortProductName", "versionedName", "shortVersionedName"):
        data["strings"][field] = f'Nautical alongside Windows ({state["gib"]} GiB)'
    brand.write_text(yaml.safe_dump(data, sort_keys=False))
    return config


def confirm(state):
    disk = state["review"]["disk"]
    node = disk["node"]
    first, second = state["additions"]
    boot = alongside.part_node(node, first["number"])
    root = alongside.part_node(node, second["number"])
    efi = state["review"]["esp"]["device"]
    start = first["start"] * disk["sector"] / GIB
    dialog("--question", "--default-cancel", "--no-markup", "--ok-label=Install alongside Windows",
           "--cancel-label=Cancel without changes", "--text=" +
           f'Final storage review\n{disk["dropdown_label"]}\n\n'
           f'Add {state["gib"]} GiB in unallocated space starting at {start:.2f} GiB.\n'
           f'{boot}   2 GiB ext4 boot\n{root}   {state["gib"] - 2} GiB unencrypted Btrfs\n\n'
           f'Keep existing partitions. Add EFI/Nautical/grubx64.efi to {efi} without formatting it. '
           'Keep Windows Boot Manager in the firmware order and show it in GRUB. '
           'Select Nautical using the firmware boot menu after setup.\n\n'
           'Partition changes carry risk. Confirm only with a backup, AC power and your BitLocker recovery key if applicable.')
