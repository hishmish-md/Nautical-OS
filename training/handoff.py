#!/usr/bin/env python3
"""Read, verify and hydrate the owner's private Nautical v2.1 kit. Python 3.11+."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LOCK_SHA256 = "757aa8e7f0ade48c54f2e233ca0b394d3c701b7081202285cc3b971b84e3da94"
TIERS = ("Light", "Full")
MAX_UNPACKED = 64 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def regular(path):
    return path.is_file() and not path.is_symlink()


def private_location(path):
    """A private tree can never be the checkout or a descendant of it."""
    path = Path(path).expanduser()
    require(not path.is_symlink(), "Choose a regular private directory, not a link")
    path = path.resolve()
    require(not path.is_relative_to(REPO), "The private workspace must be outside this repository")
    return path


def source_lock():
    raw = (HERE / "source.lock.json").read_bytes().replace(b"\r\n", b"\n")
    require(sha(raw) == LOCK_SHA256, "Source lock changed. Review the hash pin before importing anything")
    data = json.loads(raw)
    require(data["format"] == 1 and data["version"] == "v2.1", "Unexpected kit version")
    require(set(data["profiles"]) == set(TIERS) and len(data["members"]) == 18, "Incomplete source lock")
    return data


def pinned_file(path, expected, label):
    path = Path(path).expanduser()
    require(regular(path), f"{label} must be a regular file")
    size = expected["bytes"]
    require(path.stat().st_size == size, f"{label} size differs from the source lock")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    require(len(raw) == size and sha(raw) == expected["sha256"], f"{label} SHA-256 mismatch")
    return raw


def member_parts(name):
    parts = PurePosixPath(name).parts
    require(
        len(parts) >= 2 and parts[0] == "dataset" and "/".join(parts) == name
        and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", p) for p in parts),
        "Unsafe member name in kit",
    )
    return parts


def signature(lock, tier):
    require(tier in TIERS, "Unknown tier")
    return {"profile": lock["profiles"][tier], **lock["signature"]}


def validate_signature(blobs, lock):
    source = "dataset/training/"
    require(
        sha(blobs[source + "run.py"] + blobs[source + "core.py"]) == lock["signature"]["code"],
        "Runner and core byte signature changed",
    )
    require(sha(blobs["dataset/raw/revised.jsonl"]) == lock["signature"]["data"], "Data signature changed")
    for tier in TIERS:
        require(json.loads(blobs[source + tier + ".json"]) == lock["profiles"][tier], "Tier profile changed")


def read_archive(archive, lock, notebook=None):
    """Validate all bytes before creating the destination. Never execute archive content."""
    if notebook is not None:
        pinned_file(notebook, lock["notebook"], "Notebook")
    raw = pinned_file(archive, lock["archive"], "Archive")
    expected = lock["members"]
    blobs = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        names = bundle.namelist()
        require(len(names) == len(set(names)), "Duplicate ZIP member")
        require(set(names) == set(expected), "ZIP contents differ from the locked inventory")
        require(sum(item.file_size for item in bundle.infolist()) <= MAX_UNPACKED, "Archive too large")
        for item in bundle.infolist():
            name = item.filename
            member_parts(name)
            mode = stat.S_IFMT(item.external_attr >> 16)
            require(mode in (0, stat.S_IFREG) and not item.is_dir(), "Archive contains a non-regular member")
            require(not (item.flag_bits & 1), "Encrypted archives are unsupported")
            meta = expected[name]
            require(item.file_size == meta["bytes"], f"Size mismatch for {name}")
            with bundle.open(item) as stream:
                data = stream.read(meta["bytes"] + 1)
            require(len(data) == meta["bytes"] and sha(data) == meta["sha256"], f"Digest mismatch for {name}")
            blobs[name] = data
    validate_signature(blobs, lock)
    return blobs


def verify_workspace(workspace, lock):
    work = private_location(workspace)
    dataset = work / "dataset"
    require(dataset.is_dir() and not dataset.is_symlink(), "Missing regular dataset directory")
    actual = set()
    for item in dataset.rglob("*"):
        require(not item.is_symlink(), "Unexpected link under dataset")
        if not item.is_dir():
            actual.add(item.relative_to(work).as_posix())
    require(actual == set(lock["members"]), "Missing or unexpected files in the private source tree")
    blobs = {}
    for name, meta in lock["members"].items():
        path = work.joinpath(*member_parts(name))
        blobs[name] = pinned_file(path, meta, name)
    validate_signature(blobs, lock)
    return work


def hydrate(archive, workspace, lock, notebook=None):
    dest = private_location(workspace)
    require(dest.parent.is_dir(), "Create the parent directory for the new private workspace first")
    require(not dest.exists(), "Destination exists. Verify it or use a new private workspace")
    blobs = read_archive(archive, lock, notebook)
    # Exclusive creation protects a running experiment. No overwrite or resume
    # mode exists for hydration. Never merge an incomplete private source tree.
    dest.mkdir(mode=0o700, exist_ok=False)
    for name, blob in blobs.items():
        path = dest.joinpath(*member_parts(name))
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(blob)
        if os.name == "posix":
            path.chmod(0o600)
    return verify_workspace(dest, lock)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("inspect", "hydrate"):
        command = commands.add_parser(action)
        command.add_argument("archive", type=Path)
        if action == "hydrate":
            command.add_argument("workspace", type=Path)
        command.add_argument("--notebook", type=Path, help="Also verify the original notebook without executing it")
    commands.add_parser("verify").add_argument("workspace", type=Path)
    args = parser.parse_args()
    try:
        lock = source_lock()
        if args.action == "inspect":
            read_archive(args.archive, lock, args.notebook)
        elif args.action == "hydrate":
            hydrate(args.archive, args.workspace, lock, args.notebook)
        else:
            verify_workspace(args.workspace, lock)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    print(json.dumps({"verified": True, "version": lock["version"], "members": len(lock["members"]),
                      "signature": lock["signature"], "action": args.action}, indent=2))


if __name__ == "__main__":
    main()
