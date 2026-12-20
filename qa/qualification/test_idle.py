"""No GPU, display server or administrative permissions required."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import mock_open, patch

tool = runpy.run_path(Path(__file__).with_name("idle.py"))
displays = tool["displays"]
summarize = tool["summarize"]


class IdleTests(unittest.TestCase):
    def test_busy_core_can_hide_in_total(self):
        one = ({"cpu": (0, 0), "cpu0": (0, 0)}, 1024)
        two = ({"cpu": (1200, 1100), "cpu0": (100, 0)}, 1280)
        result = summarize([one, two])
        self.assertEqual(result["cpu_peak_pct"], 8.33)
        self.assertEqual(result["single_core_peak_pct"], 100)
        self.assertEqual(result["used_mib_peak"], 1280)
        with self.assertRaises(ValueError):
            summarize([two, one])

    def test_rotation_and_fractional_refresh(self):
        plan = {"A": [1920, 1080, 165, 1, 3]}
        screen = dict(name="A", width=1080, height=1920, refreshRate=164.955,
                      scale=1, transform=3, serial="must stay private")
        result = displays([screen], plan)
        self.assertTrue(result["A"]["match"])
        self.assertNotIn("serial", repr(result))
        for change in (dict(transform=1), dict(scale=1.5), dict(refreshRate=60),
                       dict(disabled=True), dict(width=1440), dict(refreshRate=None)):
            self.assertFalse(displays([screen | change], plan)["A"]["match"])
        self.assertFalse(displays([], plan)["A"]["match"])
        self.assertFalse(displays([screen, screen], plan)["A"]["match"])

    def test_dual_panel_modes_and_private_fields(self):
        plan = {"DP-3": [3840, 2160, 160, 1.5, 2], "DP-4": [1920, 1080, 165, 1, 3]}
        primary = dict(name="DP-3", width=3840, height=2160, refreshRate=160.0,
                       scale=1.5, transform=2, vrr=True, description="private")
        portrait = dict(name="DP-4", width=1920, height=1080, refreshRate=164.955,
                        scale=1.0, transform=3, vrr=0, serial="private")
        for reading in (portrait, portrait | dict(width=1080, height=1920)):
            result = displays([primary, reading], plan)
            self.assertTrue(all(row["match"] for row in result.values()))
            self.assertNotIn("private", repr(result))
        for key, value in (("scale", True), ("scale", 1.25), ("width", "private"),
                           ("transform", 1), ("refreshRate", float("nan")), ("refreshRate", 164.7)):
            row = displays([primary, portrait | {key: value}], plan)["DP-4"]
            self.assertFalse(row["match"])
            self.assertIn("reason", row)
            self.assertNotIn("private", repr(row))
        self.assertFalse(displays([primary | {"transform": 0}, portrait], plan)["DP-3"]["match"])

    def test_plan_errors_are_private_and_precede_device_calls(self):
        for raw in [b'{', b'{"A":[1,2,3,1,0],"A":[1,2,3,1,0]}', b'{"A":[1920,1080,60,true,1]}',
                    b'{"A":[1,2,NaN,1,1]}', b'{"A":[1,2,3,1,8]}', b'{"../private":[1,2,3,1,0]}',
                    b'{"A":[]}', b'{"A":[1,2,3,1,0]}' + b" " * 65536]:
            err = StringIO()
            with patch.object(Path, "open", mock_open(read_data=raw)), \
                    patch.object(os, "geteuid", return_value=1000, create=True), \
                    patch.object(os, "uname", return_value=SimpleNamespace(release="test"), create=True), \
                    patch.object(sys, "argv", ["idle.py", "--plan", "private.json"]), \
                    patch.object(subprocess, "run", side_effect=AssertionError("device query")), \
                    redirect_stderr(err), self.assertRaises(SystemExit) as exc:
                tool["main"]()
            self.assertEqual(exc.exception.code, 2)
            self.assertNotIn("private", err.getvalue())

    def test_keyboard_uses_main_layout_only_and_never_identifiers(self):
        keyboard = tool["keyboard"]
        row = dict(name="private", address="private", rules="private", layout="us,ara", main=True,
                   active_keymap="English (US)", capsLock=False, numLock=True)
        for keymap, active in [("English (US)", "us"), ("Arabic", "arabic"), ("private", "other")]:
            result = keyboard({"keyboards": [row | dict(main=False), row | dict(active_keymap=keymap)]})
            self.assertEqual(result, dict(keyboards=2, configured=["us", "arabic"], state="observed",
                                          active=active, caps_lock=False, num_lock=True))
        self.assertEqual(keyboard({"keyboards": [row, row]})["state"], "ambiguous")
        for devices in (None, {}, {"keyboards": []}, {"keyboards": [{"layout": "private"}]}):
            result = keyboard(devices)
            self.assertEqual(result["state"], "unavailable")
            self.assertIsNone(result["active"])
            self.assertIsNone(result["caps_lock"])
            self.assertNotIn("private", repr(result))

    def test_keyboard_unavailable_keeps_idle_evidence(self):
        out = StringIO()
        counter = iter([({"cpu": (0, 0), "cpu0": (0, 0)}, 1000), ({"cpu": (100, 98), "cpu0": (100, 98)}, 1020)])
        with patch.object(os, "geteuid", return_value=1000, create=True), \
                patch.object(os, "uname", return_value=SimpleNamespace(release="test"), create=True), \
                patch.object(time, "sleep"), patch.dict(tool["main"].__globals__, observe=counter.__next__), \
                patch.object(sys, "argv", ["idle.py", "--keyboard", "--seconds", "1"]), \
                patch.object(subprocess, "run", side_effect=OSError("private")) as run, redirect_stdout(out):
            self.assertEqual(tool["main"](), 1)
        self.assertEqual(run.call_args.args[0], ["/usr/bin/hyprctl", "devices", "-j"])
        self.assertNotIn("private", out.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report["keyboard"]["state"], "unavailable")
        self.assertEqual(report["idle_sample"]["samples"], 1)

    def test_stat_comm_and_pid_reuse(self):
        fields = ["R"] + ["0"] * 21
        fields[11], fields[12], fields[19], fields[21] = "11", "3", "97", "40"
        self.assertEqual(tool["process_stat"]("73 (a) c) " + " ".join(fields), 4),
                         ((73, 97), ("a) c", 14, 160)))
        first = {(73, 97): ("task", 31, 512)}
        last = {(73, 98): ("task", 200, 100)}
        self.assertFalse(tool["process_summary"]([(0, first), (1, last)], 100, {}, {})["top_cpu_peak"])

    def test_headroom_and_process_checks(self):
        key = (3, 1)
        start = {key: (tool["WATCH"], 1, 750)}
        end = {key: (tool["WATCH"], 2, 850)}
        p = tool["process_summary"]([(0, start), (1, end)], 100, {key: 215}, {})
        self.assertEqual(p["watcher_cpu_pct"], 1.0)
        self.assertEqual(p["top_readable_pss"][0]["pss_end_kib"], 215)
        counters = [({"cpu": (100 * i, 95 * i), "cpu0": (100 * i, 95 * i)}, 2048)
                    for i in range(11)]
        idle = summarize(counters)
        self.assertFalse(tool["failures"](idle, p))
        for k, v in [("single_watcher", False), ("watcher_cpu_pct", 2.1),
                     ("ui_running", True), ("model_running", True)]:
            self.assertTrue(tool["failures"](idle, p | {k: v}))
        for k, v in [("used_mib_peak", 2049), ("single_core_peak_pct", 100),
                     ("cpu_max_10s_pct", None), ("cpu_max_10s_pct", 5.01)]:
            self.assertTrue(tool["failures"](idle | {k: v}, p))
        double = end | {(4, 1): (tool["WATCH"], 1, 50)}
        self.assertFalse(tool["process_summary"]([(0, start), (1, double)], 100, {}, {})["single_watcher"])

    def test_gate_rejects_partial_cores_and_unrounded_excesses(self):
        healthy = dict(single_watcher=True, watcher_cpu_pct=2.0, ui_running=False, model_running=False)
        for case in ("healthy", "over_cpu", "over_ram", "missing", "reset"):
            ticks = 94996 if case == "over_cpu" else 95000
            samples = [({"cpu": (i * 100000, i * ticks), "cpu0": (i * 50000, i * 47500),
                         "cpu1": (i * 50000, i * 47500)}, 2048.4 if case == "over_ram" else 2048)
                       for i in range(11)]
            if case == "missing":
                del samples[3][0]["cpu1"]
            if case == "reset":
                samples[3][0]["cpu1"] = (0, 0)
            self.assertEqual(bool(tool["failures"](summarize(samples), healthy)), case != "healthy", case)
        start = {(3, 1): (tool["WATCH"], 0, 512)}
        end = {(3, 1): (tool["WATCH"], 20, 512)}
        self.assertGreater(tool["process_summary"]([(0, start), (9.99, end)], 100, {}, {})["watcher_cpu_pct"], 2)
        for name in ("llama-server", "vllm", "VLLM::EngineCore"):
            busy = end | {(4, 1): (name, 0, 512)}
            self.assertTrue(tool["process_summary"]([(0, start), (10, busy)], 100, {}, {})["model_running"])


if __name__ == "__main__":
    unittest.main()
