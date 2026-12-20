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
            "/proc/driver/nvidia/params": ("UseKernelSuspendNotifiers: 1\nPreserveVideoMemoryAllocations: 1\n"
                                           'TemporaryFilePath: "/var/tmp"\nOtherField: ' + SERIAL),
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
            self.files["/usr/lib/calamares/nautical-disk-guard"] = "dedicated-disk-v3"
            self.env.update(XDG_SESSION_TYPE="x11", XDG_CURRENT_DESKTOP="Openbox",
                            WAYLAND_DISPLAY="", HYPRLAND_INSTANCE_SIGNATURE="")
            self.kinds.pop("/sys/module/nvidia")
        self.gpu_csv = "NVIDIA GeForce RTX 5060 Ti, 599.80.01, 16311, 15042, 12.0\n"
        self.portal = True
        self.audio = "active"
        self.space_checks = 0
        self.available = 24 * 1024 * PROBE["MIB"] + 123
        self.hooks = dict.fromkeys(PROBE["SLEEP_HOOKS"], "disabled")
        for key in self.hooks:
            self.kinds[f"/usr/lib/systemd/system/nvidia-{key}.service"] = "file"
        self.missing_packages = set()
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

    def var_tmp_available(self):
        self.space_checks += 1
        return self.available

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
                             for name in PROBE["PACKAGES"] if name not in self.missing_packages) + "\n" + PRIVATE + " 1.0-1\n"
        if args[0] == "nvidia-smi":
            return self.gpu_csv
        if args[0] == "modinfo":
            if args[4] == "version":
                return "599.80.01"
            return ("wrong-version" if self.broken_module else args[2]) + " SMP"
        if args[0] == "systemctl":
            if "--system" in args:
                return "".join(f"nvidia-{name}.service {state} {PRIVATE}\n" for name, state in self.hooks.items())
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
                    "nvidia.driver", "nvidia.telemetry", "power.nvidia", "models.install", "models.light"):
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
            if args[0] == "systemctl" and "--user" in args:
                self.assertIn("list-units", args)
            if args[0] == "systemctl" and "--system" in args:
                self.assertEqual(args, ("systemctl", "--system", "--no-pager", "--no-legend", "--plain",
                                        "list-unit-files", "nvidia-suspend.service", "nvidia-resume.service",
                                        "nvidia-hibernate.service"))

    def test_nvidia_sleep_modes_need_matching_policy_and_enabled_state(self):
        for notifier, preserve, state, expected in (
                ("1", "1", "disabled", "pass"), ("1", "2", "disabled", "pass"),
                ("1", "2", "enabled", "warn"), ("1", "0", "disabled", "warn"),
                ("1", "1", "static", "skip"), ("1", "1", "enabled-runtime", "skip"),
                ("0", "1", "enabled", "pass"), ("0", "1", "masked", "warn"),
                ("0", "1", "disabled", "warn"), ("0", "2", "enabled", "warn"),
                ("0", "0", "enabled", "warn"), ("?", "1", "enabled", "skip"),
                ("1", "?", "disabled", "skip"), ("?", "?", "disabled", "skip")):
            with self.subTest(notifier=notifier, preserve=preserve, state=state):
                host = Fixture()
                host.files["/proc/driver/nvidia/params"] = (
                    f"UseKernelSuspendNotifiers: {notifier}\nPreserveVideoMemoryAllocations: {preserve}\n"
                    "TemporaryFilePath: /var/tmp\n")
                host.hooks = dict.fromkeys(host.hooks, state)
                check = self.collect(host)["checks"]["power.nvidia"]
                self.assertEqual(check["status"], expected)
        host = Fixture()
        host.hooks["resume"] = "enabled"
        self.assertEqual(self.collect(host)["checks"]["power.nvidia"]["status"], "warn")
        host.unavailable.add("systemctl")
        self.assertEqual(self.collect(host)["checks"]["power.nvidia"]["status"], "skip")
        host = Fixture()
        host.hooks.pop("suspend")
        self.assertEqual(self.collect(host)["checks"]["power.nvidia"]["status"], "skip")
        del host.kinds["/usr/lib/systemd/system/nvidia-suspend.service"]
        self.assertEqual(self.collect(host)["checks"]["power.nvidia"]["status"], "pass")
        host.files["/proc/driver/nvidia/params"] = "UseKernelSuspendNotifiers: 0\nPreserveVideoMemoryAllocations: 1"
        host.hooks = dict.fromkeys(host.hooks, "enabled")
        self.assertEqual(self.collect(host)["checks"]["power.nvidia"]["status"], "warn")

    def test_backing_store_uses_all_nvidia_vram_and_rounds_up(self):
        host = Fixture()
        host.gpu_csv = "NVIDIA GeForce RTX 5060 Ti, 599.80.01, 16384, 5100, 12.0\n"
        for gpu_count, required in [(1, 17204), (2, 25805)]:
            if gpu_count == 2:
                second = "0000:02:00.0"
                host.directories["/sys/bus/pci/devices"].append(second)
                for suffix in ("/class", "/vendor", "/power/runtime_status"):
                    host.files["/sys/bus/pci/devices/" + second + suffix] = host.files[GPU + suffix]
                incomplete = self.collect(host)["checks"]["power.nvidia"]
                self.assertEqual(incomplete["status"], "skip")
                self.assertIsNone(incomplete["evidence"]["backing_store"]["required_mib"])
                host.gpu_csv += "NVIDIA GeForce RTX 2060, 599.80.01, 8192, 7000, 7.5\n"
            for deficit in (0, 1):
                host.available = required * PROBE["MIB"] - deficit
                report = self.collect(host)
                policy = report["checks"]["power.nvidia"]
                self.assertEqual(policy["status"], "warn" if deficit else "pass")
                self.assertEqual(policy["evidence"]["backing_store"],
                                 dict(var_tmp=True, required_mib=required, adequate=not deficit))
                self.assertNotIn(str(host.available), json.dumps(report))
                if deficit:
                    self.assertEqual(report["result"], "warn")
                    self.assertIn("/var/tmp", policy["message"])
                    self.assertIn(str(required), policy["message"])

    def test_backing_store_unknown_states_and_privacy(self):
        for mode in ("off", "live", "unavailable", "custom", "suspended", "missing", "duplicate"):
            host = Fixture(live=mode == "live")
            params = "/proc/driver/nvidia/params"
            if mode == "unavailable":
                host.available = None
            if mode == "custom":
                host.files[params] = host.files[params].replace("/var/tmp", "/home/" + PRIVATE)
            if mode == "suspended":
                host.files[GPU + "/power/runtime_status"] = "suspended"
            if mode == "missing":
                host.files[params] = host.files[params].replace("TemporaryFilePath:", "Other:")
            if mode == "duplicate":
                host.files[params] += "\nTemporaryFilePath: /home/" + PRIVATE
            check = self.collect(host, mode != "off")["checks"]["power.nvidia"]
            self.assertEqual(check["status"], "skip", mode)
            self.assertEqual(host.space_checks, int(mode == "unavailable"))
            if mode != "live":
                self.assertIsNone(check["evidence"]["backing_store"]["adequate"])

    def test_var_tmp_probe_reads_fixed_location_and_no_disk_identifiers(self):
        # Exercise the Linux-specific boundary with all files and commands mocked.
        host = SimpleNamespace(query=lambda *args: "btrfs\n")
        stats = SimpleNamespace(f_flag=0, f_bavail=17, f_frsize=4096)
        with patch.object(os, "open", return_value=85) as opened, patch.object(os, "close") as closed, \
                patch.object(os, "fstatvfs", return_value=stats, create=True), \
                patch.object(os, "O_DIRECTORY", 128, create=True), patch.object(os, "O_CLOEXEC", 256, create=True), \
                patch.object(os, "O_NOFOLLOW", 512, create=True), patch.object(os, "ST_RDONLY", 1, create=True):
            probe = PROBE["Local"].var_tmp_available
            self.assertEqual(probe(host), 17 * 4096)
            opened.assert_called_once_with("/var/tmp", os.O_RDONLY | 128 | 256 | 512)
            closed.assert_called_once_with(85)
            stats.f_flag = 1
            self.assertEqual(probe(host), 0)
            stats.f_flag = 0
            host.query = lambda *args: "tmpfs"
            self.assertIsNone(probe(host))
            opened.side_effect = PermissionError(PRIVATE)
            self.assertIsNone(probe(host))
            opened.side_effect = FileNotFoundError(PRIVATE)
            self.assertEqual(probe(host), 0)

    def test_missing_nvidia_package_alerts_only_on_installed_nvidia(self):
        for package in ("nvidia-utils", "nvidia-open", "nvidia-open-lts"):
            host = Fixture()
            host.missing_packages.add(package)
            check = self.collect(host)["checks"]["packages"]
            self.assertEqual(check["status"], "warn")
            self.assertEqual(check["evidence"]["missing_or_unrecognized"], [package])
            for alternate in (Fixture(live=True), Fixture()):
                if BASE not in alternate.kinds:
                    alternate.files[GPU + "/vendor"] = "0x1002"
                    alternate.driver = lambda _: "amdgpu"
                alternate.missing_packages.add(package)
                self.assertEqual(self.collect(alternate)["checks"]["packages"]["status"], "pass")
                self.assertFalse(any("--system" in c for c in alternate.calls))
        host = Fixture()
        deps = f"/usr/lib/modules/{host.lts}/modules.dep"
        host.files[deps] = "kernel/fs/btrfs/btrfs.ko:"
        checks = self.collect(host)["checks"]
        self.assertEqual(checks["kernel.linux.nvidia"]["status"], "pass")
        self.assertEqual(checks["kernel.linux-lts.nvidia"]["status"], "fail")
        self.assertIn("nvidia-open-lts", checks["kernel.linux-lts.nvidia"]["message"])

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
        self.assertFalse(any(c[0] in ("busctl", "nvidia-smi") or "--user" in c for c in host.calls))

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
