#!/usr/bin/env python3
"""Verify a private v2.1 merged or BNB export without loading a model."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from handoff import TIERS, private_location, regular, require, signature, source_lock

FORMATS = {"merged": "fp16", "bnb4": "bnb-nf4"}
ENTRY = re.compile(r"([a-f0-9]{64})  ([a-zA-Z0-9][a-zA-Z0-9._-]+)")
ALLOWED_SUFFIXES = {".safetensors", ".json", ".txt", ".jinja", ".model", ".tiktoken", ".vocab"}


def unique(pairs):
    obj = {}
    for key, val in pairs:
        require(key not in obj, "Duplicate JSON key")
        obj[key] = val
    return obj


def metadata(path):
    require(regular(path) and 0 < path.stat().st_size <= 16 * 1024 * 1024, f"Bad metadata size for {path.name}")
    data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    require(isinstance(data, dict), f"Expected a JSON object in {path.name}")
    return data


def inventory(directory):
    manifest = directory / "SHA256SUMS"
    require(regular(manifest) and 0 < manifest.stat().st_size <= 1024 * 1024, "Missing or oversized SHA256SUMS")
    entries = {}
    for row in manifest.read_text(encoding="ascii").splitlines():
        match = ENTRY.fullmatch(row)
        require(match is not None, "Invalid SHA256SUMS entry")
        digest, name = match.groups()
        require(name not in entries and name != manifest.name, "Duplicate or self-referencing export entry")
        require(Path(name).suffix in ALLOWED_SUFFIXES, f"Unexpected export type for {name}")
        entries[name] = digest
    require({"config.json", "tokenizer.json", "nautical-model.json"} <= entries.keys(),
            "Export missing model metadata")
    require({f.name for f in directory.iterdir()} == set(entries) | {manifest.name},
            "Export contains missing or unlisted files")
    require(all(regular(directory / name) for name in entries), "Links and nested export files are forbidden")
    return entries


def inventory_digest(entries):
    """Stable across the CRLF to LF normalization in tools/import_export.py."""
    rows = "".join(f"{entries[name]}  {name}\n" for name in sorted(entries))
    return hashlib.sha256(rows.encode("ascii")).hexdigest()


def tensor_names(path):
    """Static bounds checks only. No pickle deserialization, GPU use or model code."""
    with path.open("rb") as stream:
        n = int.from_bytes(stream.read(8), "little")
        size = path.stat().st_size - 8 - n
        require(0 < n <= 64 * 1024 * 1024 and size > 0, f"Invalid tensor header in {path.name}")
        header = json.loads(stream.read(n), object_pairs_hook=unique)
    require(isinstance(header, dict), "Expected a safetensors object")
    header.pop("__metadata__", None)
    require(bool(header), "Empty weight shard")
    spans = []
    for name, item in header.items():
        require(isinstance(item, dict) and item.get("dtype") and isinstance(item.get("shape"), list),
                f"Invalid tensor metadata in {path.name}")
        pair = item.get("data_offsets")
        require(isinstance(pair, list) and len(pair) == 2 and all(type(v) is int for v in pair)
                and 0 <= pair[0] <= pair[1] <= size, f"Invalid tensor bounds in {path.name}")
        spans.append(pair)
    end = 0
    for start, stop in sorted(spans):
        require(start == end, f"Overlapping or missing tensor data in {path.name}")
        end = stop
    require(end == size, f"Unaccounted bytes in {path.name}")
    return set(header)


def verify(directory, tier, kind, lock):
    directory = private_location(directory)
    require(directory.is_dir(), "Missing export directory")
    require(kind in FORMATS, "Unknown export format")
    files = inventory(directory)
    model = metadata(directory / "nautical-model.json")
    for key, expected in signature(lock, tier).items():
        require(model.get(key) == expected, f"Export {key} differs from this tier and source kit")
    require(model.get("provider") == "vllm" and model.get("precision") == FORMATS[kind],
            "Export precision or provider mismatch")
    cfg = metadata(directory / "config.json")
    quant = cfg.get("quantization_config")
    if kind == "bnb4":
        require(isinstance(quant, dict) and quant.get("quant_method") == "bitsandbytes"
                and quant.get("bnb_4bit_quant_type") == "nf4", "Missing NF4 quantization metadata")
    else:
        require(not quant, "Expected an unquantized merged export")
    require((directory / "tokenizer.json").stat().st_size > 0, "Empty tokenizer")
    shards = {name for name in files if name.endswith(".safetensors")}
    require(bool(shards), "No safetensors weights")
    owners = {}
    for name, expected in files.items():
        path = directory / name
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == expected, f"Corrupt file {name}")
        if name in shards:
            for tensor in tensor_names(path):
                require(tensor not in owners, "Duplicate tensor across weight shards")
                owners[tensor] = name
    index = "model.safetensors.index.json"
    if len(shards) > 1 or index in files:
        require(index in files, "Missing shard index")
        require(metadata(directory / index).get("weight_map") == owners, "Shard index does not match stored tensors")
    return {"verified": True, "tier": tier, "format": kind, "files": len(files), "shards": len(shards),
            "tensors": len(owners), "manifest_sha256": hashlib.sha256((directory / "SHA256SUMS").read_bytes()).hexdigest(),
            "inventory_sha256": inventory_digest(files), "inference_tested": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tier", choices=TIERS, required=True)
    parser.add_argument("--format", choices=tuple(FORMATS), required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.directory, args.tier, args.format, source_lock()), indent=2))
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
