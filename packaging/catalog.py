#!/usr/bin/env python3
"""Resolve the same distribution profile for compile, packaging and image creation."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = "standard"


def read(path):
    return tomllib.loads((ROOT / path).read_text(encoding="utf-8"))


def words(path):
    for line in (ROOT / path).read_text().splitlines():
        name = line.partition("#")[0].strip()
        if name:
            if not re.fullmatch(r"[a-z0-9][a-z0-9@._+-]*", name):
                raise ValueError(f"{path} has an invalid package entry {name!r}")
            yield name


def selected(profile, *, omit=()):
    """Omit dependants of an omitted component. Fail if a reference is unknown."""
    settings = read("config/profiles.toml")
    catalog = read("packaging/components.toml")
    if profile not in settings:
        raise ValueError(f"Unknown build profile {profile!r}. Choose from {', '.join(settings)}.")
    chosen = settings[profile]
    if set(chosen) != {"omit","groups"}:
        raise ValueError("A build profile needs omit and groups")
    absent = set(chosen["omit"]).union(omit)
    unknown = absent.difference(catalog)
    if unknown:
        raise ValueError(f"Unknown components {sorted(unknown)}")
    by_name = {record["name"]: key for key, record in catalog.items()}
    if len(by_name) != len(catalog):
        raise ValueError("Duplicate pacman package name")
    edges = {}
    for key, record in catalog.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", key):
            raise ValueError(f"Invalid module {key!r}")
        supported = {"name", "description", "depends", "optdepends", "compile", "programs", "requires"}
        if set(record) - supported:
            raise ValueError(f"Unknown component keys under {key}")
        edges[key] = set(record.get("requires", []))
        for pkg in record["depends"]:
            if pkg.startswith("nautical-"):
                if pkg not in by_name:
                    raise ValueError(f"Missing local dependency {pkg}")
                edges[key].add(by_name[pkg])
        if not edges[key] <= catalog.keys():
            raise ValueError(f"Unknown module dependency under {key}")
    while True:
        extra = {key for key, deps in edges.items() if deps & absent} - absent
        if not extra:
            break
        absent.update(extra)
    if {"desktop", "keyring", "identity", "art"} & absent:
        raise ValueError("This UEFI desktop installer requires the desktop, keyring, identity and boot art")
    active = {key: entry for key, entry in catalog.items() if key not in absent}
    groups = chosen["groups"]
    if len(set(groups)) != len(groups):
        raise ValueError("Repeated package group")
    for group in groups:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", group) or group in ("live","live-extra","build-deps"):
            raise ValueError(f"Invalid installed package group {group!r}")
    requested = set()
    for path in ("config/packages/base.txt", "config/packages/target.txt",
                 "desktop/packages.txt", *(f"config/packages/{g}.txt" for g in groups)):
        requested.update(words(path))
    for entry in active.values():
        requested.update(pkg for pkg in entry["depends"] if not pkg.startswith("nautical-"))
    return active, sorted(requested)


def manifest(profile, *, omit=()):
    catalog, requested = selected(profile, omit=omit)
    project = read("config/project.toml")
    # Do not silently claim support for a changed disk layout or runtime API.
    required = {
        "project": {"id": "nautical", "architecture": "x86_64"},
        "installation": {"installer": "calamares", "bootloader": "grub", "filesystem": "btrfs"},
        "models": {"port": 8787, "profiles": ["light", "full"], "provider": "vllm"},
    }
    for section, matched in required.items():
        for key, expected in matched.items():
            if project[section][key] != expected:
                raise ValueError(f"{section}.{key} requires an interface change")
    version = project["project"]["version"]
    if not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version):
        raise ValueError("Build version must be major.minor.patch")
    programs = sorted({p for x in catalog.values() for p in x.get("programs", [])})
    return {
        "version": version,
        "profile": profile,
        "arch": project["project"]["architecture"],
        "modules": list(catalog),
        "packages": [x["name"] for x in catalog.values()],
        "compile": [k for k, v in catalog.items() if v.get("compile")],
        "programs": programs,
        "requested": requested,
        "template": hashlib.sha256(("\n".join(requested) + "\n").encode()).hexdigest()[:12],
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("field", nargs="?", default="json",
                     choices=["json", "version", "modules", "compile", "programs", "packages",
                              "requested", "template", "profile"])
    cli.add_argument("--profile", default=os.environ.get("NAUTICAL_PROFILE", DEFAULT))
    cli.add_argument("--omit", action="append", default=[], help="Preview optional omissions")
    cli.add_argument("--complete", action="store_true", help="Check support for bundled inference")
    args = cli.parse_args()
    try:
        release = manifest(args.profile, omit=args.omit)
        if args.complete and "runtime" not in release["modules"]:
            raise ValueError("Complete images require the model runtime")
    except (KeyError, ValueError, FileNotFoundError) as exc:
        cli.error(str(exc))
    if args.field == "json":
        print(json.dumps(release, indent=2))
    else:
        data = release[args.field]
        # Each line is one item consumed by mapfile in the build scripts.
        # An empty list must yield zero lines, including for desktop-core.
        if isinstance(data, list):
            for item in data:
                print(item)
        else:
            print(data)


if __name__ == "__main__":
    main()
