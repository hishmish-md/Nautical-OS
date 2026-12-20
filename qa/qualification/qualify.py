#!/usr/bin/env -S python3 -ISB
"""Compare saved Nautical hardware summaries. This tool never runs a probe."""
import argparse
from collections import Counter
from html import escape
import json
import os
from pathlib import Path
import re
import stat
import sys
import textwrap

LIMIT = 256 * 1024
LETTERS = "ABCDEF"
STATUS = {"pass": "Pass", "warn": "Review", "fail": "Fail", "skip": "Skip", None: "-"}
SECTIONS = {
    "System and boot": {
        "system": "Nautical environment", "system.reference": "Reference CPU and RAM",
        "packages": "Required package records", "boot.uefi": "64-bit UEFI",
        "boot.secure_boot": "Secure Boot off", "boot.flags": "Boot options",
        "boot.menu": "GRUB menu"},
    "Kernels": {
        "kernel.running": "Running kernel match", "kernel.linux": "Linux boot files",
        "kernel.linux.nvidia": "Linux NVIDIA modules", "kernel.linux-lts": "LTS boot files",
        "kernel.linux-lts.nvidia": "LTS NVIDIA modules"},
    "Graphics and desktop": {
        "graphics.adapters": "Display adapters", "graphics.outputs": "Display connectors",
        "nvidia.driver": "NVIDIA driver", "nvidia.telemetry": "NVIDIA counters",
        "desktop.session": "Graphical session", "desktop.portals": "Desktop portals",
        "desktop.audio": "Audio services"},
    "Power and local models": {
        "power.suspend": "Advertised suspend", "power.nvidia": "NVIDIA power policy",
        "models.install": "Installer selection", "models.light": "Light files",
        "models.full": "Full files", "models.service": "User model service"},
}
CHECKS = {k: name for rows in SECTIONS.values() for k, name in rows.items()}
MANUAL = {
    "current-and-lts-boot": ("Both kernels", "Remove the USB. Boot Linux and Linux LTS separately. Sign in through SDDM. Check acceleration, keyboard layout and Caps Lock in Hyprland on both."),
    "fallback-and-unlock": ("Recovery", "Try the LTS text recovery entry and a console login. If encrypted, check unlock on both paths. Keep passphrases off this sheet."),
    "monitor-vrr-video": ("Displays", "Check native resolution, refresh, scaling, hotplug, window motion and local video on each display. Verify variable refresh where supported."),
    "audio-and-screen-share": ("Audio and sharing", "Test playback and microphone levels. Open a file chooser, share a harmless window, stop sharing and cancel a new request."),
    "lock-and-resume": ("Lock and resume", "On an attended installed system, save work and stop workloads. Verify the lock first. Resume twice and check authentication, input, graphics and sound."),
    "offline-model-and-cuda": ("Offline inference", "For each installed model, request a short response offline. Record CPU or NVIDIA. CPU success leaves CUDA untested. Skip missing models."),
    "peak-vram-and-desktop": ("VRAM under load", "Compare idle, loading and long-answer samples. Check typing, scrolling and video. Record context size and any stutter. Samples can miss the peak."),
    "unload-and-no-model": ("Return to idle", "Stop inference and check memory release. Check idle unload separately. Confirm the desktop and diagnostics work without a running model."),
}
PACKAGES = set("""linux linux-lts linux-firmware amd-ucode intel-ucode systemd mkinitcpio grub snapper
nvidia-open nvidia-open-lts nvidia-utils mesa libva-nvidia-driver hyprland openbox sddm waybar xorg-xwayland
xdg-desktop-portal xdg-desktop-portal-hyprland xdg-desktop-portal-gtk pipewire pipewire-pulse wireplumber
networkmanager nautical-calamares nautical-identity nautical-desktop nautical-model nautical-assistant
nautical-ui nautical-recovery llama-cpp""".split())
ROLES = {"models.light", "models.full"}
STATES = ("active", "inactive", "failed", "activating", "deactivating", "not-loaded", "other")


class Invalid(ValueError):
    """Only fixed, trusted messages may reach the operator."""


def require(ok, reason="Unexpected field, type or value in the hardware export."):
    if not ok:
        raise Invalid(reason)


def unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "Duplicate JSON key.")
    return result


def reject_number(_):
    raise Invalid("Expected whole numbers in this export.")


def natural(value):
    return type(value) is int and 0 <= value < 1_000_000_000


def flag(value):
    return type(value) is bool


def optional(rule):
    return lambda x: x is None or rule(x)


def choice(*items):
    return lambda x: type(x) is str and x in items


def pattern(regex):
    return lambda x: type(x) is str and len(x) < 64 and re.fullmatch(regex, x) is not None


def fields(row, **schema):
    require(type(row) is dict and row.keys() == schema.keys()
            and all(rule(row[key]) for key, rule in schema.items()))


def array(rule, limit, minimum=0):
    return lambda x: type(x) is list and minimum <= len(x) <= limit and all(rule(item) for item in x)


