"""Pinned tool and input checks for private Nautical model exports."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from gguf_check import SHAPE
from handoff import HERE, REPO, private_location, regular, require, sha, signature
from verify_export import inventory, metadata, tensor_names, verify as verify_export

EXPORT_LOCK_SHA256 = "13a124dcbc55c67aa116af5da4af2eefb97e79d96a3302c5e05096b93abc0347"
HEX = re.compile(r"[a-f0-9]{64}")
# Flat inventory accepted by build/model.sh. Never forward training_args.bin,
# optimizer state, arbitrary Python files or an extra model alongside the weights.
PACKAGED = {
    "config.json", "generation_config.json", "added_tokens.json", "chat_template.jinja",
    "merges.txt", "nautical-model.json", "special_tokens_map.json", "tokenizer.json",
    "tokenizer_config.json", "vocab.json", "model.safetensors.index.json", "model.safetensors",
}
SHARD = re.compile(r"model-[0-9]{5}-of-[0-9]{5}\.safetensors")


def export_lock():
    raw = (HERE / "export.lock.json").read_bytes().replace(b"\r\n", b"\n")
    require(sha(raw) == EXPORT_LOCK_SHA256, "Changed export toolchain lock")
    return json.loads(raw)


def file_hash(path):
    require(regular(path), "Use a regular file without symlinks")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint(root):
    """Hash the converter, its bundled Python modules and quantization sources."""
    roots = ("conversion", "gguf-py/gguf", "tools/quantize")
    names = {"convert_hf_to_gguf.py", "CMakeLists.txt", "tools/CMakeLists.txt",
             "src/llama-quant.cpp", "ggml/src/ggml-quants.c", "ggml/src/ggml-quants.h",
             "requirements/requirements-convert_hf_to_gguf.txt",
             "requirements/requirements-convert_legacy_llama.txt"}
    for subtree in roots:
        directory = root / subtree
        require(directory.is_dir() and not directory.is_symlink(), "Missing converter source subtree")
        for file in directory.rglob("*"):
            require(not file.is_symlink(), "Unexpected link in converter source")
            if file.suffix in {".py", ".cpp", ".h", ".hpp", ".cmake"} or file.name == "CMakeLists.txt":
                names.add(file.relative_to(root).as_posix())
    total = hashlib.sha256()
    for name in sorted(names):
        file = root / name
        require(regular(file) and file.stat().st_size <= 16 * 1024 * 1024,
                "Missing or oversized converter source file")
        total.update(name.encode() + b"\0" + hashlib.sha256(file.read_bytes()).digest())
    return {"files": len(names), "sha256": total.hexdigest()}


def source(path):
    path = private_location(path)
    pin = export_lock()["llama_cpp"]
    git = path / ".git"
    head = git / "HEAD"
    require(git.is_dir() and not git.is_symlink() and regular(head) and head.stat().st_size <= 4096,
            "Use a regular checkout of the pinned llama.cpp revision")
    revision = head.read_text(encoding="ascii").strip()
    if revision.startswith("ref: "):
        ref = revision[5:]
        require(ref.startswith("refs/heads/") and ".." not in ref and re.fullmatch(r"[\w./-]+", ref),
                "Use a detached checkout of the pinned revision")
        branch = git / ref
        require(regular(branch) and branch.stat().st_size <= 4096 and branch.resolve().is_relative_to(git),
                "Use a detached checkout of the pinned revision")
        revision = branch.read_text(encoding="ascii").strip()
    require(revision == pin["commit"], "Wrong llama.cpp revision")
    require(fingerprint(path) == pin["selected_sources"], "Converter source fingerprint differs from the pin")
    require(file_hash(path / "convert_hf_to_gguf.py") == pin["converter_sha256"], "Changed converter script")
    return path


def quantizer(path, llama):
    path = private_location(path)
    require(path.name == "llama-quantize" and regular(path) and os.access(path, os.X_OK),
            "Expected a regular executable named llama-quantize")
    cache = path.parent.parent / "CMakeCache.txt"
    require(regular(cache) and 0 < cache.stat().st_size <= 4 * 1024 * 1024, "Missing CMake build record")
    origins = [line.split("=", 1)[1] for line in cache.read_text(encoding="utf-8").splitlines()
               if line.startswith("CMAKE_HOME_DIRECTORY:INTERNAL=")]
    require(len(origins) == 1 and Path(origins[0]).resolve() == llama,
            "Quantizer build points at a different source checkout")
    return path


def check_license(path, tier):
    require(regular(path) and 0 < path.stat().st_size <= 1024 * 1024,
            "Supply a regular copy of the selected revision's upstream LICENSE")
    body = path.read_bytes()
    require(sha(body) == export_lock()["tiers"][tier]["license_sha256"], "Incorrect upstream LICENSE for tier")
    return body


def qwen(directory, tier, kind, lock):
    """Reject wrong tiers, unverified or executable payloads and inconsistent tokenizers."""
    directory = private_location(directory)
    result = verify_export(directory, tier, kind, lock)
    files = inventory(directory)
    require(metadata(directory / "nautical-model.json").get("fine_tuned", True) is True,
            "Expected a tuned model export")
    require(all(name in PACKAGED or SHARD.fullmatch(name) for name in files), "Unsupported model payload filename")
    config = metadata(directory / "config.json")
    require(config.get("model_type") == "qwen2" and config.get("architectures") == ["Qwen2ForCausalLM"]
            and not config.get("auto_map"), "Expected an ordinary Qwen2 causal model")
    shape = {key: config.get(key) for key in (*SHAPE.values(), "vocab_size")}
    require(all(type(n) is int and 0 < n <= 2_000_000 for n in shape.values()), "Missing Qwen shape metadata")
    tokenizer = metadata(directory / "tokenizer_config.json")
    require(not tokenizer.get("auto_map"), "Unexpected custom tokenizer code")
    template = tokenizer.get("chat_template")
    if "chat_template.jinja" in files:
        template_path = directory / "chat_template.jinja"
        require(template_path.stat().st_size <= 1024 * 1024, "Oversized chat template")
        template = template_path.read_text(encoding="utf-8")
    require(isinstance(template, str) and template.strip(), "Missing Qwen conversation template")
    return {"inventory_sha256": result["inventory_sha256"], "shape": shape,
            "tokenizer_sha256": files["tokenizer.json"], "chat_sha256": sha(template.encode())}


def copy_export(src, dst):
    # The transport tool verifies all copied files and never loads model code.
    require(not dst.exists() and not dst.is_symlink(), "Choose a fresh destination")
    subprocess.run([sys.executable, "-IB", str(REPO / "tools" / "import_export.py"), str(src), str(dst)],
                   check=True, stdout=subprocess.DEVNULL)


def adapter_files(folder, tier, lock):
    require(folder.is_dir(), "Missing adapter directory")
    expected = signature(lock, tier)
    require(metadata(folder / "COMPLETE") == expected, "Adapter signature mismatch or incomplete run")
    config = metadata(folder / "adapter_config.json")
    require(config.get("peft_type") == "LORA" and config.get("task_type") == "CAUSAL_LM"
            and config.get("base_model_name_or_path") == expected["profile"]["id"]
            and config.get("revision") in (None, expected["profile"]["revision"])
            and config.get("r") == 16 and config.get("lora_alpha") == 32,
            "Adapter configuration differs from the pinned LoRA recipe")
    weights = folder / "adapter_model.safetensors"
    require(regular(weights), "Missing adapter safetensors")
    names = tensor_names(weights)
    require(all(name.endswith((".lora_A.weight", ".lora_B.weight")) for name in names)
            and any(name.endswith(".lora_A.weight") for name in names)
            and any(name.endswith(".lora_B.weight") for name in names), "Unexpected adapter tensors")
    return {name: file_hash(folder / name) for name in ("adapter_config.json", weights.name, "COMPLETE")}


def seed(args, lock):
    """Attach one trusted input to a newly checked job, leaving the source unchanged."""
    job = private_location(args.job)
    require(job.is_dir() and metadata(job / "checks.json").get("signature") == signature(lock, args.tier),
            "Run launch.py check in a new job with this tier first")
    require(all(p.name in {"checks.json", "runtime-versions.json"} and regular(p) for p in job.iterdir()),
            "Only a freshly checked job can accept an imported input")
    kind = "adapter" if args.adapter else "merged"
    src = private_location(args.adapter or args.merged)
    require(not job.is_relative_to(src) and not src.is_relative_to(job), "Keep source and new job separate")
    expected = (adapter_files(src, args.tier, lock) if kind == "adapter"
                else qwen(src, args.tier, kind, lock))
    if not args.plan:
        dest = job / kind
        if kind == "adapter":
            dest.mkdir(mode=0o700)
            # COMPLETE is copied last, after both data files have been verified.
            for name, digest in expected.items():
                with (src / name).open("rb") as source_file, (dest / name).open("xb") as target:
                    shutil.copyfileobj(source_file, target, length=4 * 1024 * 1024)
                require(file_hash(dest / name) == digest, "Adapter changed during import")
        else:
            copy_export(src, dest)
            require(qwen(dest, args.tier, kind, lock) == expected, "Merged model changed during import")
    return {"stage": "seed", "tier": args.tier, "input": kind, "executed": not args.plan, "verified": True}
