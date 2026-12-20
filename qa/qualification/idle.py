#!/usr/bin/env python3
"""Sample idle load and compare an installed Hyprland desktop to a local display plan."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import time


def observe():
    lines = [row.split() for row in Path("/proc/stat").read_text().splitlines()
             if row.startswith("cpu")]
    # Guest time is already present in the user and nice counters.
    counters = {}
    for line in lines:
        ticks = [int(x) for x in line[1:9]]
        counters[line[0]] = (sum(ticks), ticks[3] + ticks[4])
    memory = {line.split(":")[0]: int(line.split()[1])
              for line in Path("/proc/meminfo").read_text().splitlines()
              if line.startswith(("MemTotal:", "MemAvailable:"))}
    return counters, (memory["MemTotal"] - memory["MemAvailable"]) / 1024


def summarize(samples):
    cpu = []
    core_peak = []
    for (before, _), (after, _) in zip(samples, samples[1:]):
        total, idle = before["cpu"]
        end, rest = after["cpu"]
        if end <= total or not 0 <= rest - idle <= end - total:
            raise ValueError("CPU counters reset during sampling")
        cpu.append(100 * (1 - (rest - idle) / (end - total)))
        for name in (before.keys() & after.keys()) - {"cpu"}:
            ticks = after[name][0] - before[name][0]
            quiet = after[name][1] - before[name][1]
            if ticks > 0 and 0 <= quiet <= ticks:
                core_peak.append(100 * (1 - quiet / ticks))
    memory = [m for _, m in samples]
    return {"samples": len(cpu), "cpu_median_pct": round(statistics.median(cpu), 2),
            "cpu_peak_pct": round(max(cpu), 2),
            "single_core_peak_pct": round(max(core_peak), 2) if core_peak else None,
            "intervals_at_least_90_pct": sum(c >= 90 for c in cpu),
            "used_mib_median": round(statistics.median(memory)), "used_mib_peak": round(max(memory))}


def displays(monitors, plan):
    result = {}
    for output, target in plan.items():
        found = [m for m in monitors if m.get("name") == output and not m.get("disabled")]
        if len(found) != 1:
            result[output] = {"match": False, "reason": "Missing, disabled or duplicate output"}
            continue
        m = found[0]
        fields = ("width", "height", "refreshRate", "scale", "transform")
        actual = {k: m.get(k) for k in fields}
        # Hyprland versions can report rotated pixel dimensions for odd transforms.
        width, height, hz, scale, transform = target
        sizes = [(width, height)]
        if transform % 2:
            sizes.append((height, width))
        try:
            ok = ((actual["width"], actual["height"]) in sizes
                  and abs(actual["refreshRate"] - hz) <= 0.25
                  and abs(actual["scale"] - scale) <= 0.01
                  and actual["transform"] == transform)
        except TypeError:
            ok = False
        result[output] = {"match": ok, "observed": actual, "vrr_active": bool(m["vrr"]) if m.get("vrr") in (0, 1) else None}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--plan", type=Path, help="Optional local display plan JSON")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600 or os.geteuid() == 0:
        parser.error("Use an ordinary user and a duration of 1 to 600 seconds")
    report = {"schema": 1, "kernel": os.uname().release}
    if args.plan:
        plan = json.loads(args.plan.read_text(encoding="utf8"))
        if not isinstance(plan, dict) or not plan:
            parser.error("Display plan must be a non-empty object")
        try:
            result = subprocess.run(["/usr/bin/hyprctl", "monitors", "-j"], timeout=5,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
            report["displays"] = displays(json.loads(result.stdout), plan)
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
            parser.error("No valid display reading. Run inside Hyprland with a valid plan.")
    samples = [observe()]
    for _ in range(args.seconds):
        time.sleep(1)
        samples.append(observe())
    report["idle_sample"] = summarize(samples)
    print(json.dumps(report, indent=2))
    return 0 if all(row["match"] for row in report.get("displays", {}).values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