BOOL = optional(flag)
DRIVER = optional(pattern(r"[0-9]{3,4}\.[0-9]{1,4}(?:\.[0-9]{1,4})?"))
KERNEL = pattern(r"[0-9]{1,2}(?:\.[0-9]{1,3}){1,3}-(?:arch[0-9]+-[0-9]+|[0-9]+-lts)")
REVISION = optional(pattern(r"(?:[0-9]{1,3}:)?[0-9][0-9._+~]*(?:(?:arch|git|stable|beta|rc|alpha|r|v|p)"
                            r"[0-9._+~]*|g[0-9a-f]{7,16}){0,4}-[0-9]{1,5}(?:\.[0-9]{1,4})?"))


def gpu_valid(gpu):
    fields(gpu, model=pattern(r"other NVIDIA|(?:RTX|GTX) [0-9]{3,4}(?: Ti)?(?: SUPER)?(?: Laptop GPU)?"),
           driver=DRIVER, compute_capability=optional(pattern(r"[0-9]{1,2}\.[0-9]")),
           total_mib=natural, free_mib=natural, after_desktop_reserve_mib=natural,
           light_memory_gate=flag, full_memory_gate=flag)
    total, free = gpu["total_mib"], gpu["free_mib"]
    require(0 < total <= 9_999_999 and free <= total, "Inconsistent NVIDIA memory counters.")
    remaining = max(0, free - 1024)
    limit = min(remaining, total * 85 // 100)
    used = total - free + 256
    require(gpu["after_desktop_reserve_mib"] == remaining
            and gpu["light_memory_gate"] == (min(limit, 4352, 8192 - used) >= 3840)
            and gpu["full_memory_gate"] == (min(limit, 8192, 12288 - used) >= 7168),
            "Inconsistent GPU estimates. Use exports from the current checker.")
    return True


class Sample:
    """Validate the v1 contract before deriving labels or comparing samples."""

    def __init__(self, data):
        require(type(data) is dict and set(data) == {
            "schema", "mode", "checks", "counts", "packages", "manual", "result"
        } and data["schema"] == "nautical-hardware-v1", "Expected a nautical-hardware-v1 JSON export.")
        self.mode = data["mode"]
        require(self.mode in ("unknown", "live", "installed"))
        self.live = self.mode == "live"
        checks, counts, packages = data["checks"], data["counts"], data["packages"]
        require(type(checks) is dict and type(counts) is dict and type(packages) is dict)
        require(data["manual"] == dict.fromkeys(MANUAL, "not_run"),
                "The hardware checker cannot certify physical tests.")
        expected = {"system"} if self.mode == "unknown" else set(CHECKS)
        if not ROLES.intersection(checks):
            expected -= ROLES
        require(set(checks) == expected and (not self.live or not ROLES.intersection(checks)),
                "Incomplete or unsupported set of checks.")
        self.status, self.evidence = {}, {}
        for key, item in checks.items():
            fields(item, status=choice("pass", "fail", "skip", "warn"),
                   message=lambda m: type(m) is str and len(m) <= 512, evidence=lambda e: type(e) is dict)
            self.status[key], self.evidence[key] = item["status"], item["evidence"]
        tally = Counter(self.status.values())
        order = ("fail", "warn", "skip", "pass")
        require(set(counts) == set(order) and all(natural(n) and n == tally[k] for k, n in counts.items()),
                "Counts disagree with individual checks.")
        result = next(k for k in order if tally[k])
        require(data["result"] == ("partial" if result == "skip" else result),
                "Overall result disagrees with individual checks.")
        self.counts = counts.copy()
        self.packages = packages
        require(set(packages) == (set() if self.mode == "unknown" else PACKAGES)
                and all(REVISION(value) for value in packages.values()), "Invalid package inventory.")
        fields(self.evidence["system"], mode=choice(self.mode), running_kernel=optional(KERNEL))
        self.expect("system", "fail" if self.mode == "unknown" else "pass")
        self.kernel = "Unknown"
        if self.mode != "unknown":
            self.check_system()
            self.check_video()
            self.check_kernels()
            self.check_desktop()
            self.check_models()

    def expect(self, key, *states):
        require(self.status[key] in states, f"Contradiction in {CHECKS[key]}.")

    def get(self, key, field, default=None):
        return self.evidence.get(key, {}).get(field, default)

    def check_system(self):
        e = self.evidence
        ref = e["system.reference"]
        fields(ref, ryzen_5_9600x=BOOL, usable_memory_mib=optional(natural))
        self.expect("system.reference", "skip" if None in ref.values() else
                    "pass" if ref["ryzen_5_9600x"] else "warn")
        fields(e["packages"], missing_or_unrecognized=array(choice(*PACKAGES), len(PACKAGES)))
        required = {"linux", "systemd", "mkinitcpio"}
        if not self.live:
            required.update(("linux-lts", "grub", "hyprland", "sddm", "pipewire", "wireplumber",
                             "xdg-desktop-portal", "xdg-desktop-portal-hyprland", "xdg-desktop-portal-gtk"))
            # Updated v1 exports for installed NVIDIA systems also check both drivers.
            if "unit_enabled" in e["power.nvidia"]:
                required.update(("nvidia-utils", "nvidia-open", "nvidia-open-lts"))
        absent = {p for p in required if self.packages[p] is None}
        missing = e["packages"]["missing_or_unrecognized"]
        if self.status["packages"] == "skip":
            require(not missing and not any(self.packages.values()))
        else:
            require(len(missing) == len(absent) and set(missing) == absent)
            self.expect("packages", "warn" if absent else "pass")
        fields(e["boot.uefi"], uefi=flag, bits=optional(lambda n: type(n) is int and n in (32, 64)))
        bits = e["boot.uefi"]["bits"]
        require(bits is None or e["boot.uefi"]["uefi"], "Firmware word size requires UEFI evidence.")
        self.expect("boot.uefi", "pass" if bits == 64 else "warn" if e["boot.uefi"]["uefi"] and not bits else "fail")
        fields(e["boot.secure_boot"], secure_boot=BOOL, setup_mode=BOOL,
               lockdown=optional(choice("none", "integrity", "confidentiality")))
        secure = e["boot.secure_boot"]["secure_boot"]
        self.expect("boot.secure_boot", "skip" if secure is None else "fail" if secure else "pass")
        flags = e["boot.flags"]
        fields(flags, nomodeset=flag, text_recovery=flag, luks_argument=BOOL)
        require(flags["luks_argument"] is not None or not any(flags.values()),
                "Boot options disagree with the missing command line.")
        self.basic = flags["nomodeset"]
        self.expect("boot.flags", "skip" if flags["luks_argument"] is None else "warn" if self.basic else "pass")
        if e["boot.menu"]:
            require(not self.live)
            fields(e["boot.menu"], expected_entries=flag)
            self.expect("boot.menu", "pass" if e["boot.menu"]["expected_entries"] else "fail")
        elif self.live:
            self.expect("boot.menu", "skip")
        else:
            self.expect("boot.menu", "skip", "fail")

    def check_video(self):
        e = self.evidence
        fields(e["graphics.adapters"], adapters=array(lambda a: type(a) is dict, 32))
        adapters = e["graphics.adapters"]["adapters"]
        for item in adapters:
            fields(item, vendor=choice("NVIDIA", "AMD", "Intel", "virtio", "other"),
                   driver=choice("nvidia", "nouveau", "i915", "xe", "amdgpu", "virtio-pci", "vfio-pci", "other", "unbound"))
        self.expect("graphics.adapters", "pass" if adapters else "skip")
        fields(e["graphics.outputs"], connected=natural, enabled=natural, render_nodes=natural)
        if e["graphics.outputs"]["connected"]:
            self.expect("graphics.outputs", "pass")
        else:
            self.expect("graphics.outputs", "warn", "skip")
        self.nvidia = any(a["vendor"] == "NVIDIA" for a in adapters)
        driver = e["nvidia.driver"]
        gpu = e["nvidia.telemetry"]
        if not self.nvidia:
            require(not driver and not gpu)
            self.expect("nvidia.driver", "skip")
        else:
            fields(driver, loaded=flag, bound=flag, driver=DRIVER, modeset=BOOL, fbdev=BOOL, package_mismatch=flag)
            pkg = (self.packages["nvidia-utils"] or "").split("-")[0].split(":")[-1]
            require(driver["bound"] == any(a["driver"] == "nvidia" for a in adapters)
                    and driver["package_mismatch"] == bool(pkg and driver["driver"] and pkg != driver["driver"]))
            ready = driver["bound"] and driver["loaded"] and driver["modeset"] is not False and not driver["package_mismatch"]
            self.expect("nvidia.driver", "pass" if ready else "skip" if self.live else "warn" if self.basic else "fail")
        if gpu:
            fields(gpu, rtx_5060_ti=flag, gpus=array(gpu_valid, 16, 1))
            require(driver["loaded"] and driver["bound"]
                    and gpu["rtx_5060_ti"] == any(g["model"] == "RTX 5060 Ti" for g in gpu["gpus"]))
            mismatch = any(g["driver"] and driver["driver"] and g["driver"] != driver["driver"] for g in gpu["gpus"])
            self.expect("nvidia.telemetry", "fail" if mismatch else "pass")
        else:
            self.expect("nvidia.telemetry", "skip")

    def check_kernels(self):
        current = self.get("system", "running_kernel")
        seen = {}
        for key, label in (("kernel.linux", "Linux"), ("kernel.linux-lts", "Linux LTS")):
            boot = self.evidence[key]
            if self.live and label == "Linux LTS":
                require(not boot)
                self.expect(key, "skip")
            elif "matching_trees" in boot:
                fields(boot, matching_trees=natural)
                require(boot["matching_trees"] != 1)
                if boot["matching_trees"]:
                    self.expect(key, "fail")
                else:
                    self.expect(key, "skip", "fail")
            else:
                fields(boot, release=KERNEL, running=flag, kernel_header=BOOL, initramfs_header=BOOL,
                       kernel_digest_matches=BOOL, btrfs=BOOL)
                require(boot["running"] == (boot["release"] == current)
                        and boot["release"].endswith("-lts") == (label == "Linux LTS"))
                seen[boot["release"]] = label
                indicators = [boot[k] for k in ("kernel_header", "initramfs_header", "kernel_digest_matches", "btrfs")]
                if False in indicators:
                    self.expect(key, "fail")
                elif None in indicators:
                    self.expect(key, "skip", "fail")
                else:
                    self.expect(key, "pass")
            name = key + ".nvidia"
            modules = self.evidence[name]
            if self.live or not self.nvidia or "release" not in boot:
                require(not modules)
                self.expect(name, "skip")
                continue
            fields(modules, missing=array(choice("nvidia", "nvidia_drm", "nvidia_modeset", "nvidia_uvm"), 4),
                   vermagic_matches=BOOL, version=DRIVER, differs_from_running_driver=flag)
            driver = self.get("nvidia.driver", "driver")
            require(modules["differs_from_running_driver"] == bool(driver and modules["version"] and driver != modules["version"]))
            if modules["missing"] or modules["vermagic_matches"] is False or modules["differs_from_running_driver"]:
                self.expect(name, "fail")
            elif not modules["vermagic_matches"] or not modules["version"]:
                self.expect(name, "skip")
            else:
                self.expect(name, "pass", "skip")
        fields(self.evidence["kernel.running"], current_match=BOOL)
        require(self.get("kernel.running", "current_match") is (current in seen if current else None))
        self.expect("kernel.running", "skip" if not current or not seen else "pass" if current in seen else "fail")
        self.kernel = seen.get(current, "Unknown")

    def check_desktop(self):
        e = self.evidence
        session = e["desktop.session"]
        fields(session, session=choice("Hyprland", "Openbox", "Wayland", "X11", "console", "unknown"),
               software_override=flag)
        graphical = session["session"] not in ("console", "unknown")
        hypr = session["session"] == "Hyprland"
        self.expect("desktop.session", "skip" if not graphical else "warn" if self.basic
                    or session["software_override"] or (not self.live and not hypr) else "pass")
        for key in ("desktop.audio", "desktop.portals"):
            row = e[key]
            if not row:
                self.expect(key, "skip")
            elif self.live or not graphical:
                raise Invalid("User services are outside this boot context.")
            elif key == "desktop.audio":
                fields(row, socket=flag, **{n: choice(*STATES) for n in ("pipewire", "pipewire-pulse", "wireplumber")})
                ok = row["socket"] and list(row.values()).count("active") == 3
                self.expect(key, "fail" if "failed" in row.values() else "pass" if ok else "warn")
            else:
                fields(row, broker=BOOL, gtk=BOOL, hyprland=BOOL)
                owners = [row["broker"], row["gtk"], row["hyprland"] if hypr else True]
                self.expect(key, "skip" if None in owners else "pass" if all(owners) else "warn")
        fields(e["power.suspend"], mem=BOOL, sleep_mode=optional(choice("s2idle", "shallow", "deep")))
        mem = e["power.suspend"]["mem"]
        self.expect("power.suspend", "skip" if mem is None else "pass" if mem else "warn")
        policy = e["power.nvidia"]
        if self.live or not self.nvidia:
            require(not policy)
            self.expect("power.nvidia", "skip")
        elif "unit_enabled" not in policy:
            fields(policy, preserve_video_memory=BOOL, unit_files=lambda v: type(v) is dict)
            fields(policy["unit_files"], suspend=flag, resume=flag)
            found = policy["preserve_video_memory"] is not None or any(policy["unit_files"].values())
            self.expect("power.nvidia", "pass" if found else "skip")
            # Older exports counted mere file presence as a pass. Never present
            # that as proof of an enabled policy, or mutate the source export.
            if found:
                revised = "warn" if policy["preserve_video_memory"] is False else "skip"
                self.status["power.nvidia"] = revised
                self.counts["pass"] -= 1
                self.counts[revised] += 1
        else:
            store = policy.get("backing_store")
            additional = {}
            if "backing_store" in policy:
                fields(store, var_tmp=BOOL, required_mib=optional(natural), adequate=BOOL)
                additional["backing_store"] = lambda v: type(v) is dict
            fields(policy, preserve_video_memory=BOOL, kernel_suspend_notifiers=BOOL,
                   unit_files=lambda v: type(v) is dict, unit_enabled=lambda v: type(v) is dict, **additional)
            for key in ("unit_files", "unit_enabled"):
                fields(policy[key], suspend=BOOL, resume=BOOL, hibernate=BOOL)
            files, units = policy["unit_files"].values(), policy["unit_enabled"].values()
            preserve, notifiers = policy["preserve_video_memory"], policy["kernel_suspend_notifiers"]
            if store:
                gpus = self.get("nvidia.telemetry", "gpus", [])
                count = sum(a["vendor"] == "NVIDIA" for a in self.get("graphics.adapters", "adapters"))
                required = None
                if preserve is True and self.status["nvidia.telemetry"] == "pass" and len(gpus) == count:
                    required = (105 * sum(g["total_mib"] for g in gpus) + 99) // 100
                require(store["required_mib"] == required and (store["adequate"] is None or
                        (required is not None and store["var_tmp"] is True)),
                        "Inconsistent NVIDIA backing storage estimate.")
            if (preserve is False or (store and store["adequate"] is False)
                    or (notifiers is True and True in units)
                    or (notifiers is False and (False in units or False in files))):
                self.expect("power.nvidia", "warn")
            elif (preserve is None or notifiers is None or None in units or (not notifiers and None in files)
                  or (store and store["adequate"] is None)):
                self.expect("power.nvidia", "skip")
            else:
                self.expect("power.nvidia", "pass")
                if store is None:
                    self.status["power.nvidia"] = "skip"
                    self.counts["pass"] -= 1
                    self.counts["skip"] += 1

    def check_models(self):
        e = self.evidence
        if "models.light" not in e:
            for key in ("models.install", "models.service"):
                require(not e[key])
                self.expect(key, "skip")
            return
        for key in ROLES:
            info = e[key]
            fields(info, hf_files=flag, gguf_header=flag, fine_tuned=BOOL, manifest_present=flag, detected=flag)
            ok = info["hf_files"] or info["gguf_header"]
            require(info["detected"] or not (ok or info["manifest_present"] or info["fine_tuned"] is not None),
                    "File evidence contradicts the missing model.")
            self.expect(key, "pass" if ok else "warn" if info["detected"] else "skip")
        install = e["models.install"]
        fields(install, profile=optional(choice("light", "full", "none")), gpu_entry=flag, cpu_entry=flag)
        profile = install["profile"]
        status = "pass" if profile else "warn"
        if profile in ("light", "full"):
            files = e["models." + profile]
            gpu = files["hf_files"] and install["gpu_entry"]
            cpu = files["gguf_header"] and install["cpu_entry"]
            status = "fail" if not (gpu or cpu) else "pass" if gpu and files["manifest_present"] else "warn"
        self.expect("models.install", status)
        fields(e["models.service"], state=optional(choice(*STATES)))
        state = e["models.service"]["state"]
        self.expect("models.service", "skip" if state is None else "warn" if state == "failed" else "pass")


def observations(sample):
    """Use only fixed vocabulary and bounded counters. No copied prose or versions."""
    get = sample.get
    ram = get("system.reference", "usable_memory_mib")
    gpus = get("nvidia.telemetry", "gpus", [])
    memory = estimate = "Unknown"
    if len(gpus) == 1:
        gpu = gpus[0]
        total, free = gpu["total_mib"], gpu["free_mib"]
        memory = f"{(total-free)/1024:.1f} / {total/1024:.1f}"
        modules = ("kernel.linux.nvidia", "kernel.linux-lts.nvidia")
        if (all(sample.status.get(k) == "pass" for k in ("nvidia.driver", "nvidia.telemetry"))
                and all(sample.status.get(k) != "fail" for k in modules)):
            candidates = [role.title() for role in ("light", "full") if gpu[role + "_memory_gate"]]
            estimate = "Both" if len(candidates) == 2 else candidates[0] if candidates else "Neither"
    elif gpus:
        memory = "Multiple GPUs"
    present = [role.title() for role in ("light", "full") if sample.status.get("models." + role) == "pass"]
    payload = "Both" if len(present) == 2 else present[0] if present else "None seen"
    return {
        "Session": get("desktop.session", "session", "Unknown"),
        "LUKS boot argument": {None: "Unknown", True: "Present", False: "Absent"}[get("boot.flags", "luks_argument")],
        "Usable RAM (GiB)": f"{ram/1024:.1f}" if ram is not None else "Unknown",
        "Connected screens": str(get("graphics.outputs", "connected", "Unknown")),
        "VRAM used / total (GiB)": memory,
        "Default GPU budget fits": estimate,
        "Bundled profile": (get("models.install", "profile") or "unknown").title(),
        "Model files seen": payload if ROLES.issubset(sample.status) else "Unknown",
        "Model service": (get("models.service", "state") or "unknown").capitalize(),
    }


def captures(sample):
    if sample.live:
        return "Live ISO"
    if sample.mode == "installed" and sample.kernel != "Unknown":
        if sample.get("boot.flags", "text_recovery"):
            if sample.kernel == "Linux LTS" and sample.get("desktop.session", "session") == "console":
                return "LTS console"
        elif sample.status["desktop.session"] == "pass":
            return sample.kernel
    return None


def highlights(samples):
    failures = [CHECKS[key] for key in CHECKS if any(r.status.get(key) == "fail" for r in samples)]
    reviews = [CHECKS[key] for key in CHECKS if any(r.status.get(key) == "warn" for r in samples)]
    if failures:
        first = ", ".join(failures[:3]) + (" and others" if len(failures) > 3 else "")
        yield f"Pause the trial and review failures in the check table. Start with {first}."
    elif reviews:
        first = ", ".join(reviews[:3]) + (" and others" if len(reviews) > 3 else "")
        yield f"Review warnings for {first}."
    else:
        yield "No automatic failure was reported. Check skips and complete the physical tests below."
    missing = [name for name in ("Live ISO", "Linux", "Linux LTS", "LTS console")
               if not any(captures(s) == name for s in samples)]
    if missing:
        yield "Missing boot evidence for " + ", ".join(missing) + ". Save a separate export in each remaining session."
    else:
        yield "All four session indicators were observed. Confirm the boot paths by hand."
    if any(s.status.get("boot.secure_boot") == "skip" for s in samples):
        yield "Secure Boot was unreadable in a session. Verify firmware settings before the trial. This image requires Secure Boot off."
    if any(s.get("boot.flags", "text_recovery") and s.get("boot.flags", "nomodeset") for s in samples):
        yield "Basic graphics is expected in LTS text recovery. Use a normal boot to assess desktop acceleration."
    if any(s.status.get(k) == "warn" for s in samples for k in ("desktop.audio", "desktop.portals")):
        yield "Repeat the desktop check after using audio and the file chooser. Some services start only on demand."
    space = [s.get("power.nvidia", "backing_store", {}) for s in samples]
    low = [r["required_mib"] for r in space if r.get("adequate") is False]
    if low:
        yield f"Before suspend, check /var/tmp has at least {max(low)} MiB of writable disk space for all NVIDIA memory plus 5%."
    elif any(s.mode == "installed" and s.nvidia and s.status["power.nvidia"] != "pass" for s in samples):
        yield "Check NVIDIA sleep policy before suspend. Repeat with the current checker in a normal desktop session."
    if any(s.status.get("kernel.linux-lts.nvidia") == "fail" for s in samples):
        yield "Review nvidia-open-lts and its kernel and driver versions. Test Linux LTS separately."
    if not any(s.mode == "installed" and s.status.get("nvidia.telemetry") == "pass" for s in samples):
        yield "No installed NVIDIA sample. GPU readiness remains unknown. Repeat as the regular desktop user on the test machine."


def comparison(samples):
    """Return plain tables shared by the terminal and web editions."""
    labels = LETTERS[:len(samples)]
    runs = []
    for letter, s in zip(labels, samples):
        mode = {"installed": "Installed", "live": "Live ISO", "unknown": "Outside Nautical"}[s.mode]
        if s.get("boot.flags", "text_recovery"):
            mode += " / text"
        runs.append([letter, mode, s.kernel] + [str(s.counts[k]) for k in ("fail", "warn", "skip", "pass")])
    yield "Boot records", ["Run", "Session", "Kernel", "Failed", "Review", "Skipped", "Passed"], runs

    def changes(key, cells):
        return [key] + [v + ("*" if v != cells[0] else "") for v in cells]

    readings = [observations(s) for s in samples]
    rows = [changes(k, [r[k] for r in readings]) for k in readings[0]]
    yield "Session readings", ["Measurement", *labels], rows
    for title, checks in SECTIONS.items():
        yield title, ["Check", *labels], [
            changes(label, [STATUS[s.status.get(key)] for s in samples]) for key, label in checks.items()
        ]


def differences(samples):
    first = samples[0]
    rows = []
    for letter, s in zip(LETTERS[1:], samples[1:]):
        pairs = [(first.status.get(k), s.status.get(k)) for k in CHECKS]
        new = sum(a != "fail" and b == "fail" for a, b in pairs)
        passing = sum(a == "fail" and b == "pass" for a, b in pairs)
        gaps = sum(a in ("pass", "warn", "fail") and b in (None, "skip") for a, b in pairs)
        common = [k for k, v in s.packages.items() if v and first.packages.get(k)]
        changed = sum(s.packages[k] != first.packages[k] for k in common)
        rows.append([letter, str(new), str(passing), str(gaps), f"{changed} of {len(common)}" if common else "Unknown"])
    return "Changes from baseline A", ["Run", "New failures", "Fail to pass", "New gaps", "Revisions changed"], rows


GUARD = ("Use a verified ISO, independent backups and a dedicated test SSD. Keep Windows, Arch and backup drives physically "
         "disconnected. Keep the machine offline. Stop on a boot failure, black screen, GPU fault or failed resume.")
LIMITS = ("These exports cannot establish disk identity, isolation or physical compatibility. A VM can produce "
          "the same indicators. Keep the build and test sequence in a separate private record.")
READINGS = ("VRAM is a sample of the whole GPU. It can miss peaks. Light targets 8 GiB and Full 12 GiB including "
            "the desktop. A budget estimate cannot confirm CUDA or model availability. A LUKS argument alone "
            "cannot prove encryption.")
LEGEND = ("Fail = blocker. Review = warning. Skip = unknown or inapplicable. A dash means no record. "
          "A pass covers only the named observation.")
BASELINE = ("An asterisk marks a result different from A. New gaps are formerly observed checks that were skipped or "
            "absent later. Only revisions known in both runs count. Live and installed sessions naturally differ.")
RECORD = ("Record each outcome by hand. Leave untested items open and give a reason for any skip. "
          "The checker does not perform these tests.")


def plain_table(title, header, rows):
    widths = [max(map(len, col)) for col in zip(header, *rows)]
    lines = ["", title.upper()]
    for row in [header, *rows]:
        lines.append("  ".join(word.ljust(w) for word, w in zip(row, widths)).rstrip())
    return "\n".join(lines)


def render_text(samples):
    summary, readings, *checks = comparison(samples)
    title = "Review failed checks" if any(s.counts["fail"] for s in samples) else "Physical checks pending"
    lines = ["NAUTICAL  /  HARDWARE TRIAL", title, "", textwrap.fill(GUARD), ""]
    lines.extend(textwrap.fill(t, initial_indent="* ", subsequent_indent="  ") for t in highlights(samples))
    lines.extend([plain_table(*summary), plain_table(*readings), "", textwrap.fill(READINGS)])
    if len(samples) > 1:
        lines.extend([plain_table(*differences(samples)), "", textwrap.fill(BASELINE)])
    lines.extend(["", textwrap.fill(LEGEND)])
    lines.extend(plain_table(*section) for section in checks)
    lines.extend(["", "MANUAL CHECKS", textwrap.fill(RECORD)])
    for title, task in MANUAL.values():
        lines.extend(["", f"{title}    [ ] Pass    [ ] Fail    [ ] Skip", textwrap.fill(task)])
    return "\n".join([*lines, "", textwrap.fill(LIMITS), ""])


def html_table(title, header, rows):
    styles = {"Pass": "good", "Review": "warn", "Fail": "bad", "Skip": "muted", "-": "muted"}

    def line(row, headings=False):
        cells = []
        for i, value in enumerate(row):
            tag = "th" if headings or i == 0 else "td"
            rule = 'scope="col"' if headings else 'scope="row"' if not i else (
                f'class="{styles.get(value.rstrip("*"), "")}"')
            cells.append(f"<{tag} {rule}>{escape(value)}</{tag}>")
        return "<tr>" + "".join(cells) + "</tr>"

    return (f'<div class="scroll"><table><caption>{escape(title)}</caption>'
            f'<thead>{line(header, True)}</thead><tbody>' + "".join(map(line, rows)) + "</tbody></table></div>")


def render_html(samples):
    summary, readings, *checks = comparison(samples)
    counts = sum(row.counts["fail"] for row in samples)
    headline = "Review failed checks" if counts else "Physical checks pending"
    tasks = "".join(f'<li><h3>{escape(name)}</h3><p>{escape(task)}</p>'
                    '<small>□ Pass &nbsp; □ Fail &nbsp; □ Skip</small><div class="write">Notes</div></li>'
                    for name, task in MANUAL.values())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nautical | Hardware trial</title><style>{CSS}</style></head>
<body><main><section>
<header><p>✦ &nbsp; NAUTICAL &nbsp; / &nbsp; HARDWARE TRIAL</p>
<h1>{headline}</h1><p>{len(samples)} {'export' if len(samples) == 1 else 'exports'} &nbsp; · &nbsp; 8 manual checks open</p></header>
<p class="guard">{GUARD}</p>
<ul>{''.join('<li>' + escape(t) + '</li>' for t in highlights(samples))}</ul>
{html_table(*summary)}{html_table(*readings)}
<p class="note">{READINGS}</p>
{html_table(*differences(samples)) + '<p class="note">' + BASELINE + '</p>' if len(samples) > 1 else ''}
<p class="note">{LIMITS}</p></section>
<section><h2>Check by check</h2><p>{LEGEND}</p>
{''.join(html_table(*table) for table in checks)}</section>
<section><h2>Physical test record</h2><p>{RECORD} Keep names, serial numbers and credentials off this sheet.</p>
<ol>{tasks}</ol></section>
</main></body></html>
"""


CSS = """
* {box-sizing:border-box}
body {margin:0;background:#e9f1f6;color:#132f48;font:16px/1.45 "Segoe UI",Arial,sans-serif}
main {max-width:980px;margin:auto}
section {margin:24px 12px;padding:clamp(16px,4vw,42px);background:white;border-radius:18px}
header {background:linear-gradient(120deg,#0c2748,#1a5675);color:white;border-radius:12px;padding:24px 28px;
        border-bottom:4px solid #ebac7d}
header p {font-size:.84em;margin:0;letter-spacing:.06em}
h1,h2,h3 {line-height:1.15;font-weight:650}
h1 {font-size:clamp(24px,4vw,38px);margin:10px 0}
h2 {font-size:1.55em;margin:1.4em 0 0}
h2:first-child {margin:0}
p {margin:.75em 0}
.guard {padding:12px 16px;border-left:4px solid #cc7642;background:#fff3e9;color:#703916}
ul {padding-left:1.3em}
li::marker {color:#176585;font-weight:700}
.note {font-size:.91em;color:#415d70}
.scroll {overflow:auto}
table {width:100%;border-collapse:collapse;font-size:.92em;font-variant-numeric:tabular-nums}
caption {text-align:left;color:#115b7d;font-size:1.15em;font-weight:650;padding:1.1em 0 .4em}
th,td {border-bottom:1px solid #d5e2ea;padding:.46em .6em;text-align:center;white-space:nowrap}
th:first-child {text-align:left}
thead {background:#e9f4fa;color:#204861}
tbody th {font-weight:500}
.good {color:#146453}
.warn {color:#925007;font-weight:650}
.bad {color:#9d2727;background:#fff1eb;font-weight:700}
.muted {color:#566f81}
ol {display:grid;grid-template-columns:1fr 1fr;gap:0 2em;padding-left:1.6em}
ol li {border-top:1px solid #b8cdd9;padding:.8em 0;break-inside:avoid}
h3 {font-size:1em;margin:0}
ol p {font-size:.92em;margin:.45em 0}
small {font-weight:650;color:#24536a}
.write {display:none}
@media(max-width:660px) {ol {grid-template-columns:1fr}}
@page {size:A4 portrait;margin:12mm}
@media print {
  body {background:white;font-size:10pt;line-height:1.25}
  section {margin:0;padding:0}
  section+section {break-before:page}
  header {background:none;color:#132f48;border-radius:0;padding:0 0 .7em}
  h1 {font-size:21pt}
  h2 {font-size:15pt;margin-top:.9em}
  .scroll {overflow:visible}
  table {break-inside:avoid;font-size:9pt}
  caption {padding:.55em 0 .16em}
  th,td {padding:.10em .24em;white-space:normal;overflow-wrap:anywhere}
  ol {display:block;margin:.6em 0}
  ol li {padding:.6em 0;min-height:28mm}
  ol p {font-size:9.5pt;margin:.4em 0}
  .write {display:inline-block;width:65%;margin-left:1.5em;padding-bottom:.5em;
          color:#415d70;font-size:9pt;border-bottom:1px solid #9aabb8}
  p {margin:.48em 0}
}
"""


def local_path(name):
    path = Path(name)
    require(not name.replace("\\", "/").startswith("//") and "://" not in name and ".." not in path.parts
            and path.name,
            "Use a local file without parent references.")
    if os.name == "nt":
        reserved = r"(?i)(con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])"
        require((not path.drive or path.root) and all(
            ":" not in part and part.rstrip(" .") == part and
            not re.fullmatch(reserved, part.split(".")[0].rstrip())
            for part in path.parts[bool(path.anchor):]), "Unsupported Windows path.")
    else:
        require(not (path.is_absolute() and len(path.parts) > 1 and path.parts[1] in ("dev", "sys", "proc")),
                "System device paths are unsupported.")
    for folder in reversed(path.parents):
        info = folder.lstat()
        require(stat.S_ISDIR(info.st_mode) and not getattr(info, "st_reparse_tag", 0), "Use a real directory without links.")
    return path


def read_sample(path):
    require(path.suffix.lower() == ".json", "Inputs must be local .json files.")
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and not getattr(before, "st_reparse_tag", 0)
            and 0 < before.st_size <= LIMIT, "Expected a regular JSON file of at most 256 KiB.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        require(os.path.samestat(before, os.fstat(source.fileno())), "The input changed while opening.")
        payload = source.read(LIMIT + 1)
        require(len(payload) == before.st_size, "The input length changed.")
    data = json.loads(payload.decode("utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=reject_number, parse_float=reject_number)
    return Sample(data)


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise Invalid("Provide one to six local .json exports and optional --output FILE.html or FILE.txt.")


def main(argv=None):
    parser = Parser(prog="qualify.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("reports", nargs="+", metavar="REPORT.json", help="First export is baseline A.")
    parser.add_argument("-o", "--output", help="Create a new .html or .txt file. Default prints text.")
    try:
        args = parser.parse_args(argv)
        require(1 <= len(args.reports) <= len(LETTERS), "Compare one to six exports at a time.")
        samples = []
        for i, name in enumerate(args.reports):
            try:
                samples.append(read_sample(local_path(name)))
            except Invalid as exc:
                raise Invalid(f"Report {LETTERS[i]}. {exc}") from None
            except (OSError, ValueError, RecursionError, TypeError, OverflowError):
                raise Invalid(f"Report {LETTERS[i]}. Cannot read a valid UTF-8 JSON export.") from None
        if args.output is None:
            print(render_text(samples), end="")
        else:
            path = local_path(args.output)
            extension = path.suffix.lower()
            require(extension in (".txt", ".html"), "Choose .html or .txt for the new output file.")
            content = render_html(samples) if extension == ".html" else render_text(samples)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            with os.fdopen(os.open(path, flags, 0o600), "wb") as dest:
                dest.write(content.encode("utf-8"))
            print("Report saved. Manual physical checks are still open.")
        return int(any(s.counts["fail"] for s in samples))
    except Invalid as exc:
        print(str(exc), file=sys.stderr)
    except FileExistsError:
        print("The output exists. Choose a new name.", file=sys.stderr)
    except (OSError, ValueError):
        print("Output failed. Check the destination and discard any incomplete file.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
