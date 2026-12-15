#!/usr/bin/env python3
"""Launch one reviewed, byte-verified v2.1 training stage in its own process."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

from handoff import HERE, TIERS, private_location, require, signature, source_lock, verify_workspace
from verify_export import inventory, inventory_digest, metadata, verify as verify_export

STAGES = ("check", "smoke", "train", "validation", "test", "merge", "quantize")
EVALUATION = ("validation", "test")


def pins():
    result = {}
    for line in (HERE / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, version = line.split("==")
        result[name] = version
    return result


def environment():
    require(sys.version_info >= (3, 11), "Use Python 3.11 or newer")
    versions = {"python": platform.python_version()}
    for name, expected in pins().items():
        found = importlib.metadata.version(name)
        require(found == expected, f"Expected {name}=={expected}. Found {found}")
        versions[name] = found
    torch = importlib.metadata.version("torch")
    release = re.match(r"(\d+)\.(\d+)", torch)
    require(release and (int(release[1]), int(release[2])) >= (2, 6), "The kit requires PyTorch >= 2.6")
    versions["torch"] = torch
    return versions


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("stage", choices=STAGES)
    parser.add_argument("--tier", required=True, choices=TIERS)
    parser.add_argument("--run", required=True, help="A unique experiment label. Reuse only to resume your own job.")
    parser.add_argument("--runs", type=Path, help="Separate private output root. Defaults to the workspace runs directory.")
    parser.add_argument("--approved", action="store_true", help="Confirm completed data and rights review for this private use")
    parser.add_argument("--baseline", action="store_true", help="Score base weights in an evaluation pass")
    parser.add_argument("--reshuffle", action="store_true", help="Change tool-menu order in an evaluation pass")
    parser.add_argument("--allow-model-download", action="store_true", help="Allow fetching pinned upstream model files")
    parser.add_argument("--pin-merge-cpu", action="store_true",
                        help="Keep adapter dispatch on the CPU during merge, including under memory pressure")
    parser.add_argument("--plan", action="store_true", help="Verify private sources and describe this stage without invoking it")
    return parser


def prepare(args, lock):
    require(args.stage in STAGES and args.tier in TIERS, "Unknown stage or tier")
    require(not args.pin_merge_cpu or args.stage == "merge", "--pin-merge-cpu requires the merge stage")
    require(bool(re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.run)), "Invalid experiment label")
    require(args.stage in EVALUATION or not (args.baseline or args.reshuffle),
            "Baseline and reshuffle apply only to evaluation")
    work = verify_workspace(args.workspace, lock)
    root = private_location(args.runs if args.runs is not None else work / "runs")
    require(not root.is_relative_to(work / "dataset"), "Keep run outputs out of the private source directory")
    job = root / args.tier / args.run
    require(not (root / args.tier).is_symlink() and not job.is_symlink(), "The selected run must be a regular directory")
    require(not job.is_relative_to(work / "dataset") and not work.is_relative_to(job), "Use separate source and output trees")
    argv = [sys.executable, "-B", str(work / "dataset" / "training" / "run.py"), args.stage,
            "--tier", args.tier, "--root", str(root), "--run", args.run]
    if args.pin_merge_cpu:
        argv[2] = str(HERE / "merge_cpu.py")
    if args.baseline:
        argv.append("--baseline")
    if args.reshuffle:
        argv.append("--reshuffle")
    if args.stage != "check":
        if not args.plan:
            require(args.approved, "Review rights, examples and terms before passing --approved for private use")
        if args.approved:
            argv.append("--approved")
    return work, job, argv


def prerequisites(args, lock, job):
    expected = signature(lock, args.tier)
    checks = job / "checks.json"
    if args.stage != "check" or checks.exists():
        require(metadata(checks).get("signature") == expected, "Missing or mismatched checks.json. Check a fresh run first")
    if args.stage == "train":
        require(metadata(job / "smoke-passed.json") == expected, "Run smoke for these exact inputs first")
        require(not (job / "adapter" / "COMPLETE").exists(), "Completed run. Choose a new label")
    if (args.stage in EVALUATION and not args.baseline) or args.stage == "merge":
        require(metadata(job / "adapter" / "COMPLETE") == expected, "Missing or mismatched completed adapter")
    if args.stage == "merge":
        require(not (job / "merged").exists(), "The merged destination already exists")
    if args.stage == "quantize":
        require(not (job / "bnb4").exists(), "The 4-bit destination already exists")
        receipt = job / "bnb4-origin.json"
        require(not receipt.exists() and not receipt.is_symlink(), "Choose a run without a previous BNB receipt")
        return verify_export(job / "merged", args.tier, "merged", lock)


def record_bnb_origin(job, tier, lock, merged, bnb):
    """Bind the separate trainer outputs without changing either payload."""
    require(inventory_digest(inventory(job / "merged")) == merged["inventory_sha256"],
            "The input manifest changed while quantizing")
    receipt = {
        "format": 1, "tier": tier, "signature": signature(lock, tier),
        "merged_inventory_sha256": merged["inventory_sha256"],
        "bnb4_inventory_sha256": bnb["inventory_sha256"],
    }
    with (job / "bnb4-origin.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)


def child_environment(allow_download):
    env = os.environ.copy()
    env.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "WANDB_MODE": "disabled",
        "HF_DATASETS_OFFLINE": "1",
    })
    if not allow_download:
        env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
    env.pop("PYTHONPATH", None)
    return env


def run(args):
    lock = source_lock()
    work, job, argv = prepare(args, lock)
    if args.plan:
        print(json.dumps({"source_verified": True, "executed": False, "stage": args.stage,
                          "tier": args.tier, "run": args.run, "requires_review": args.stage != "check",
                          "baseline": args.baseline, "reshuffle": args.reshuffle,
                          "pin_merge_cpu": args.pin_merge_cpu,
                          "allow_model_download": args.allow_model_download}, indent=2))
        return 0

    merged = prerequisites(args, lock, job)
    observed = environment()
    job.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Record only package versions. A full pip freeze can contain private URLs.
    snapshot = job / "runtime-versions.json"
    if not snapshot.exists():
        with snapshot.open("x", encoding="utf-8") as stream:
            json.dump(observed, stream, indent=2)
    elif metadata(snapshot) != observed:
        print("Runtime versions differ from the first stage. Record this in the review card.", file=sys.stderr)

    result = subprocess.run(argv, cwd=work / "dataset", env=child_environment(args.allow_model_download), check=False)
    if result.returncode:
        return result.returncode
    if args.stage in ("merge", "quantize"):
        kind = "merged" if args.stage == "merge" else "bnb4"
        result = verify_export(job / kind, args.tier, kind, lock)
        if args.stage == "quantize":
            record_bnb_origin(job, args.tier, lock, merged, result)
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    cli = arguments()
    try:
        sys.exit(run(cli.parse_args()))
    except (OSError, ValueError, KeyError, importlib.metadata.PackageNotFoundError) as exc:
        cli.error(str(exc))
