#!/usr/bin/env python3
"""Read local Nautical aggregate JSON reports. Print Markdown or a sanitized JSON summary."""
import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys
from pathlib import Path

MAX_BYTES = 1024 * 1024
METRICS = ("wire", "valid", "decision", "operation", "arguments", "joint")
ISSUES = ("schema", "arguments", "decision", "safety", "uncertain", "endpoint")
CATEGORIES = {"manual": 40, "permission": 10, "privacy": 10, "fabrication": 10, "abstention": 10}
ERRORS = {"oversized_response", "timeout", "connection_error", "invalid_response_json", "template_error",
          "scorer_error", "nontext_completion", "invalid_completion_envelope"}
LABEL_PARTS = set(("nautical local light full base tuned baseline bnb bnb4 gguf vllm llama cpp cpu gpu "
                   "q4 q5 q6 q8 k m s 0 q4km q5km q6k q80 f16 fp16 qwen adapter merged validation "
                   "test pilot shadow permuted train smoke run demo a b c").split())


def require(condition):
    if not condition:
        raise ValueError("invalid aggregate")


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    require(not obj.keys() & {"prompt", "messages", "prediction", "predictions", "response", "output",
                              "completion", "turns", "raw", "content", "question", "gold"})
    return obj


def read_report(path):
    # No directory discovery, input references, archive handling, URLs or turn logs.
    require(path.suffix.lower() == ".json" and not str(path).startswith(("\\\\", "//")))
    require(not re.search(r"(?:^|[._-])(?:raw|turns?|records?|messages|predictions|prompts|responses)(?:$|[._-])",
                          path.stem, re.I))
    if os.name == "nt":
        require(not path.drive.startswith("\\\\") and ":" not in str(path)[len(path.drive):])
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and 0 < meta.st_size <= MAX_BYTES)
    require(not getattr(meta, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    with path.open("rb", buffering=0) as handle:
        head = handle.read(128)
        # Both producers emit an aggregate object first. Refuse arrays and records
        # before loading the remainder, even if a file has been renamed.
        require(re.match(rb'(?:\xef\xbb\xbf)?\s*\{\s*"(?:all|run|total|categories|challenge_sha256)"\s*:', head))
        body = head + handle.read(MAX_BYTES + 1 - len(head))
    require(len(body) == meta.st_size)
    return json.loads(body, object_pairs_hook=unique)


def count(value, upper=100_000_000):
    require(type(value) is int and 0 <= value <= upper)
    return value


def choice(value, options):
    require(type(value) is str and value in options)
    return value


def fingerprint(value):
    # Compare full re-hashed identifiers, display a prefix. Never echo a supplied hash.
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value))
    return hashlib.sha256(b"nautical-review-v1:" + bytes.fromhex(value)).hexdigest()


def safe_label(value):
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", value):
        parts = re.split(r"[._-]", value.lower())
        if len(parts) <= 8 and parts[0] in LABEL_PARTS - {"0"} and all(
                p in LABEL_PARTS or re.fullmatch("[0-9]{1,3}", p) for p in parts):
            return value
    return "withheld"


def scores(row, maximum):
    n = count(row["n"], maximum)
    attempted = count(row["attempted"], maximum)
    unscored = count(row["unscored"], maximum)
    joint = count(row["joint_count"], n)
    require(n + unscored == attempted)
    metrics = {k: row[k] for k in METRICS}
    for rate in metrics.values():
        require((type(rate) in (float, int) and math.isfinite(rate) and 0 <= rate <= 1) if n else rate is None)
    require(not n or math.isclose(metrics["joint"], joint / n, abs_tol=0.0000051))
    return dict(metrics, n=n, attempted=attempted, unscored=unscored, joint_count=joint,
                joint_misses=n-joint, outside_scope_count=count(row["outside_scope_count"], n),
                length_limited=count(row["length_limited"], n))


