#!/usr/bin/env python3
"""Sample idle load and compare an installed Hyprland desktop to a local display plan."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import time


IDLE_RAM_BUDGET_MIB = 2048
IDLE_CPU_BUDGET_PCT = 5.0
IDLE_BAR_METRICS_CPU_MAX_PCT = 2.0
WATCH = "nautical-bar-metrics"


def process_stat(raw, page_kib):
    # comm may include whitespace and closing parentheses. Use PID + start
    # ticks as identity so a PID reused during a sample won't inherit CPU time.
    left, right = raw.index("("), raw.rindex(")")
    name = raw[left + 1:right]
    values = raw[right + 1:].split()
    key = (int(raw[:left]), int(values[19]))
    return key, (name, int(values[11]) + int(values[12]), max(0, int(values[21])) * page_kib)


def processes():
    page_kib = os.sysconf("SC_PAGE_SIZE") // 1024
    table = {}
    for directory in Path("/proc").iterdir():
        if not directory.name.isdecimal():
            continue
        try:
            key, (name, ticks, rss) = process_stat(
                (directory / "stat").read_text(errors="replace"), page_kib)
            # Script comm can be truncated, or the interpreter's name. Never
            # export command lines, user names, cgroup paths or process IDs.
            if name.startswith(("python", "nautical-bar-me")):
                argv = (directory / "cmdline").read_bytes().split(b"\0")
                if any(arg.rsplit(b"/", 1)[-1] == WATCH.encode() for arg in argv[:2]) and b"--watch" in argv:
                    name = WATCH
            table[key] = name, ticks, rss
        except (OSError, ValueError, IndexError):
            continue
    return table


def memory_breakdown(table):
    # Sample only once, after the timed run. smaps can be costly. Never
    # escalate privileges to read another user's processes.
    pss = {}
    for key, (_, _, rss) in table.items():
        if not rss:
            continue
        directory = Path("/proc") / str(key[0])
        try:
            data = (directory / "smaps_rollup").read_text()
            if process_stat((directory / "stat").read_text(errors="replace"), 1)[0] != key:
                continue
            pss[key] = next(int(row.split()[1]) for row in data.splitlines() if row.startswith("Pss:"))
        except (OSError, ValueError, IndexError, StopIteration):
            continue
    groups = {}
    for group in ("user.slice", "system.slice", "machine.slice", "init.scope"):
        try:
            amount = (Path("/sys/fs/cgroup") / group / "memory.current").read_text()
            groups[group] = round(int(amount) / 1048576, 1)
        except (OSError, ValueError):
            continue
    return pss, groups


def process_summary(snapshots, hz, pss, groups):
    stats = {}
    watchers = []
    for at, rows in snapshots:
        watchers.append({key for key, row in rows.items() if row[0] == WATCH})
    elapsed = snapshots[-1][0] - snapshots[0][0]
    for (at, before), (end, after) in zip(snapshots, snapshots[1:]):
        for key in before.keys() & after.keys():
            name, ticks, rss = after[key]
            delta = ticks - before[key][1]
            if delta < 0 or end <= at:
                continue
            percentage = 100 * delta / hz / (end - at)
            row = stats.setdefault(key, dict(name=name, ticks=0, peak_pct=0, rss_peak_kib=0))
            row["ticks"] += delta
            row["peak_pct"] = max(row["peak_pct"], round(percentage, 2))
            row["rss_peak_kib"] = max(row["rss_peak_kib"], rss, before[key][2])
    for key, row in stats.items():
        row["mean_pct"] = round(100 * row.pop("ticks") / hz / elapsed, 2)
        row["pss_end_kib"] = pss.get(key)

    def top(field):
        positive = [row for row in stats.values() if row[field]]
        return sorted(positive, key=lambda r: (-r[field], r["name"]))[:12]

    stable = len(watchers[0]) == 1 and all(w == watchers[0] for w in watchers)
    return {"single_watcher": stable,
            "watcher_cpu_pct": max((r["mean_pct"] for r in stats.values() if r["name"] == WATCH), default=None),
            "ui_running": any(row[0] == "nautical-ui" for row in snapshots[-1][1].values()),
            "model_running": any(row[0] == "llama-server" for row in snapshots[-1][1].values()),
            "top_cpu_peak": top("peak_pct"), "top_rss": top("rss_peak_kib"),
            "top_readable_pss": top("pss_end_kib"), "cgroup_mib_end": groups}


def failures(summary, procs):
    problems = []
    if summary["used_mib_peak"] > IDLE_RAM_BUDGET_MIB:
        problems.append("Used RAM exceeded 2048 MiB")
    if summary["cpu_max_10s_pct"] is None or summary["cpu_max_10s_pct"] > IDLE_CPU_BUDGET_PCT:
        problems.append("A ten-second CPU average exceeded 5% or was unavailable")
    if summary["single_core_peak_pct"] is None or summary["single_core_peak_pct"] >= 100:
        problems.append("A core reached saturation or per-core data was unavailable")
    if not procs["single_watcher"] or procs["watcher_cpu_pct"] is None:
        problems.append("Expected one continuous Waybar metrics process")
    elif procs["watcher_cpu_pct"] > IDLE_BAR_METRICS_CPU_MAX_PCT:
        problems.append("Waybar metrics used over 2% of one core")
    if procs["ui_running"] or procs["model_running"]:
        problems.append("Close the assistant and stop the local model before testing idle")
    return problems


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
    windows = [statistics.mean(cpu[i:i + 10]) for i in range(len(cpu) - 9)]
    memory = [m for _, m in samples]
    return {"samples": len(cpu), "cpu_median_pct": round(statistics.median(cpu), 2),
            "cpu_max_10s_pct": round(max(windows), 2) if windows else None,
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
    parser.add_argument("--processes", action="store_true", help="Include process names, CPU, RSS, PSS and slices")
    parser.add_argument("--gate", action="store_true", help="Check idle budgets after closing apps (implies --processes)")
    args = parser.parse_args()
    if args.gate and args.seconds < 10:
        parser.error("Idle budget requires at least ten seconds")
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
    samples = []
    snapshots = []
    start = time.monotonic()
    for i in range(args.seconds + 1):
        time.sleep(max(0, start + i - time.monotonic()))
        samples.append(observe())
        if args.processes or args.gate:
            snapshots.append((time.monotonic(), processes()))
    report["idle_sample"] = summarize(samples)
    if snapshots:
        report["processes"] = process_summary(snapshots, os.sysconf("SC_CLK_TCK"),
                                              *memory_breakdown(snapshots[-1][1]))
    if args.gate:
        report["idle_failures"] = failures(report["idle_sample"], report["processes"])
    print(json.dumps(report, indent=2))
    return int(bool(report.get("idle_failures")) or any(not row["match"] for row in report.get("displays", {}).values()))


if __name__ == "__main__":
    raise SystemExit(main())
