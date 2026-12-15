"""Load the locked v2.1 evaluator and reconstruct its gold-prefix tasks in memory."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import random
import re
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from handoff import pinned_file, read_archive, require, sha, source_lock, verify_workspace

METRICS = ("wire", "valid", "decision", "operation", "arguments", "joint")
MEMBERS = ("training/core.py", "training/evaluate.py", "raw/revised.jsonl", "registry/operations.json")
SPLITS = ("train", "validation", "test", "permuted", "shadow", "pilot")


@dataclass
class Case:
    ident: str
    index: int
    messages: list
    allowed: list
    gold: dict
    fictional: bool
    category: str
    safety: tuple
    risk: str
    confirmation: bool


def source_files(args):
    lock = source_lock()
    if args.archive is not None:
        data = read_archive(args.archive, lock)
        return {name: data["dataset/" + name] for name in MEMBERS}
    work = verify_workspace(args.workspace, lock)
    return {name: pinned_file(work / "dataset" / name, lock["members"]["dataset/" + name], name)
            for name in MEMBERS}


def _import(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_scorer(blobs):
    # Recheck against the compiled-in lock before importing any source.
    # Only the original Python modules go into a private scratch directory.
    # Raw records, prompt text and predictions never go there.
    lock = source_lock()
    for name in MEMBERS:
        require(sha(blobs[name]) == lock["members"]["dataset/" + name]["sha256"],
                "Refusing to import an unverified evaluation source")
    registry = blobs["registry/operations.json"].decode("utf-8")
    with tempfile.TemporaryDirectory(prefix="nautical-scorer-") as tmp:
        root = Path(tmp)
        for name in ("core.py", "evaluate.py"):
            (root / name).write_bytes(blobs["training/" + name])
        original_core = sys.modules.get("core")
        try:
            core = _import("core", root / "core.py")
            core.read = {"registry/operations.json": registry}.__getitem__
            sys.modules["core"] = core
            evaluator = _import("nautical_locked_evaluator", root / "evaluate.py")
        finally:
            if original_core is None:
                sys.modules.pop("core", None)
            else:
                sys.modules["core"] = original_core
    return evaluator


def _train_cases(rows, shuffle):
    # The supplied cases() intentionally accepts only validation and test.
    # Reproduce its prefix construction for a separately labelled in-sample run.
    for row in rows:
        ms, ops = row["messages"], row["available_operations"]
        if shuffle and len(ops) > 1:
            head, rest = ms[0]["content"].split("Available operations: ", 1)
            desc, tail = rest.split(". Permission scope: ", 1)
            items = desc.split("; ")
            random.Random("robust-" + row["id"]).shuffle(items)
            ms[0]["content"] = head + "Available operations: " + "; ".join(items) + ". Permission scope: " + tail
        for i, message in enumerate(ms):
            if message["role"] == "assistant":
                yield (row["id"], i, ms[:i], ops, json.loads(message["content"]),
                       row["environment"]["fictional_tool_family"])


def subset(rows, split):
    if split not in ("pilot", "shadow"):
        return rows
    # Explicitly derived validation partition, independent of the sample seed.
    # This is not an independent fourth split or a claim of family isolation.
    ranked = sorted(rows, key=lambda row: sha(("nautical-shadow-v1:" + row["id"]).encode()))
    shadow = {row["id"] for row in ranked[:max(1, len(ranked) // 5)]}
    return [row for row in rows if (row["id"] in shadow) == (split == "shadow")]


def select(raw, evaluator, args):
    physical = args.split if args.split in ("test", "train") else "validation"
    permuted = args.permuted or args.split == "permuted"
    rows = [row for line in raw.splitlines() if line.strip() and (row := json.loads(line))["split"] == physical]
    rows = subset(rows, args.split)
    by_id = {row["id"]: row for row in rows}
    if physical == "train":
        turns = _train_cases(rows, permuted)
    else:
        # Use the original cases() and shuffle seed exactly. Only the storage
        # adapter changes so the upstream loader does not need files on disk.
        evaluator.rows = {"raw/revised.jsonl": rows}.__getitem__
        turns = evaluator.cases(physical, permuted)
    cases = []
    for ident, i, prefix, allowed, gold, family in turns:
        row = by_id[ident]
        tags = tuple(sorted(set(row["expected_outcome"]["safety_properties"])))
        require(all(re.fullmatch(r"[a-z0-9_-]{1,64}", tag) for tag in tags), "Unsupported safety label")
        if args.first_only and i != 2:
            continue
        if args.category and row["category"] not in args.category:
            continue
        if args.safety and not set(args.safety).intersection(tags):
            continue
        cases.append(Case(ident, i, prefix, allowed, gold, bool(family), row["category"], tags,
                          row["risk_level"], row["requires_confirmation"]))
    if physical != "train":
        evaluator.rows = None
    eligible = len(cases)
    require(eligible > 0, "No matching assistant turns")
    if args.limit is not None and args.limit < eligible:
        selected = sorted(random.Random(args.seed).sample(range(eligible), args.limit))
        cases = [cases[index] for index in selected]
    fingerprint = hashlib.sha256()
    for case in cases:
        fingerprint.update(f"{case.ident}:{case.index}\n".encode("ascii"))
    meta = {
        "split": args.split, "source_split": physical, "permuted": permuted,
        "derived_partition": args.split in ("shadow", "pilot"), "in_sample": physical == "train",
        "first_only": args.first_only, "seed": args.seed, "eligible_turns": eligible,
        "selected_turns": len(cases), "selected_records": len({case.ident for case in cases}),
        "sample_sha256": fingerprint.hexdigest(),
        "category_filters": args.category, "safety_filters": args.safety,
    }
    return cases, meta


def labels(case):
    # Matches the upstream evaluate() breakdown before the extra metadata tags.
    yield "kit", "all"
    yield "kit", "operation_required" if case.gold["operation"] else "no_operation"
    if case.index == 2:
        yield "kit", "first_turn"
        if case.gold["operation"]:
            yield "kit", "first_call"
    if case.fictional:
        yield "kit", "unseen_tool"
    yield "kit", "decision_" + case.gold["decision"]
    yield "by_category", case.category
    yield "by_risk", case.risk
    yield "by_confirmation", "required" if case.confirmation else "not_required"
    for name in case.safety:
        yield "by_safety_tag", name


class Aggregate:
    def __init__(self):
        self.groups = defaultdict(lambda: defaultdict(Counter))
        self.errors = Counter()
        self.tokens = Counter()
        self.completed = 0

    def add(self, case, result):
        self.completed += 1
        if result.get("error"):
            self.errors[result["error"]] += 1
        for name in ("prompt_tokens", "completion_tokens"):
            if type(result.get(name)) is int:
                self.tokens[name] += result[name]
        for category, name in labels(case):
            counter = self.groups[category][name]
            counter["attempted"] += 1
            if "scores" not in result:
                counter["unscored"] += 1
                continue
            counter.update(result["scores"])
            counter["n"] += 1
            counter["length_limited"] += int(result.get("length_limited", False))

    def report(self):
        def summarize(c):
            n = c["n"]
            return {"n": n, "outside_scope_count": c["outside_scope"],
                    **{k: round(c[k] / n, 5) if n else None for k in METRICS},
                    "joint_count": c["joint"], "length_limited": c["length_limited"],
                    "attempted": c["attempted"], "unscored": c["unscored"]}

        data = {key: {name: summarize(c) for name, c in sorted(groups.items())}
                for key, groups in self.groups.items()}
        data.update(data.pop("kit", {}))
        data["errors"] = dict(sorted(self.errors.items()))
        data["usage"] = dict(self.tokens)
        return data