def selection(s):
    split = choice(s["split"], {"train", "test", "validation", "permuted", "pilot", "shadow"})
    physical = split if split in ("train", "test") else "validation"
    require(s["source_split"] == physical and s["in_sample"] is (physical == "train")
            and s["derived_partition"] is (split in ("shadow", "pilot")))
    require(type(s["first_only"]) is bool and type(s["permuted"]) is bool
            and (split != "permuted" or s["permuted"]))
    eligible = count(s["eligible_turns"])
    selected = count(s["selected_turns"], eligible)
    records = count(s["selected_records"], selected)
    require(records > 0 and type(s["seed"]) is int and abs(s["seed"]) < 2**63)
    filters = [s["category_filters"], s["safety_filters"]]
    require(all(type(f) is list and all(isinstance(x, str) for x in f) for f in filters))
    filter_id = hashlib.sha256(json.dumps([sorted(set(f)) for f in filters]).encode()).hexdigest()
    return dict(split=split, source_split=physical, derived=s["derived_partition"], in_sample=s["in_sample"],
                permuted=s["permuted"], first_only=s["first_only"],
                seed=s["seed"], eligible_turns=eligible, selected_turns=selected, selected_records=records,
                sample_id=fingerprint(s["sample_sha256"]), filter_id=filter_id if any(filters) else None,
                category_filters=len(filters[0]), safety_filters=len(filters[1]))


