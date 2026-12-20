#!/usr/bin/env python3
"""Inventory the read-only live and installed image roots and locked Rust graph.

Run on authenticated images. The JSON records package declarations and
visible notice paths, not a decision about redistribution rights.
"""
import argparse
import json
from pathlib import Path


def packages(root):
    result = {}
    for desc in sorted((root / "var/lib/pacman/local").glob("*/desc")):
        fields = {}
        for block in desc.read_text(encoding="utf8").strip().split("\n\n"):
            key, *values = block.splitlines()
            fields[key.strip("%")] = values
        name, = fields["NAME"]
        version, = fields["VERSION"]
        if name in result or not name or "/" in name:
            raise ValueError("Invalid or duplicate installed package")
        files = (desc.parent / "files").read_text(encoding="utf8").splitlines()
        notices = sorted(path for path in files if path.startswith("usr/share/licenses/")
                         and not path.endswith("/"))
        result[name] = {"version": version, "licenses": fields.get("LICENSE", []),
                        "upstream": fields.get("URL", []), "notices": notices}
    if not result:
        raise ValueError("No local package database")
    return result


def dependencies(metadata):
    """Only include selected non-development edges of the filtered target graph."""
    result = {}
    for path in metadata:
        document = json.loads(path.read_text(encoding="utf8"))
        graph = document["resolve"]
        packages = {p["id"]: p for p in document["packages"]}
        edges = {node["id"]: node["deps"] for node in graph["nodes"]}
        todo = [graph["root"]]
        visited = set()
        while todo:
            identifier = todo.pop()
            if identifier in visited:
                continue
            visited.add(identifier)
            pkg = packages[identifier]
            if pkg["source"]:
                key = pkg["name"] + "@" + pkg["version"]
                row = {"license": pkg.get("license"), "upstream": pkg.get("repository"),
                       "source": pkg["source"]}
                if key in result and result[key] != row:
                    raise ValueError(f"Inconsistent metadata for {key}")
                result[key] = row
            todo.extend(dep["pkg"] for dep in edges[identifier]
                        if any(edge["kind"] != "dev" for edge in dep["dep_kinds"]))
    return result


def report(live, target, cargo):
    images = {"live": packages(live), "target": packages(target)}
    rust = dependencies(cargo)
    flags = {}
    for scope, records in images.items():
        flags[scope] = {
            "missing_license": [n for n, p in records.items() if not p["licenses"]],
            "custom_license": [n for n, p in records.items()
                               if any("LicenseRef-" in tag or "custom" in tag.lower()
                                      for tag in p["licenses"])],
            "unexpected_packages": sorted({"docker", "docker-compose", "podman", "dunst",
                                           "docker-rootless-extras", "rootlesskit"} & records.keys()),
        }
    flags["rust_missing_license"] = sorted(n for n, p in rust.items() if not p["license"])
    return {"schema": 1, "packages": images, "cargo_dependencies": rust, "review": flags}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--cargo", nargs="+", type=Path, required=True)
    args = parser.parse_args()
    data = report(args.live, args.target, args.cargo)
    print(json.dumps(data, indent=2, sort_keys=True))
    return int(any(data["review"][k]["unexpected_packages"] for k in ("live", "target")))


if __name__ == "__main__":
    raise SystemExit(main())
