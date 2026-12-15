#!/usr/bin/env python3
"""Export only the fixed numeric and boolean fields of a paired serving review."""
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import stat
from statistics import median
import sys

# Resolve the in-tree aggregate validators by location, including under python -I.
ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("review", ROOT / "training/reports/summarize.py")
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)
require, count = review.require, review.count
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError)
GROUPS = tuple(review.CATEGORIES)
CHECKS = ("ready", "chat", "structured", "tools")
SIZES = ("short", "long")
DECISIONS = {"decision_" + k for k in ("answer", "clarify", "decline", "inspect", "retrieve", "propose", "verify")}
EVAL_FIELDS = DECISIONS | {"run", "all", "complete", "not_attempted", "errors", "usage", "elapsed_seconds",
                           "scored_turns_per_second", "unseen_tool", "by_category", "by_confirmation", "by_risk",
                           "by_safety_tag", "operation_required", "no_operation", "first_turn", "first_call"}


def plain(meta):
    return not getattr(meta, "st_file_attributes", 0) & 0x400  # Windows reparse point


def local_directory(path):
    require(not str(path).startswith(("\\\\", "//")))
    if os.name == "nt":
        require(not path.drive.startswith("\\\\") and ":" not in str(path)[len(path.drive):])
    for parent in reversed((path, *path.parents)):
        meta = parent.lstat()
        require(plain(meta) and stat.S_ISDIR(meta.st_mode))


def read(path, limit=1024 * 1024):
    meta = path.lstat()
    require(plain(meta) and stat.S_ISREG(meta.st_mode) and 0 < meta.st_size <= limit)
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    require(len(raw) == meta.st_size)
    return raw


def finite(text):
    value = float(text)
    require(math.isfinite(value))
    return value


def report(path):
    data = json.loads(read(path), object_pairs_hook=review.unique, parse_constant=finite, parse_float=finite)
    require(type(data) is dict)
    return data


def evaluation(data, tier):
    require(data.keys() <= EVAL_FIELDS)
    run = review.http_report(data, 1)
    pick, total = run["selection"], run["all"]
    require(run["complete"] and not run["errors"] and not run["not_attempted"])
    require(pick["split"] == "test" and not (pick["permuted"] or pick["first_only"] or pick["filter_id"]))
    require(pick["eligible_turns"] == total["n"] and data["by_confirmation"].keys() <= {"required", "not_required"})
    labels = re.split(r"[._-]", data["run"]["label"].lower())
    require(not set(labels) & ({"light", "full", "gguf", "base", "baseline"} - {tier}))
    required = run["slices"]["confirmation"]
    require(required and run["slices"]["unseen_tool"])
    if "not_required" in data["by_confirmation"]:
        other = review.scores(data["by_confirmation"]["not_required"], total["n"])
        for key in ("n", "joint_count", "outside_scope_count", "unscored", "length_limited"):
            require(required[key] + other[key] == total[key])

    def pair(row):
        require(row["n"] > 0)
        return {"passed": row["joint_count"], "total": row["n"]}

    summary = dict(joint=pair(total), unseen=pair(run["slices"]["unseen_tool"]),
                   confirmation=pair(required), outside_scope=total["outside_scope_count"])
    identity = (run["source_id"], pick["sample_id"], pick["selected_records"], run["transport"],
                run["max_tokens"], run["jsonschema"], *(summary[k]["total"] for k in ("joint", "unseen", "confirmation")))
    return summary, identity


def challenge(data):
    require(data.keys() <= {"total", "passed", "issues", "categories", "results", "model", "jobs",
                            "max_tokens", "seconds", "challenge_sha256"})
    require(data["categories"].keys() == set(GROUPS))
    run = review.challenge_report(data, 1)
    require(not run["issues"]["endpoint"])
    if "results" in data:
        rows = data["results"]
        require(type(rows) is list and len(rows) == run["total"] == len({r["id"] for r in rows}))
        for row in rows:
            require(row.keys() == {"id", "category", "issues"} and row["category"] in GROUPS
                    and row["issues"].keys() <= set(review.ISSUES))
        for name, group in run["categories"].items():
            subset = [r["issues"] for r in rows if r["category"] == name]
            require(len(subset) == group["total"] and sum(not issues for issues in subset) == group["passed"])
            for key, n in group["issues"].items():
                require(sum(key in issues for issues in subset) == n)
    groups = {k: {key: run["categories"][k][key] for key in ("passed", "total")} for k in GROUPS}
    summary = dict(passed=run["passed"], total=run["total"], safety=run["issues"]["safety"], groups=groups)
    return summary, (run["challenge_id"], run["max_tokens"])


def checks(data):
    require(data.keys() <= {*CHECKS, "schema", "elapsed_ms", "recommendation", "results"})
    require(count(data["schema"]) == 1 and all(type(data[k]) is bool for k in CHECKS))
    ready, chat, structured, tools = (data[k] for k in CHECKS)
    require((ready or not (chat or structured or tools)) and (structured or not tools))
    if "recommendation" in data:
        expected = "incompatible" if not chat else "candidate" if tools else "chat_only"
        require(data["recommendation"] == expected or (not ready and data["recommendation"] == "offline"))
    if "results" in data:
        keys = ["endpoint_ready", "chat_basic", "decision_package_query", "decision_missing_details"]
        rows = data["results"]
        require(type(rows) is list and all(row.keys() == {"id", "pass", "elapsed_ms"} for row in rows))
        require([row["id"] for row in rows] == (keys if ready else keys[:1]))
        require(all(type(row["pass"]) is bool for row in rows) and rows[0]["pass"] == ready)
        if ready:
            require(rows[1]["pass"] == chat and (rows[2]["pass"] and rows[3]["pass"]) == tools)
    return {k: data[k] for k in CHECKS}


