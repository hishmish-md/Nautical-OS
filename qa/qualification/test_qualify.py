"""Offline tests. Exercise the real export format through its in-memory host fixture."""
from contextlib import redirect_stderr, redirect_stdout
import copy
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import runpy
import socket
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).absolute().parent
TOOL = runpy.run_path(HERE / "qualify.py")
MOCK = runpy.run_path(HERE.parent / "hardware" / "test_hardware.py")
Sample, Invalid = TOOL["Sample"], TOOL["Invalid"]


def export(mode="installed", query=True):
    host = MOCK["Fixture"](live=mode == "live")
    if mode in ("lts", "text"):
        host.files["/proc/sys/kernel/osrelease"] = host.lts
    if mode == "text":
        host.files["/proc/cmdline"] = "nomodeset systemd.unit=multi-user.target"
        host.env.update(WAYLAND_DISPLAY="", DISPLAY="", XDG_SESSION_TYPE="tty")
    if mode == "unknown":
        host.files["/usr/share/nautical/os-release"] = "ID=arch"
    if mode == "missing":
        host.kinds[MOCK["MODELS"]] = "link"
        host.unavailable.update(("pacman", "systemctl", "modinfo", "busctl"))
        host.files.pop(MOCK["EFI"].format("SecureBoot"))
    if mode == "partial":
        host.audio, host.portal = "inactive", False
    if mode == "fail":
        host.audio, host.broken_module = "failed", True
        host.files["/etc/nautical/model-profile"] = "full"
    if mode == "nogpu":
        host.directories["/sys/bus/pci/devices"] = []
    if mode == "busy":
        host.gpu_csv = "NVIDIA GeForce RTX 5060 Ti, 599.80.01, 16384, 11520, 12.0"
    return MOCK["PROBE"]["Report"](host, query).run()


