#!/usr/bin/env python3
"""Prepare a private Nautical Qwen BNB4 + GGUF pair. No training, upload or installation."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import re
from pathlib import Path

import gguf_check
from export_tools import (
    HEX, check_license, copy_export, export_lock, file_hash, quantizer, qwen, seed, source,
)
from handoff import TIERS, private_location, regular, require, sha, signature, source_lock
from verify_export import inventory, inventory_digest, metadata

RECEIPT = "provenance.json"
F16 = "model-f16.gguf"


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    tools = commands.add_parser("tools", help="Check selected pinned converter sources and optionally the build")
    tools.add_argument("--llama-src", type=Path, required=True)
    tools.add_argument("--quantizer", type=Path)
    for action, desc in (
        ("seed", "Copy an existing checked adapter or merged export into a newly checked job"),
        ("f16", "Convert verified merged FP16 safetensors to an F16 GGUF"),
        ("compress", "Quantize the verified F16 GGUF"),
        ("bundle", "Stage a flat BNB4 export, a matching GGUF, its license and provenance"),
        ("verify", "Recheck a completed transfer before running build/model.sh"),
    ):
        cmd = commands.add_parser(action, help=desc)
        cmd.add_argument("--tier", choices=TIERS, required=True)
        if action == "verify":
            cmd.add_argument("--directory", type=Path, required=True)
            cmd.add_argument("--receipt-sha256", required=True, help="Digest retained separately by the sender")
            continue
        permission = cmd.add_mutually_exclusive_group(required=True)
        permission.add_argument("--plan", action="store_true", help="Read and validate inputs without writing or converting")
        permission.add_argument("--approved", action="store_true", help="Confirm authorization for this private stage")
        if action == "seed":
            cmd.add_argument("--job", type=Path, required=True)
            kind = cmd.add_mutually_exclusive_group(required=True)
            kind.add_argument("--adapter", type=Path)
            kind.add_argument("--merged", type=Path)
            continue
        cmd.add_argument("--out", type=Path, required=True, help="New private directory outside the checkout")
        if action in ("f16", "compress"):
            cmd.add_argument("--llama-src", type=Path, required=True)
            cmd.add_argument("--threads", type=int, default=4)
        if action == "f16":
            cmd.add_argument("--merged", type=Path, required=True)
        if action == "compress":
            cmd.add_argument("--f16", type=Path, required=True, help="First-stage directory")
            cmd.add_argument("--quantizer", type=Path, required=True)
            cmd.add_argument("--type", choices=("Q8_0", "Q4_K_M", "Q5_K_M", "Q6_K"), required=True)
        if action == "bundle":
            cmd.add_argument("--bnb4", type=Path, required=True)
            cmd.add_argument("--gguf", type=Path, required=True, help="Compression stage directory")
            cmd.add_argument("--license", type=Path, required=True)
            cmd.add_argument("--origin", type=Path, help="Saved bnb4-origin.json if relocated separately")
            cmd.add_argument("--attest-same-merge", action="store_true",
                             help="For older exports only, attest both outputs came from this same verified merge")
    return cli


def new_destination(path, inputs):
    dest = private_location(path)
    require(dest.parent.is_dir() and not dest.exists(), "Use a fresh destination with an existing private parent")
    require(all(not dest.is_relative_to(item) and not item.is_relative_to(dest) for item in inputs),
            "Keep outputs separate from all source directories")
    return dest


def exact_files(folder, names):
    require(folder.is_dir() and {p.name for p in folder.iterdir()} == set(names),
            "Missing or unexpected files in this export stage")
    require(all(not path.is_symlink() for path in folder.iterdir()), "Links are forbidden in the export stage")


def execute(argv, dest, threads):
    """Use the selected local tool only. No credentials, remote fallback or GPU selection."""
    require(1 <= threads <= 128, "Choose 1–128 CPU threads")
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".nautical-convert-") as scratch:
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": scratch, "TMPDIR": scratch,
               "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": scratch,
               "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
               "CUDA_VISIBLE_DEVICES": "", "OMP_NUM_THREADS": str(threads), "MKL_NUM_THREADS": str(threads),
               "OPENBLAS_NUM_THREADS": str(threads)}
        subprocess.run([str(arg) for arg in argv], cwd=dest, env=env, check=True, stdin=subprocess.DEVNULL)


def converter_versions():
    versions = {"python": platform.python_version()}
    for package in ("torch", "numpy", "transformers", "tokenizers", "sentencepiece", "protobuf"):
        versions[package] = importlib.metadata.version(package)
    require(versions["transformers"] == "4.57.6", "Select the pinned llama.cpp converter environment")
    return versions


def receipt_data(tier, kit, merged):
    pin = export_lock()["llama_cpp"]
    return {"format": 1, "tier": tier, "signature": signature(kit, tier), "merged": merged,
            "llama_cpp": pin, "private_evaluation_only": True, "inference_tested": False}


def load_receipt(folder, tier, stage, kit):
    receipt = metadata(folder / RECEIPT)
    require(receipt.get("stage") == stage, "Incorrect export stage")
    merged = receipt.get("merged")
    require(isinstance(merged, dict) and set(merged) == {"inventory_sha256", "shape", "tokenizer_sha256", "chat_sha256"},
            "Missing or unexpected merged-model identity")
    require(all(isinstance(merged[k], str) and HEX.fullmatch(merged[k])
                for k in ("inventory_sha256", "tokenizer_sha256", "chat_sha256")), "Invalid model identity digest")
    require(isinstance(merged["shape"], dict) and set(merged["shape"]) == set(gguf_check.SHAPE.values()) | {"vocab_size"}
            and all(type(n) is int and 0 < n <= 2_000_000 for n in merged["shape"].values()),
            "Invalid model geometry")
    baseline = receipt_data(tier, kit, merged)
    require(all(receipt.get(k) == v for k, v in baseline.items()), "Wrong kit, converter or model tier")
    fields = set(baseline) | {"stage", "converter_versions", "f16"}
    if stage != "f16":
        fields |= {"gguf", "quantizer_sha256", "threads"}
        require(isinstance(receipt.get("quantizer_sha256"), str) and HEX.fullmatch(receipt["quantizer_sha256"]),
                "Missing quantizer digest")
        require(type(receipt.get("threads")) is int and 1 <= receipt["threads"] <= 128, "Invalid thread count")
    if stage == "bundle":
        fields |= {"license_sha256", "bnb4_inventory_sha256", "lineage"}
    require(set(receipt) == fields, "Unexpected provenance fields")
    versions = receipt["converter_versions"]
    require(isinstance(versions, dict)
            and set(versions) == {"python", "torch", "numpy", "transformers", "tokenizers", "sentencepiece", "protobuf"}
            and all(isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9._+-]{1,64}", v) for v in versions.values())
            and versions["transformers"] == "4.57.6", "Unexpected converter version")
    f16 = receipt["f16"]
    require(isinstance(f16, dict) and set(f16) == {"bytes", "sha256", "precision", "tensors"}
            and f16["precision"] == "F16" and isinstance(f16["sha256"], str) and HEX.fullmatch(f16["sha256"])
            and all(type(f16[k]) is int and f16[k] > 0 for k in ("bytes", "tensors")), "Invalid F16 record")
    return receipt


def check_gguf(path, record, merged, accepted):
    require(isinstance(record, dict) and record.get("precision") in accepted, "Incorrect GGUF precision for tier")
    observed = gguf_check.inspect(path, record["precision"], merged["shape"], merged["chat_sha256"])
    require(observed == record, "GGUF content differs from its receipt")


def finish(dest, receipt):
    # A newly created directory without this last marker is never a valid input.
    data = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()
    with (dest / RECEIPT).open("xb") as stream:
        stream.write(data)
    return {"stage": receipt["stage"], "tier": receipt["tier"], "verified": True,
            "receipt_sha256": sha(data), "executed": True, "inference_tested": False}


def convert(args, kit):
    llama = source(args.llama_src)
    require(1 <= args.threads <= 128, "Choose 1–128 CPU threads")
    if args.action == "f16":
        src = private_location(args.merged)
        merged = qwen(src, args.tier, "merged", kit)
        receipt = receipt_data(args.tier, kit, merged)
        target, precision = F16, "F16"
        command = [sys.executable, "-B", llama / "convert_hf_to_gguf.py", src, "--outtype", "f16", "--outfile"]
    else:
        require(args.type in export_lock()["tiers"][args.tier]["quantizations"], "Choose a supported precision for this tier")
        tool = quantizer(args.quantizer, llama)
        src = private_location(args.f16)
        exact_files(src, (F16, RECEIPT))
        receipt = load_receipt(src, args.tier, "f16", kit)
        merged = receipt["merged"]
        check_gguf(src / F16, receipt["f16"], merged, ("F16",))
        receipt.update({"quantizer_sha256": file_hash(tool), "threads": args.threads})
        target, precision = args.tier.lower() + ".gguf", args.type
        command = [tool, src / F16]
    dest = new_destination(args.out, (src, llama))
    if args.plan:
        return {"stage": args.action, "tier": args.tier, "precision": precision, "executed": False}
    if args.action == "f16":
        receipt["converter_versions"] = converter_versions()
    dest.mkdir(mode=0o700)
    partial = dest / "partial.gguf"
    if args.action == "f16":
        command.append(partial)
    else:
        command.extend((partial, precision, args.threads))
    execute(command, dest, args.threads)
    if args.action == "f16":
        require(inventory_digest(inventory(src)) == merged["inventory_sha256"], "Merge changed during conversion")
    gguf_check.normalize_new_export(partial)
    record = gguf_check.inspect(partial, precision, merged["shape"], merged["chat_sha256"])
    receipt["stage"] = args.action
    receipt["f16" if args.action == "f16" else "gguf"] = record
    exact_files(dest, (partial.name,))
    partial.rename(dest / target)
    return finish(dest, receipt)


def lineage(args, kit, merged, bnb):
    origin = args.origin or (args.bnb4.parent / "bnb4-origin.json")
    if origin.exists() or origin.is_symlink() or args.origin:
        expected = {"format": 1, "tier": args.tier, "signature": signature(kit, args.tier),
                    "merged_inventory_sha256": merged["inventory_sha256"],
                    "bnb4_inventory_sha256": bnb["inventory_sha256"]}
        require(metadata(origin) == expected, "Quantization receipt differs from these two exports")
        return "launcher-receipt"
    require(args.attest_same_merge,
            "No BNB origin receipt. Regenerate using launch.py or review the older run before attesting its origin")
    return "operator-attestation"


def same_tokenizer(merged, bnb):
    require(all(merged[key] == bnb[key] for key in ("chat_sha256", "tokenizer_sha256", "shape")),
            "The BNB tokenizer, template or geometry differs from the selected GGUF source")


def bundle(args, kit):
    src = private_location(args.gguf)
    weights = private_location(args.bnb4)
    tier = args.tier
    profile = tier.lower() + ".gguf"
    exact_files(src, (profile, RECEIPT))
    receipt = load_receipt(src, tier, "compress", kit)
    license_body = check_license(args.license, tier)
    bnb = qwen(weights, tier, "bnb4", kit)
    same_tokenizer(receipt["merged"], bnb)
    kind = lineage(args, kit, receipt["merged"], bnb)
    allowed = export_lock()["tiers"][tier]["quantizations"]
    check_gguf(src / profile, receipt["gguf"], receipt["merged"], allowed)
    dest = new_destination(args.out, (src, weights))
    if args.plan:
        return {"stage": "bundle", "tier": tier, "lineage": kind, "executed": False}
    dest.mkdir(mode=0o700)
    copy_export(weights, dest / "bnb4")
    require(qwen(dest / "bnb4", tier, "bnb4", kit) == bnb, "BNB export changed during transfer")
    with (dest / "LICENSE").open("xb") as stream:
        stream.write(license_body)
    with (src / profile).open("rb") as original, (dest / profile).open("xb") as copy:
        shutil.copyfileobj(original, copy, length=4 * 1024 * 1024)
    check_gguf(dest / profile, receipt["gguf"], receipt["merged"], allowed)
    receipt.update({"stage": "bundle", "license_sha256": sha(license_body), "lineage": kind,
                    "bnb4_inventory_sha256": bnb["inventory_sha256"]})
    return finish(dest, receipt)


def verify(args, kit):
    root = private_location(args.directory)
    tier = args.tier
    profile = tier.lower() + ".gguf"
    exact_files(root, ("bnb4", profile, "LICENSE", RECEIPT))
    require(HEX.fullmatch(args.receipt_sha256) and file_hash(root / RECEIPT) == args.receipt_sha256,
            "Receipt does not match the sender's digest")
    receipt = load_receipt(root, tier, "bundle", kit)
    require(receipt["lineage"] in ("launcher-receipt", "operator-attestation"), "Invalid origin record")
    require(receipt["license_sha256"] == sha(check_license(root / "LICENSE", tier)), "Changed license receipt")
    bnb = qwen(root / "bnb4", tier, "bnb4", kit)
    same_tokenizer(receipt["merged"], bnb)
    require(bnb["inventory_sha256"] == receipt["bnb4_inventory_sha256"], "BNB export changed during transfer")
    check_gguf(root / profile, receipt["gguf"], receipt["merged"], export_lock()["tiers"][tier]["quantizations"])
    return {"verified": True, "tier": tier, "profile": tier.lower(), "quantization": receipt["gguf"]["precision"],
            "lineage": receipt["lineage"], "inference_tested": False, "private_evaluation_only": True}


def run(args):
    kit = source_lock()
    if args.action == "tools":
        llama = source(args.llama_src)
        result = {"source_verified": True, "commit": export_lock()["llama_cpp"]["commit"]}
        if args.quantizer:
            result["quantizer_sha256"] = file_hash(quantizer(args.quantizer, llama))
        return result
    if args.action == "verify":
        return verify(args, kit)
    require(args.approved or args.plan, "Use --plan first or confirm authorization for private use")
    if args.action == "seed":
        return seed(args, kit)
    if args.action == "bundle":
        return bundle(args, kit)
    return convert(args, kit)


if __name__ == "__main__":
    os.umask(0o077)
    cli = parser()
    try:
        print(json.dumps(run(cli.parse_args()), indent=2))
    except subprocess.CalledProcessError as exc:
        cli.error(f"Private stage failed with exit code {exc.returncode}. Keep incomplete files and choose a fresh output")
    except (OSError, ValueError, KeyError, TypeError, importlib.metadata.PackageNotFoundError) as exc:
        cli.error(str(exc))