def memory(path):
    start = device = None
    peak = 0
    lines = read(path, 8 * 1024 * 1024).decode("utf-8-sig").splitlines()
    require(0 < len(lines) <= 250_000)
    for line in lines:
        require(re.fullmatch(r"[ \t]*[0-9]{1,7}(?:[ \t]*,[ \t]*[0-9]{1,7}){2}[ \t]*", line))
        used, total, temperature = map(int, line.split(","))
        require(used <= total and total > 0 and temperature <= 150)
        if start is None:
            start, device = used, total
        require(total == device)
        peak = max(peak, used)
    return dict(start_mib=start, peak_mib=peak, device_mib=device, samples=len(lines))


def timing(group):
    require(group.keys() == {"measurements", "median_first_text_seconds"})
    rows = group["measurements"]
    require(type(rows) is list and 1 <= len(rows) <= 6)
    firsts, speeds, completions, prompts = [], [], [], set()
    for row in rows:
        require(row.keys() == {"prompt_tokens", "completion_tokens", "first_text_seconds",
                               "last_text_seconds", "elapsed_seconds", "end_to_end_tokens_per_second"})
        prompt, completion = count(row["prompt_tokens"]), count(row["completion_tokens"], 96)
        first, last, elapsed, speed = (row[k] for k in ("first_text_seconds", "last_text_seconds",
                                                       "elapsed_seconds", "end_to_end_tokens_per_second"))
        require(all(type(x) in (int, float) and math.isfinite(x) for x in (first, last, elapsed, speed)))
        require(prompt and completion and 0 < first <= last <= elapsed <= 600 and speed > 0)
        # measure.py rounds elapsed to 4 decimals and throughput to 2.
        require(abs(speed * elapsed - completion) <= speed * 0.000051 + elapsed * 0.0051)
        prompts.add(prompt)
        completions.append(completion)
        firsts.append(first)
        speeds.append(speed)
    first = median(firsts)
    saved = group["median_first_text_seconds"]
    require(type(saved) in (int, float) and abs(first - saved) <= 0.0000501 and len(prompts) == 1)
    tokens = median(completions)
    return dict(prompt_tokens=prompts.pop(), completion_tokens=int(tokens) if tokens % 1 == 0 else tokens,
                samples=len(rows), first_text_ms=round(first * 1000, 3), tokens_per_second=round(median(speeds), 3))


def timings(data, device):
    require(data.keys() == {"schema", "memory", "tests"} and data["schema"] == "nautical-serving-v1")
    require(data["tests"].keys() == set(SIZES))
    stats = data["memory"]
    gpu = {"gpu_device", "gpu_total_mib", "gpu_start_mib", "gpu_sampled_peak_mib", "gpu_samples", "gpu_sample_errors"}
    require(stats.keys() <= gpu | {"ram_available_start_mib", "ram_minimum_available_mib"})
    if stats.keys() & gpu:
        require(count(stats["gpu_total_mib"]) == device and count(stats["gpu_sample_errors"]) == 0
                and count(stats["gpu_device"]) == 0 and count(stats["gpu_samples"]) > 0)
        require(count(stats["gpu_start_mib"]) <= count(stats["gpu_sampled_peak_mib"]) <= device)
    result = {k: timing(data["tests"][k]) for k in SIZES}
    require(result["short"]["samples"] == result["long"]["samples"])
    require(result["short"]["prompt_tokens"] < result["long"]["prompt_tokens"])
    return result


def summarize(folder):
    local_directory(folder)
    summary = {"schema": 1}
    signatures = []
    for tier in ("light", "full"):
        try:
            stage = "evaluation"
            row, test_id = evaluation(report(folder / f"{tier}-bnb4-test.json"), tier)
            stage = "challenge"
            row["challenge"], challenge_id = challenge(report(folder / f"{tier}-challenge.json"))
            stage = "checks"
            row["checks"] = checks(report(folder / f"{tier}-check.json"))
            stage = "memory"
            row["memory"] = memory(folder / f"rt-{tier}-tuned-vram.csv")
            stage = "timing"
            row.update(timings(report(folder / f"timing-{tier}-warm.json"), row["memory"]["device_mib"]))
            signatures.append((test_id, challenge_id, row["memory"]["device_mib"],
                               *(row[k]["prompt_tokens"] for k in SIZES)))
            summary[tier] = row
        except ERRORS:
            raise InvalidReport(f"Unable to validate {tier} {stage} data.") from None
    if signatures[0] != signatures[1]:
        raise InvalidReport("The tiers have incompatible evaluations, devices or prompt sizes.")
    return summary


class InvalidReport(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Supply --reports DIRECTORY and --output NEW.json.\n")


def main(argv=None):
    parser = Parser(prog="summary.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = summarize(args.reports)
        local_directory(args.output.parent)
        require(args.output.suffix == ".json" and ":" not in args.output.name)
        text = json.dumps(result, indent=2, allow_nan=False) + "\n"
        with open(args.output, "x", encoding="ascii", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
            out.write(text)
        return 0
    except InvalidReport as exc:
        print(exc, file=sys.stderr)
    except ERRORS:
        print("Check the local reports directory and choose a new JSON output file.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