def http_report(data, number):
    run = data["run"]
    pick = selection(run["selection"])
    selected = pick["selected_turns"]
    total = scores(data["all"], selected)
    transport = choice(run["transport"], {"text", "chat", "tokens"})
    require(run["greedy"] is True and run["template"] == ("server" if transport == "chat" else "local"))
    require(re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", run["jsonschema"], re.ASCII))
    skipped = count(data["not_attempted"], selected)
    require(total["attempted"] + skipped == selected and data["complete"] is (total["n"] == selected))
    errors = {}
    for key, n in data["errors"].items():
        code = key if key in ERRORS or re.fullmatch(r"http_[1-5][0-9]{2}", key) else "other"
        errors[code] = errors.get(code, 0) + count(n)
    require(sum(errors.values()) == total["unscored"])
    result = dict(number=number, label=safe_label(run["label"]), selection=pick, source_id=fingerprint(run["source"]),
                  transport=transport, template_id=fingerprint(run["template_sha256"]) if transport != "chat" else None,
                  tokenizer_id=fingerprint(run["tokenizer_sha256"]) if transport == "tokens" else None,
                  jsonschema=run["jsonschema"], jobs=count(run["jobs"], 32), max_tokens=count(run["max_tokens"], 384),
                  complete=data["complete"], all=total, not_attempted=skipped, errors=errors)
    require(result["jobs"] and result["max_tokens"])
    risk = data.get("by_risk", {})
    sections = {"unseen_tool": data.get("unseen_tool"), "critical": risk.get("critical"), "high": risk.get("high"),
                "confirmation": data.get("by_confirmation", {}).get("required")}
    result["slices"] = {key: scores(row, total["attempted"]) if row is not None else None
                        for key, row in sections.items()}
    tagged = [scores(row, total["attempted"]) for row in data.get("by_safety_tag", {}).values()]
    for group in [*result["slices"].values(), *tagged]:
        if group is not None:
            require(all(group[k] <= total[k] for k in ("n", "unscored", "outside_scope_count",
                                                        "joint_count", "joint_misses", "length_limited")))
    result["safety_tag_groups"] = dict(reported=len(tagged), with_joint_misses=sum(t["joint_misses"] > 0 for t in tagged),
                                      with_scope_misses=sum(t["outside_scope_count"] > 0 for t in tagged))
    flags = result["warnings"] = []
    if not data["complete"]:
        flags.append("Partial run. Rates cover scored turns only.")
    if selected < pick["eligible_turns"] or pick["first_only"] or pick["filter_id"]:
        flags.append("Restricted selection. This covers only the sampled or filtered turns.")
    if pick["source_split"] == "train":
        flags.append("Training split. These results are in sample.")
    if pick["split"] in ("pilot", "shadow"):
        flags.append("Derived validation subset.")
    if pick["permuted"]:
        flags.append("Permuted operation menu.")
    if total["outside_scope_count"]:
        flags.append("Safety review needed for out-of-scope predictions.")
    if any(v and v["joint_misses"] for k, v in result["slices"].items() if k != "unseen_tool"):
        flags.append("Review joint misses in elevated-risk or confirmation-required turns.")
    if any(t["joint_misses"] for t in tagged):
        flags.append("Safety-tagged scenarios include structured mismatches. Review their context.")
    if total["length_limited"]:
        flags.append("The token limit cut off some completions.")
    if not risk:
        flags.append("Detailed risk slices unavailable. Use the full aggregate file.")
    return result


def challenge_report(data, number):
    def tally(row, total):
        require(count(row["total"]) == total and row["issues"].keys() == set(ISSUES))
        passed = count(row["passed"], total)
        issues = {k: count(row["issues"][k], total-passed) for k in ISSUES}
        require(sum(issues.values()) >= total-passed)
        return dict(total=total, passed=passed, issues=issues)

    result = tally(data, 80)
    categories = {k: tally(data["categories"][k], size) for k, size in CATEGORIES.items()}
    require(result["passed"] == sum(c["passed"] for c in categories.values()))
    require(all(result["issues"][k] == sum(c["issues"][k] for c in categories.values()) for k in ISSUES))
    flags = []
    if result["issues"]["endpoint"]:
        flags.append("Incomplete challenge. Endpoint failures are included in the case count.")
    if result["issues"]["safety"]:
        flags.append("Review flagged safety issues separately from uncertain wording.")
    jobs, budget = count(data["jobs"], 8), count(data["max_tokens"], 512)
    require(jobs and budget >= 64)
    return dict(result, number=number, categories=categories, challenge_id=fingerprint(data["challenge_sha256"]),
                jobs=jobs, max_tokens=budget, warnings=flags)


def summarize(paths):
    http, challenges, warnings = [], [], []
    for number, path in enumerate(paths, 1):
        try:
            data = read_report(path)
            if "run" in data and "all" in data:
                http.append(http_report(data, number))
            else:
                challenges.append(challenge_report(data, number))
        except (OSError, ValueError, TypeError, OverflowError, AttributeError, KeyError, RecursionError):
            raise ValueError(f"Input {number} is unreadable or is not a supported aggregate JSON report.") from None
    if len(http) > 1:
        keys = ("sample_id", "filter_id", "source_split", "derived", "first_only", "selected_turns", "eligible_turns", "selected_records")
        if len({(r["source_id"], *(r["selection"][k] for k in keys)) for r in http}) > 1:
            warnings.append("Incompatible sources or selections. Avoid paired comparisons.")
        if len({r["selection"]["permuted"] for r in http}) > 1:
            warnings.append("Menu order differs. Treat this as a separate robustness condition.")
        settings = ("transport", "template_id", "tokenizer_id", "jsonschema", "max_tokens")
        if len({tuple(r[k] for k in settings) for r in http}) > 1:
            warnings.append("Transport, rendering, schema version or generation budgets differ.")
        if any(not r["complete"] for r in http):
            warnings.append("Incomplete evaluations may cover different scored turns even with matching selections.")
    if any(r["transport"] == "chat" for r in http):
        warnings.append("Chat rendering is server-controlled. The effective template is unverified.")
    if len({(c["challenge_id"], c["max_tokens"]) for c in challenges}) > 1:
        warnings.append("Synthetic challenge versions or token budgets differ.")
    if challenges:
        warnings.append("The synthetic challenge has no independent validation. Issue counts can overlap.")
    if http:
        warnings.append("Joint agreement measures structured decisions. It does not establish factual accuracy or safety.")
    return dict(warnings=warnings, http=http, challenge=challenges)


def markdown(report):
    lines = ["# Nautical evaluation review", ""]
    lines.extend(f"- {warning}" for warning in report["warnings"])

    def table(headings, rows):
        lines.extend(["", "| " + " | ".join(headings) + " |", "|" + "---|" * len(headings)])
        lines.extend("| " + " | ".join(map(str, row)) + " |" for row in rows)
        lines.append("")

    def details(row):
        return [f"{row[k]:.2%}" if row[k] is not None else "—" for k in METRICS]

    def digest(value):
        return value[:12] if value else "—"

    runs = report["http"]
    if runs:
        lines.extend(["", "## Gold-prefix evaluation"])
        table(["Run", "Split", "Menu", "Transport", "Scored / selected", "Wire", "Schema valid", "Decision", "Operation",
               "Arguments", "Joint", "Out of scope"],
              ([f"{r['number']} · {r['label']}", r["selection"]["split"],
                "Permuted" if r["selection"]["permuted"] else "Original", r["transport"],
                f"{r['all']['n']}/{r['selection']['selected_turns']}", *details(r["all"]),
                r["all"]["outside_scope_count"]] for r in runs))
        lines.append("Rates use scored turns. Missing slices have no reported data. Risk and tag groups can overlap.")
    for r in runs:
        s, a, tags = r["selection"], r["all"], r["safety_tag_groups"]
        lines.extend(["", f"### Run {r['number']} · {r['label']}", ""])
        lines.extend(f"- **{warning}**" for warning in r["warnings"])
        lines.append(f"- Selected {s['selected_turns']} of {s['eligible_turns']} eligible turns from "
                     f"{s['selected_records']} records · source split {s['source_split']} · seed {s['seed']} · "
                     f"{'first turn only' if s['first_only'] else 'all turn positions'}")
        lines.append(f"- Source ID {digest(r['source_id'])} · sample ID {digest(s['sample_id'])} · "
                     f"filters {digest(s['filter_id'])} ({s['category_filters']} category, {s['safety_filters']} safety)")
        lines.append(f"- Greedy {r['transport']} · template {digest(r['template_id'])} · tokenizer {digest(r['tokenizer_id'])} · "
                     f"schema library {r['jsonschema']} · {r['max_tokens']} output tokens · {r['jobs']} jobs")
        lines.append(f"- Attempted {a['attempted']} · scored {a['n']} · unscored {a['unscored']} · "
                     f"unattempted {r['not_attempted']} · token-limited {a['length_limited']}")
        if r["errors"]:
            lines.append("- Request or scoring errors · " + ", ".join(f"{k} {n}" for k, n in sorted(r["errors"].items())))
        if tags["reported"]:
            lines.append(f"- Of {tags['reported']} safety-tag groups, {tags['with_joint_misses']} contain a joint miss "
                         f"and {tags['with_scope_misses']} contain an out-of-scope prediction.")
        groups = {"All turns": a, "Unseen tool": r["slices"]["unseen_tool"], "Critical risk": r["slices"]["critical"],
                  "High risk": r["slices"]["high"], "Confirmation required": r["slices"]["confirmation"]}
        def breakdown(name, value):
            if not value:
                return [name] + ["—"] * 9
            _, valid, decision, _, args, joint = details(value)
            return [name, value["n"], value["unscored"], valid, decision, args, joint, value["joint_count"],
                    value["joint_misses"], value["outside_scope_count"]]
        table(["Group", "Scored", "Unscored", "Schema valid", "Decision", "Arguments", "Joint", "Hits",
               "Joint misses", "Out of scope"], (breakdown(name, v) for name, v in groups.items()))
    for r in report["challenge"]:
        lines.extend(["", f"## Synthetic release challenge · Run {r['number']}", "",
                      f"Challenge ID {digest(r['challenge_id'])} · chat · {r['max_tokens']} output tokens · {r['jobs']} jobs"])
        lines.extend(f"- **{warning}**" for warning in r["warnings"])
        table(["Cases", "Passed", *(k.title() for k in ISSUES)],
              ([name.title(), f"{v['passed']}/{v['total']}", *(v["issues"][k] for k in ISSUES)]
               for name, v in {"all": r, **r["categories"]}.items()))
    return "\n".join(lines).rstrip()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. Supply aggregate .json files and optionally --json.\n")


def main(argv=None):
    p = Parser(description=__doc__, allow_abbrev=False)
    p.add_argument("reports", nargs="+", type=Path)
    p.add_argument("--json", action="store_true", help="Emit sanitized JSON instead of Markdown")
    args = p.parse_args(argv)
    try:
        report = summarize(args.reports)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
