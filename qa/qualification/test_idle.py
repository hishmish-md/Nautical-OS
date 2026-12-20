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
