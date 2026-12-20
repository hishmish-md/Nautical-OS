"""No GPU, display server or administrative permissions required."""
from pathlib import Path
import runpy
import unittest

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


if __name__ == "__main__":
    unittest.main()