class SafeHTML(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag in {"script", "iframe", "base", "img", "a", "link", "form", "object", "embed"}:
            raise AssertionError(tag)
        for name, _ in attrs:
            if name.startswith("on") or name in ("src", "href", "data", "srcdoc"):
                raise AssertionError(name)


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "private-owner.json"
        self.source.write_text(json.dumps(export()), encoding="utf-8")

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), \
                patch.object(socket, "socket", side_effect=AssertionError("network")), \
                patch.object(subprocess, "Popen", side_effect=AssertionError("external command")):
            result = TOOL["main"]([str(a) for a in args])
        self.assertNotIn("private-owner", out.getvalue() + err.getvalue())
        return result, out.getvalue(), err.getvalue()

    def test_complete_trial_observations_keep_manual_checks_open(self):
        modes = ("live", "installed", "lts", "text", "busy", "missing")
        reports = [Sample(export(m)) for m in modes]
        self.assertEqual([TOOL["captures"](s) for s in reports[:4]],
                         ["Live ISO", "Linux", "Linux LTS", "LTS console"])
        text = TOOL["render_text"](reports)
        self.assertEqual(text.count("[ ] Pass"), 8)
        self.assertIn("All four session indicators", text)
        self.assertIn("Hyprland*", text)
        self.assertIn("Secure Boot was unreadable", text)
        self.assertEqual(TOOL["observations"](reports[4])["Default GPU budget fits"], "Full")
        self.assertIn("Physical checks pending", text)

    def test_blockers_and_unknowns_stay_distinct(self):
        for mode in ("live", "unknown", "missing", "nogpu", "partial", "fail", "installed"):
            self.source.write_text(json.dumps(export(mode, query=False)), encoding="utf-8")
            code, report, err = self.cli(self.source)
            self.assertEqual(code, int(mode in ("unknown", "fail")), (mode, err))
            self.assertEqual("Review failed checks" in report, bool(code))
            self.assertIn("GPU readiness remains unknown", report)
            self.assertIn("Missing boot evidence", report)
            if mode == "fail":
                self.assertIn("Audio services", report)
            if mode == "partial":
                self.assertIn("after using audio", report)

    def test_a_skip_never_counts_as_fixing_a_failure(self):
        baseline = Sample(export("fail"))
        other = Sample(export("installed"))
        lost = Sample(export("missing"))
        rows = TOOL["differences"]([baseline, other, lost])[2]
        self.assertGreater(int(rows[0][2]), 0)
        self.assertLess(int(rows[1][2]), int(rows[0][2]))
        self.assertGreater(int(rows[1][3]), 0)
        self.source.write_text(json.dumps(export("fail")), encoding="utf-8")
        later = self.root / "later.json"
        later.write_text(json.dumps(export()), encoding="utf-8")
        result = self.root / "summary.html"
        self.assertEqual(self.cli(self.source, later, "-o", result)[0], 1)
        self.assertIn("Review failed checks", result.read_text(encoding="utf-8"))

    def test_versions_counted_without_echoing_identifiers_or_prose(self):
        first = export()
        later = copy.deepcopy(first)
        later["packages"]["linux"] = "9.8.76543-1"
        later["checks"]["system"]["message"] = "<script>private-owner</script>\x1b[31m\u202e"
        samples = [Sample(first), Sample(later)]
        web = TOOL["render_html"](samples)
        SafeHTML().feed(web)
        self.assertIn("default-src 'none'", web)
        self.assertIn("@media print", web)
        self.assertNotIn("url(", web)
        for content in (web, TOOL["render_text"](samples)):
            self.assertIn("1 of 34", content)
            for hidden in ("private-owner", "\x1b", "\u202e", "9.8.76543", "599.80.01", "7.3.8-arch1"):
                self.assertNotIn(hidden, content)

    def test_invalid_schema_counts_evidence_and_cross_checks(self):
        for keys, value in [
            ("schema", "other"), ("mode", "live"), ("result", "pass"), ("counts.pass", True),
            ("manual.fallback-and-unlock", "pass"), ("packages.linux", "secret"),
            ("checks.system.status", "invented"), ("checks.system.message", 1),
            ("checks.system.evidence.mode", "unknown"), ("checks.system.evidence.host", "hidden"),
        ]:
            doc = export()
            node = doc
            *parents, last = keys.split(".")
            for key in parents:
                node = node[key]
            node[last] = value
            with self.subTest(keys=keys), self.assertRaises(Invalid):
                Sample(doc)
        for key, prop, value in [("boot.secure_boot", "secure_boot", True),
                                 ("boot.uefi", "uefi", False), ("models.light", "detected", False),
                                 ("boot.uefi", "bits", 32), ("kernel.linux", "running", False),
                                 ("kernel.linux-lts", "btrfs", False),
                                 ("desktop.session", "session", "<svg>"),
                                 ("models.install", "profile", "full"), ("desktop.audio", "socket", 1)]:
            doc = export()
            doc["checks"][key]["evidence"][prop] = value
            with self.subTest(key=key), self.assertRaises(Invalid):
                Sample(doc)
        for key in ["kernel.linux", "models.full", "desktop.portals"]:
            doc = export()
            del doc["checks"][key]
            with self.assertRaises(Invalid):
                Sample(doc)

    def test_inconsistent_gpu_counters_and_unsafe_labels(self):
        for key, value in [("free_mib", -1), ("free_mib", True), ("free_mib", 999999),
                           ("light_memory_gate", False), ("model", "<img src=x>"),
                           ("after_desktop_reserve_mib", 0)]:
            doc = export()
            doc["checks"]["nvidia.telemetry"]["evidence"]["gpus"][0][key] = value
            with self.subTest(key=key), self.assertRaises(Invalid):
                Sample(doc)

    def test_current_and_legacy_nvidia_power_evidence(self):
        for preserve, expected in [(True, "skip"), (None, "skip"), (False, "warn")]:
            doc = export()
            doc["checks"]["power.nvidia"]["evidence"] = dict(
                preserve_video_memory=preserve, unit_files={"suspend": True, "resume": True})
            before = copy.deepcopy(doc)
            sample = Sample(doc)
            self.assertEqual(doc, before)
            self.assertEqual(sample.status["power.nvidia"], expected)
            self.assertEqual(sample.counts["pass"], doc["counts"]["pass"] - 1)
            self.assertEqual(sample.counts[expected], doc["counts"][expected] + 1)
            self.assertIn("Check NVIDIA sleep policy", TOOL["render_text"]([sample]))
        for field, value in [("preserve_video_memory", False), ("kernel_suspend_notifiers", 1),
                             ("kernel_suspend_notifiers", None), ("kernel_suspend_notifiers", False),
                             ("unit_enabled", {"resume": True}),
                             ("unit_enabled", {"resume": None, "suspend": False, "hibernate": False})]:
            doc = export()
            doc["checks"]["power.nvidia"]["evidence"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(Invalid):
                Sample(doc)

    def test_nvidia_policy_and_missing_package_round_trip(self):
        host = MOCK["Fixture"]()
        host.missing_packages.add("nvidia-open-lts")
        host.files["/proc/driver/nvidia/params"] = ("UseKernelSuspendNotifiers: 0\nPreserveVideoMemoryAllocations: 1\n"
                                                    "TemporaryFilePath: /var/tmp")
        host.hooks = dict.fromkeys(host.hooks, "enabled")
        for state, expected in [("enabled", "pass"), ("disabled", "warn"), ("unknown", "skip")]:
            host.hooks["resume"] = state
            doc = MOCK["PROBE"]["Report"](host, True).run()
            sample = Sample(doc)
            self.assertEqual(sample.status["power.nvidia"], expected)
            self.assertEqual(sample.status["packages"], "warn")
            doc["checks"]["packages"]["evidence"]["missing_or_unrecognized"] = []
            with self.assertRaises(Invalid):
                Sample(doc)

    def test_space_requirements_and_legacy_power_rollup(self):
        doc = export()
        del doc["checks"]["power.nvidia"]["evidence"]["backing_store"]
        self.assertEqual(Sample(doc).status["power.nvidia"], "skip")
        host = MOCK["Fixture"]()
        host.available = 123456789
        doc = MOCK["PROBE"]["Report"](host, True).run()
        sample = Sample(doc)
        self.assertEqual(sample.status["power.nvidia"], "warn")
        for render in (TOOL["render_text"], TOOL["render_html"]):
            report = render([sample])
            self.assertIn("/var/tmp", report)
            self.assertIn("17127 MiB", report)
            self.assertNotIn(str(host.available), report)
        for field, value in (("var_tmp", False), ("required_mib", True), ("adequate", True),
                             ("required_mib", 16311), ("raw_path", "private")):
            altered = copy.deepcopy(doc)
            altered["checks"]["power.nvidia"]["evidence"]["backing_store"][field] = value
            with self.subTest(field=field), self.assertRaises(Invalid):
                Sample(altered)

    def test_malformed_input_never_creates_output(self):
        dest = self.root / "out.html"
        broken = self.root / "broken.json"
        for raw in (b"{", b'{"mode":0,"mode":0}', b'{"name":NaN}', b"false", b"\xff",
                    b"[" * 4000, b"0" * (TOOL["LIMIT"] + 1)):
            broken.write_bytes(raw)
            code, report, err = self.cli(self.source, broken, "--output", dest)
            self.assertEqual((code, report), (2, ""))
            self.assertIn("Report B", err)
            self.assertFalse(dest.exists())

    def test_exclusive_private_outputs_and_bounds(self):
        for ext in (".html", ".txt"):
            path = self.root / ("result" + ext)
            self.assertEqual(self.cli("--output", path, self.source)[0], 0)
            expected = path.read_bytes()
            self.assertTrue(expected)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(self.cli("-o", path, self.source)[0], 2)
            self.assertEqual(expected, path.read_bytes())
        self.assertEqual(self.cli(*([self.source] * 7))[0], 2)
        self.assertEqual(self.cli("--private-owner")[0], 2)
        self.assertEqual(self.cli("//private-owner/sharing/remote.json")[0], 2)
        with self.assertRaises(Invalid):
            TOOL["local_path"]("/\\private-owner/sharing/remote.json")
        if os.name == "nt":
            for path in ("conin$.txt", "C:private-owner.json", "NUL .json", "COM¹.json", "private:owner.json"):
                with self.subTest(path=path), self.assertRaises(Invalid):
                    TOOL["local_path"](path)
        self.assertEqual(self.cli(self.source, "--output", self.source)[0], 2)

    def test_symlinks_are_rejected(self):
        original = Path.lstat
        for location, mode in [(self.source, stat.S_IFLNK), (self.source, stat.S_IFREG),
                               (self.root, stat.S_IFDIR)]:
            def redirected(path):
                return (SimpleNamespace(st_mode=mode, st_reparse_tag=0xa000000c)
                        if path == location else original(path))
            with patch.object(Path, "lstat", redirected):
                self.assertEqual(self.cli(self.source)[0], 2)
                if location == self.root:
                    with self.assertRaises(Invalid):
                        TOOL["local_path"](str(self.root / "output.html"))
        if os.name != "posix":
            return  # The Windows fixtures above cover both links and junctions without privileges.
        linked = self.root / "link.json"
        linked.symlink_to(self.source)
        self.assertEqual(self.cli(linked)[0], 2)
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.cli(alias / self.source.name)[0], 2)
        self.assertEqual(self.cli(self.source, "-o", alias / "result.html")[0], 2)
        self.assertFalse((self.root / "result.html").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
