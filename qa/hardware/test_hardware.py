"""Synthetic inputs only. The test process never probes a disk, GPU or desktop session."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PROBE = runpy.run_path(str(Path(__file__).with_name("nautical-hardware-check")))
BASE = PROBE["BOOT_MEDIA"]
MODELS = PROBE["MODEL_ROOT"]
PRIVATE = "private-user-name"
IDENTIFIER = "07c02b31-1c5b-4fcb-9269-d33868510b56"
SERIAL = "SERIAL-UNSAFE-908"
EFI = "/sys/firmware/efi/efivars/{}-8be4df61-93ca-11d2-aa0d-00e098032b8c"
GPU = "/sys/bus/pci/devices/0000:01:00.0"


class Fixture:
    def __init__(self, live=False):
        self.calls = []
        self.uid = 1000
        self.session = "/run/user/1000"
        self.env = dict(XDG_SESSION_TYPE="wayland", XDG_CURRENT_DESKTOP="Hyprland",
                        WAYLAND_DISPLAY="wayland-1", DISPLAY=":0", HYPRLAND_INSTANCE_SIGNATURE=IDENTIFIER,
                        LIBGL_ALWAYS_SOFTWARE="", WLR_RENDERER="")
        self.kinds = {
            "/sys/firmware/efi": "dir", "/sys/module/nvidia": "dir",
            "/dev/nvidiactl": "char", "/dev/nvidia0": "char",
            self.session + "/wayland-1": "socket", self.session + "/bus": "socket",
            self.session + "/pipewire-0": "socket", "/opt/nautical/runtime/gpu/bin/vllm": "file",
            "/usr/bin/llama-server": "file", MODELS + "/light": "dir",
        }
        self.version = "7.3.8-arch1-1"
        self.lts = "6.18.68-1-lts"
        self.files = {
            "/usr/share/nautical/os-release": 'ID=nautical\nID_LIKE=arch\nDESCRIPTION="' + PRIVATE + '"',
            "/proc/sys/kernel/osrelease": self.version,
            "/proc/cpuinfo": "model name : AMD Ryzen 5 9600X 6-Core Processor\nserial : " + SERIAL,
            "/proc/meminfo": "MemTotal:       32000000 kB\n",
            "/sys/firmware/efi/fw_platform_size": "64",
            EFI.format("SecureBoot"): bytes(5), EFI.format("SetupMode"): bytes(5),
            "/sys/kernel/security/lockdown": "none [integrity] confidentiality",
            "/proc/cmdline": "quiet rd.luks.name=" + IDENTIFIER + "=vault user=" + PRIVATE,
            "/boot/grub/grub.cfg": "linux /vmlinuz-linux root=UUID=" + IDENTIFIER +
            "\nlinux /vmlinuz-linux-lts rw\nnautical-text-recovery\nlinux /vmlinuz-linux-lts rw\n",
            GPU + "/class": "0x030000", GPU + "/vendor": "0x10de", GPU + "/power/runtime_status": "active",
            "/sys/module/nvidia/version": "599.80.01",
            "/sys/module/nvidia_drm/parameters/modeset": "Y",
            "/sys/module/nvidia_drm/parameters/fbdev": "Y",
            "/sys/class/drm/card0-DP-1/status": "connected", "/sys/class/drm/card0-DP-1/enabled": "enabled",
            "/sys/power/state": "freeze mem disk", "/sys/power/mem_sleep": "s2idle [deep]",
            "/proc/driver/nvidia/params": "PreserveVideoMemoryAllocations: 1\nOtherField: " + SERIAL,
            "/etc/nautical/model-profile": "light",
            MODELS + "/light/model.safetensors": b"test", MODELS + "/light/config.json": "{}",
            MODELS + "/light/tokenizer.json": "{}", MODELS + "/light/SHA256SUMS": "fixture",
            MODELS + "/light/nautical-model.json": '{"fine_tuned": true, "owner":"' + PRIVATE + '"}',
            MODELS + "/light.gguf": b"GGUF\x03\0\0\0",
        }
        self.directories = {
            "/usr/lib/modules": [self.version, self.lts],
            "/sys/bus/pci/devices": ["0000:01:00.0"],
            "/sys/class/drm": ["card0", "card0-DP-1", "renderD128"],
        }
        self.hashes = {}
        for name, version in (("linux", self.version), ("linux-lts", self.lts)):
            path = "/usr/lib/modules/" + version
            boot = (BASE + "/boot/x86_64" if live else "/boot") + "/"
            self.files[path + "/pkgbase"] = name
            self.files[path + "/modules.dep"] = "\n".join(
                "extramodules/" + n + ".ko.zst:" for n in ("nvidia", "nvidia-drm", "nvidia-modeset", "nvidia-uvm"))
            self.files[path + "/modules.builtin"] = "kernel/fs/btrfs/btrfs.ko"
            self.files[boot + "vmlinuz-" + name] = bytes(514) + b"HdrS"
            self.files[boot + "initramfs-" + name + ".img"] = b"070701" + bytes(12)
            self.hashes[boot + "vmlinuz-" + name] = name.encode()
            self.hashes[path + "/vmlinuz"] = name.encode()
        if live:
            self.kinds[BASE] = "dir"
            self.files["/usr/lib/calamares/nautical-disk-guard"] = "dedicated-disk-v2"
            self.env.update(XDG_SESSION_TYPE="x11", XDG_CURRENT_DESKTOP="Openbox",
                            WAYLAND_DISPLAY="", HYPRLAND_INSTANCE_SIGNATURE="")
            self.kinds.pop("/sys/module/nvidia")
        self.gpu_csv = "NVIDIA GeForce RTX 5060 Ti, 599.80.01, 16311, 15042, 12.0\n"
        self.portal = True
        self.audio = "active"
        self.broken_module = False
        self.unavailable = set()

    def names(self, path):
        if path in self.directories:
            return sorted(self.directories[path])
        if path in (MODELS + "/light", MODELS + "/full"):
            return sorted(p.rsplit("/", 1)[1] for p in self.files if p.startswith(path + "/"))
        raise AssertionError("Unexpected directory request")

    def kind(self, path):
        return self.kinds.get(path, "file" if path in self.files or path in self.hashes else "missing")

    def driver(self, path):
        return "nvidia"

    def digest(self, path):
        return self.hashes.get(path)

    def raw(self, path, limit):
        if any(p in path for p in ("/home/", "/var/log/", "edid", "shadow", "keyring", "/etc/passwd")):
            raise AssertionError("Private data request")
        data = self.files.get(path)
        if data is None:
            return None
        return (data if isinstance(data, bytes) else data.encode())[:limit]

    def query(self, *args):
        self.calls.append(args)
        if args[0] in self.unavailable:
            return None
        if args[0] == "pacman":
            return "\n".join(name + (" 599.80.01-1" if name == "nvidia-utils" else " 1.0-1")
                             for name in PROBE["PACKAGES"]) + "\n" + PRIVATE + " 1.0-1\n"
        if args[0] == "nvidia-smi":
            return self.gpu_csv
        if args[0] == "modinfo":
            if args[4] == "version":
                return "599.80.01"
            return ("wrong-version" if self.broken_module else args[2]) + " SMP"
        if args[0] == "systemctl":
            return (f"pipewire.service loaded {self.audio} running {PRIVATE}\n"
                    "wireplumber.service loaded active running WirePlumber\n"
                    "pipewire-pulse.service loaded active running Pulse service\n")
        if args[0] == "busctl":
            return "b true" if self.portal else "b false"
        raise AssertionError("Unknown subprocess")


class HardwareChecks(unittest.TestCase):
    def collect(self, host, gpu=True):
        # Every machine access must go through Fixture, even on a Linux CI runner.
        with patch.object(subprocess, "run", side_effect=AssertionError("A real command was requested")), \
                patch.object(os, "open", side_effect=AssertionError("A real file was requested")), \
                patch.object(os, "listdir", side_effect=AssertionError("A real directory was requested")):
            result = PROBE["Report"](host, gpu).run()
        buf = StringIO()
        with redirect_stdout(buf):
            PROBE["human"](result)
        for secret in (PRIVATE, IDENTIFIER, SERIAL, "0000:01:00.0", "/run/user/1000"):
            self.assertNotIn(secret, json.dumps(result) + buf.getvalue())
        self.assertEqual(set(result["manual"].values()), {"not_run"})
        return result

    def test_reference_machine_and_stable_json(self):
        host = Fixture()
        report = self.collect(host)
        self.assertEqual(json.dumps(report, sort_keys=True), json.dumps(self.collect(host), sort_keys=True))
        checks = report["checks"]
        self.assertEqual(report["counts"]["fail"], 0)
        for key in ("kernel.linux", "kernel.linux-lts", "kernel.linux.nvidia", "kernel.linux-lts.nvidia",
                    "boot.uefi", "desktop.session", "desktop.portals", "desktop.audio", "power.suspend",
                    "nvidia.driver", "nvidia.telemetry", "models.install", "models.light"):
            self.assertEqual(checks[key]["status"], "pass", key)
        self.assertEqual(checks["models.full"]["status"], "skip")
        self.assertEqual(checks["models.service"]["evidence"]["state"], "not-loaded")
        gpu = checks["nvidia.telemetry"]["evidence"]["gpus"][0]
        self.assertEqual(gpu["model"], "RTX 5060 Ti")
        self.assertEqual(gpu["compute_capability"], "12.0")
        self.assertTrue(gpu["full_memory_gate"])
        self.assertTrue(all(c[0] in ("busctl", "systemctl", "pacman", "modinfo", "nvidia-smi") for c in host.calls))
        for args in host.calls:
            if args[0] == "busctl":
                self.assertIn("NameHasOwner", args)
            if args[0] == "systemctl":
                self.assertIn("list-units", args)

    def test_live_skip_and_secure_boot_warning(self):
        host = Fixture(live=True)
        host.files[EFI.format("SecureBoot")] = bytes(4) + b"\x01"
        report = self.collect(host)
        self.assertEqual(report["mode"], "live")
        self.assertEqual(report["checks"]["boot.secure_boot"]["status"], "fail")
        self.assertEqual(report["checks"]["kernel.linux"]["status"], "pass")
        for key in ("kernel.linux-lts", "models.install", "nvidia.telemetry", "desktop.portals", "desktop.audio"):
            self.assertEqual(report["checks"][key]["status"], "skip")
        self.assertFalse(any(c[0] == "nvidia-smi" for c in host.calls))

    def test_no_gpu_contact_when_unavailable_or_disabled(self):
        for mode in ("off", "sleep", "no-node", "no-driver", "root"):
            host = Fixture()
            if mode == "sleep":
                host.files[GPU + "/power/runtime_status"] = "suspended"
            elif mode == "no-node":
                host.kinds.pop("/dev/nvidia0")
            elif mode == "no-driver":
                host.kinds.pop("/sys/module/nvidia")
            elif mode == "root":
                host.uid = 0
            report = self.collect(host, mode != "off")
            self.assertEqual(report["checks"]["nvidia.telemetry"]["status"], "skip")
            self.assertFalse(any(c[0] == "nvidia-smi" for c in host.calls))

    def test_mismatch_unavailable_and_failed_backends(self):
        host = Fixture()
        host.hashes["/boot/vmlinuz-linux-lts"] = b"mismatch"
        host.broken_module = True
        host.audio = "failed"
        host.portal = False
        host.files["/etc/nautical/model-profile"] = "full"
        host.files.pop(EFI.format("SecureBoot"))
        checks = self.collect(host)["checks"]
        for key in ("kernel.linux-lts", "kernel.linux.nvidia", "desktop.audio", "models.install"):
            self.assertEqual(checks[key]["status"], "fail")
        self.assertEqual(checks["desktop.portals"]["status"], "warn")
        self.assertEqual(checks["boot.secure_boot"]["status"], "skip")
        host.unavailable = {"modinfo", "pacman", "busctl", "systemctl", "nvidia-smi"}
        checks = self.collect(host)["checks"]
        for key in ("kernel.linux.nvidia", "packages", "desktop.portals", "desktop.audio", "nvidia.telemetry"):
            self.assertEqual(checks[key]["status"], "skip")

    def test_none_and_full_disclosure(self):
        host = Fixture()
        host.files["/etc/nautical/model-profile"] = "none"
        self.assertEqual(self.collect(host)["checks"]["models.install"]["status"], "pass")
        for original in list(host.files):
            if "/light/" in original:
                host.files[original.replace("/light/", "/full/")] = host.files[original]
        host.kinds[MODELS + "/full"] = "dir"
        host.files["/etc/nautical/model-profile"] = "full"
        host.files[MODELS + "/full/nautical-model.json"] = '{"fine_tuned":false}'
        checks = self.collect(host)["checks"]
        self.assertIn("upstream", checks["models.full"]["message"].lower())
        self.assertEqual(checks["models.install"]["status"], "pass")
        host.files[MODELS + "/full/nautical-model.json"] = '{"fine_tuned":"false"}'
        self.assertIsNone(self.collect(host)["checks"]["models.full"]["evidence"]["fine_tuned"])

    def test_untrusted_text_and_memory_boundaries(self):
        host = Fixture()
        host.files["/proc/sys/kernel/osrelease"] = "6.8.1-" + PRIVATE
        host.gpu_csv = f"{SERIAL}, 599.80.01, 8192, 4864, {PRIVATE}\n"
        host.env["XDG_CURRENT_DESKTOP"] = PRIVATE
        host.env["WAYLAND_DISPLAY"] = "../" + PRIVATE
        gpu = self.collect(host)["checks"]["nvidia.telemetry"]["evidence"]["gpus"][0]
        self.assertEqual(gpu["model"], "other NVIDIA")
        self.assertIsNone(gpu["compute_capability"])
        self.assertTrue(gpu["light_memory_gate"])
        self.assertFalse(gpu["full_memory_gate"])
        host.gpu_csv = "NVIDIA GeForce RTX 5060 Ti, 599.80.01, 8192, 4863, 12.0\n"
        gpu = self.collect(host)["checks"]["nvidia.telemetry"]["evidence"]["gpus"][0]
        self.assertFalse(gpu["light_memory_gate"])

    def test_automatic_vram_gates_include_desktop_load_and_default_limits(self):
        # (total MiB, free MiB, Light, Full). The two session targets are independent.
        for total, free, light, full in (
                (8192, 8192, True, False),    # 85% default fraction limits Full.
                (12288, 8192, True, True),   # Exactly 1 GiB left after Full's minimum.
                (16384, 12288, True, True),  # Exactly 3,840 MiB remain for Light.
                (16384, 12287, False, True),
                (16384, 11520, False, True),  # Exactly 7,168 MiB remain for Full.
                (16384, 11519, False, False),
                (16384, 10240, False, False),
                (16384, 0, False, False)):
            with self.subTest(total=total, free=free):
                row = f"NVIDIA GeForce RTX 5060 Ti, 599.80.01, {total}, {free}, 12.0"
                gpu, = PROBE["nvidia_rows"](row, True)
                self.assertEqual(gpu["after_desktop_reserve_mib"], max(0, free - 1024))
                self.assertEqual((gpu["light_memory_gate"], gpu["full_memory_gate"]), (light, full))

    def test_non_nautical_refuses_extended_probes(self):
        host = Fixture()
        host.files["/usr/share/nautical/os-release"] = "ID=arch\n"
        report = self.collect(host)
        self.assertEqual(report["result"], "fail")
        self.assertFalse(host.calls)

    def test_public_cli_json_with_skips_never_touches_host(self):
        main = PROBE["main"]
        host = Fixture()
        host.files["/proc/sys/kernel/osrelease"] = host.lts
        host.kinds.pop(host.session + "/bus")
        buf = StringIO()
        with patch.dict(main.__globals__, Local=lambda: host), patch.object(sys, "platform", "linux"), \
                patch.object(sys, "argv", ["nautical-hardware-check", "--json", "--no-gpu-query"]), \
                patch.object(subprocess, "run", side_effect=AssertionError("Real command")), redirect_stdout(buf):
            self.assertEqual(main(), 0)
        report = json.loads(buf.getvalue())
        self.assertEqual(report["schema"], "nautical-hardware-v1")
        self.assertEqual(report["result"], "partial")
        self.assertTrue(report["checks"]["kernel.linux-lts"]["evidence"]["running"])
        self.assertEqual(report["checks"]["desktop.audio"]["status"], "skip")
        self.assertFalse(any(c[0] in ("busctl", "systemctl", "nvidia-smi") for c in host.calls))

    def test_command_boundary_uses_fixed_environment_and_discards_stderr(self):
        mock_host = SimpleNamespace(session="/run/user/1000")
        fake = SimpleNamespace(stdout=b"b true\n", returncode=0)
        with patch.object(subprocess, "run", return_value=fake) as run:
            answer = PROBE["Local"].query(mock_host, "busctl", "--user", "call")
        self.assertEqual(answer, "b true\n")
        self.assertEqual(run.call_args.args[0], ["/usr/bin/busctl", "--user", "call"])
        options = run.call_args.kwargs
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertEqual(options["env"]["DBUS_SESSION_BUS_ADDRESS"], "unix:path=/run/user/1000/bus")
        self.assertNotIn("USER", options["env"])
        self.assertLessEqual(options["timeout"], 5)
        self.assertFalse(options.get("shell", False))


if __name__ == "__main__":
    unittest.main(verbosity=2)
