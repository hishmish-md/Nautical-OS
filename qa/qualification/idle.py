#!/usr/bin/env python3
"""Sample idle load and compare an installed Hyprland desktop to a local display plan."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import time


IDLE_RAM_BUDGET_MIB = 2048
IDLE_CPU_BUDGET_PCT = 5.0
IDLE_BAR_METRICS_CPU_MAX_PCT = 2.0
WATCH = "nautical-bar-metrics"
DISPLAY_FIELDS = ("width", "height", "refreshRate", "scale", "transform")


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
                with (directory / "cmdline").open("rb") as stream:
                    argv = stream.read(4096).split(b"\0")
                if any(arg.rsplit(b"/", 1)[-1] == WATCH.encode() for arg in argv[:2]) and b"--watch" in argv:
                    name = WATCH
                elif any(arg.rsplit(b"/", 1)[-1] == b"vllm" for arg in argv[:2]) and b"serve" in argv:
                    name = "vllm"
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
    watcher_usage = []
    for key, row in stats.items():
        mean = 100 * row.pop("ticks") / hz / elapsed
        if row["name"] == WATCH:
            watcher_usage.append(mean)
        row["mean_pct"] = round(mean, 2)
        row["pss_end_kib"] = pss.get(key)

    def top(field):
        positive = [row for row in stats.values() if row[field]]
        return sorted(positive, key=lambda r: (-r[field], r["name"]))[:12]

    stable = len(watchers[0]) == 1 and all(w == watchers[0] for w in watchers)
    return {"single_watcher": stable,
            "watcher_cpu_pct": max(watcher_usage, default=None),
            "ui_running": any(row[0] == "nautical-ui" for row in snapshots[-1][1].values()),
            "model_running": any(row[0] in ("llama-server", "vllm") or row[0].startswith("VLLM::")
                                 for row in snapshots[-1][1].values()),
            "top_cpu_peak": top("peak_pct"), "top_rss": top("rss_peak_kib"),
            "top_readable_pss": top("pss_end_kib"), "cgroup_mib_end": groups}


def failures(summary, procs):
    problems = []
    if summary["used_mib_peak"] > IDLE_RAM_BUDGET_MIB:
        problems.append("Used RAM exceeded 2048 MiB")
    if summary["cpu_max_10s_pct"] is None or summary["cpu_max_10s_pct"] > IDLE_CPU_BUDGET_PCT:
        problems.append("A ten-second CPU average exceeded 5% or was unavailable")
    if summary["single_core_peak_pct"] is None:
        problems.append("Incomplete per-core counters. Repeat after CPU activity has settled")
    elif summary["single_core_peak_pct"] >= 100:
        problems.append("A core reached saturation. Review the busiest processes")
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
    cores = samples[0][0].keys() - {"cpu"}
    complete = bool(cores)
    for (before, _), (after, _) in zip(samples, samples[1:]):
        total, idle = before["cpu"]
        end, rest = after["cpu"]
        if end <= total or not 0 <= rest - idle <= end - total:
            raise ValueError("CPU counters reset during sampling")
        cpu.append(100 * ((end - total) - (rest - idle)) / (end - total))
        if before.keys() - {"cpu"} != cores or after.keys() - {"cpu"} != cores:
            complete = False
            continue
        for name in cores:
            ticks = after[name][0] - before[name][0]
            quiet = after[name][1] - before[name][1]
            if ticks > 0 and 0 <= quiet <= ticks:
                core_peak.append(100 * (ticks - quiet) / ticks)
            else:
                complete = False
    windows = [statistics.mean(cpu[i:i + 10]) for i in range(len(cpu) - 9)]
    memory = [m for _, m in samples]
    return {"samples": len(cpu), "cpu_median_pct": round(statistics.median(cpu), 2),
            "cpu_max_10s_pct": max(windows, default=None),
            "cpu_peak_pct": round(max(cpu), 2),
            "single_core_peak_pct": max(core_peak) if complete else None,
            "intervals_at_least_90_pct": sum(c >= 90 for c in cpu),
            "used_mib_median": round(statistics.median(memory)), "used_mib_peak": max(memory)}


def valid_mode(mode):
    if not isinstance(mode, list) or len(mode) != 5:
        return False
    width, height, hz, scale, transform = mode
    return (all(type(n) is int and 0 < n <= 65536 for n in (width, height))
            and type(hz) in (float, int) and 0 < hz <= 10000
            and type(scale) in (float, int) and 0 < scale <= 64
            and type(transform) is int and 0 <= transform <= 7)


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate keys")
    return obj


def display_plan(path):
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Oversized plan")
    plan = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)
    if (not isinstance(plan, dict) or not plan
            or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", key) or not valid_mode(value)
                   for key, value in plan.items())):
        raise ValueError("Invalid plan")
    return plan


def displays(monitors, plan):
    if not isinstance(monitors, list) or not all(isinstance(m, dict) for m in monitors):
        raise ValueError("Invalid monitor inventory")
    result = {}
    for output, target in plan.items():
        found = [m for m in monitors if m.get("name") == output and not m.get("disabled")]
        if len(found) != 1:
            result[output] = {"match": False, "reason": "Missing, disabled or duplicate output"}
            continue
        m = found[0]
        actual = {k: m.get(k) for k in DISPLAY_FIELDS}
        if not valid_mode(list(actual.values())):
            result[output] = {"match": False, "reason": "Invalid or incomplete mode. Check Hyprland Displays."}
            continue
        # Hyprland versions can report rotated pixel dimensions for odd transforms.
        width, height, hz, scale, transform = target
        sizes = [(width, height)]
        if transform % 2:
            sizes.append((height, width))
        differences = []
        if (actual["width"], actual["height"]) not in sizes:
            differences.append("resolution")
        if not math.isclose(actual["refreshRate"], hz, abs_tol=0.25):
            differences.append("refresh rate")
        if abs(actual["scale"] - scale) > 0.01 + 1e-9:
            differences.append("scale")
        if actual["transform"] != transform:
            differences.append("transform")
        result[output] = {"match": not differences, "observed": actual,
                          "vrr_active": bool(m["vrr"]) if m.get("vrr") in (0, 1) else None}
        if differences:
            result[output]["reason"] = "Review " + ", ".join(differences) + " in display settings."
    return result


def keyboard(devices):
    # Do not export device names, addresses, raw keymap names or XKB options.
    data = dict(state="unavailable", keyboards=None, configured=[], active=None, caps_lock=None,
                num_lock=None, reason="Run inside Hyprland and check the keyboard layout in Settings.")
    rows = devices.get("keyboards") if isinstance(devices, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return data
    data["keyboards"] = len(rows)
    if not rows:
        return data
    primary = [row for row in rows if row.get("main") in (True, 1)]
    if len(rows) > 1 and len(primary) != 1:
        data.update(state="ambiguous", reason="Multiple keyboards. Verify the layout on the keyboard in use.")
        return data
    row = rows[0] if len(rows) == 1 else primary[0]
    layout = row.get("layout")
    if isinstance(layout, str):
        for code in layout.lower().split(",")[:4]:
            if code.strip():
                data["configured"].append({"us": "us", "ara": "arabic"}.get(code.strip(), "other"))
    for key, output in (("capsLock", "caps_lock"), ("numLock", "num_lock")):
        if row.get(key) in (True, False):
            data[output] = bool(row[key])
    active = row.get("active_keymap")
    if isinstance(active, str) and (keymap := active.strip().lower()):
        if keymap in ("us", "english (us)"):
            data["active"] = "us"
        elif keymap in ("ara", "arabic") or keymap.startswith("arabic ("):
            data["active"] = "arabic"
        else:
            data["active"] = "other"
        data["state"] = "observed"
        del data["reason"]
    return data


def hypr_query(kind):
    try:
        result = subprocess.run(["/usr/bin/hyprctl", kind, "-j"], timeout=5,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
        return json.loads(result.stdout, object_pairs_hook=unique_keys)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--plan", type=Path, help="Optional local display plan JSON")
    parser.add_argument("--keyboard", action="store_true", help="Read active Hyprland layout and lock indicators")
    parser.add_argument("--processes", action="store_true", help="Include process names, CPU, RSS, PSS and slices")
    parser.add_argument("--gate", action="store_true", help="Check idle budgets after closing apps (implies --processes)")
    args = parser.parse_args()
    if args.gate and args.seconds < 10:
        parser.error("Idle budget requires at least ten seconds")
    if not 1 <= args.seconds <= 600 or os.geteuid() == 0:
        parser.error("Use an ordinary user and a duration of 1 to 600 seconds")
    report = {"schema": 1, "kernel": os.uname().release}
    if args.plan:
        try:
            plan = display_plan(args.plan)
        except (OSError, ValueError, RecursionError):
            parser.error("Use a readable JSON object with unique connector names and [width, height, Hz, scale, transform].")
        try:
            report["displays"] = displays(hypr_query("monitors"), plan)
        except ValueError:
            parser.error("No valid display reading. Run inside Hyprland.")
    if args.keyboard:
        report["keyboard"] = keyboard(hypr_query("devices"))
    samples = []
    snapshots = []
    start = time.monotonic()
    for i in range(args.seconds + 1):
        time.sleep(max(0, start + i - time.monotonic()))
        try:
            samples.append(observe())
            if args.processes or args.gate:
                snapshots.append((time.monotonic(), processes()))
        except (OSError, ValueError, KeyError, IndexError):
            parser.error("CPU or memory counters unavailable. Check access to /proc and retry.")
    try:
        report["idle_sample"] = summarize(samples)
    except (ValueError, KeyError):
        parser.error("CPU counters unavailable or reset during the sample. Retry on a settled desktop.")
    if snapshots:
        report["processes"] = process_summary(snapshots, os.sysconf("SC_CLK_TCK"),
                                              *memory_breakdown(snapshots[-1][1]))
    if args.gate:
        report["idle_failures"] = failures(report["idle_sample"], report["processes"])
    print(json.dumps(report, indent=2))
    return int(bool(report.get("idle_failures"))
               or (args.keyboard and report["keyboard"]["state"] != "observed")
               or any(not row["match"] for row in report.get("displays", {}).values()))


if __name__ == "__main__":
    raise SystemExit(main())
