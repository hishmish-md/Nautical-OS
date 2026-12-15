#!/usr/bin/env python3
"""Offline desktop package explorer generator for Nautical 0.1.0.

Reads a locally extracted Arch pacman local database directory and a matching
pacman -Q package list, cross-checks all package names and versions, resolves
direct dependencies by name only, and exports a standalone offline HTML page
plus a machine-readable JSON snapshot.

Usage:
    python -ISB tools/inventory/inventory.py \
        --local-db DIR --packages FILE --html FRESH.html --json FRESH.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# Support isolated mode (-I) by adding only this tool's own directory.
TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

from page import render_html  # noqa: E402

SCHEMA_VERSION = "nautical-package-inventory/v1"
RELEASE_LABEL = "Nautical 0.1.0"

MAX_DESC_BYTES = 2 * 1024 * 1024
MAX_PACKAGES_FILE_BYTES = 16 * 1024 * 1024

SECTION_HEADER_RE = re.compile(r"^%([A-Z0-9_]+)%$", re.ASCII)
DEP_OP_RE = re.compile(r"(>=|<=|=|>|<)")

ALLOWED_DESC_FIELDS = frozenset(
    {
        "NAME",
        "VERSION",
        "DESC",
        "ARCH",
        "LICENSE",
        "ISIZE",
        "SIZE",
        "REASON",
        "GROUPS",
        "DEPENDS",
        "PROVIDES",
        "OPTDEPENDS",
    }
)


def _is_plain_entry(meta: os.stat_result) -> bool:
    """Return True when the filesystem entry is not a Windows reparse point."""
    return not bool(getattr(meta, "st_file_attributes", 0) & 0x400)


def _validate_path_string(raw: str, label: str) -> Path:
    if not raw or "\x00" in raw:
        raise ValueError(f"{label} must be a non-empty local path")
    if raw.startswith(("\\\\", "//")):
        raise ValueError(f"{label} must be a local filesystem path")
    path = Path(raw)
    if os.name == "nt":
        if path.drive.startswith("\\\\"):
            raise ValueError(f"{label} must not be a UNC path")
        rest = raw[len(path.drive) :]
        if ":" in rest:
            raise ValueError(f"{label} must not use alternate data streams")
    return path


def _validate_input_dir(raw: str, label: str) -> Path:
    path = _validate_path_string(raw, label)
    try:
        meta = path.lstat()
    except OSError as exc:
        raise FileNotFoundError(f"{label} directory not found") from exc
    if not _is_plain_entry(meta) or not stat.S_ISDIR(meta.st_mode):
        raise ValueError(f"{label} must be a regular local directory")
    return path


def _read_regular_text(path: Path, max_bytes: int, label: str) -> str:
    try:
        meta = path.lstat()
    except OSError as exc:
        raise FileNotFoundError(f"{label} not found") from exc
    if not _is_plain_entry(meta) or not stat.S_ISREG(meta.st_mode):
        raise ValueError(f"{label} must be a regular local file")
    if meta.st_size > max_bytes:
        raise ValueError(f"{label} exceeds maximum supported size")
    with path.open("rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"{label} exceeds maximum supported size")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} is not valid UTF-8") from exc


def validate_output_path(raw: str, label: str) -> Path:
    """Validate a destination output file path without following symlinks."""
    path = _validate_path_string(raw, label)
    if path.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink for {label}")
    if path.exists():
        raise ValueError(f"{label} requires an unused file name")
    parent = path.parent if str(path.parent) else Path(".")
    try:
        parent_meta = parent.lstat()
    except OSError as exc:
        raise FileNotFoundError(f"Parent directory does not exist for {label}") from exc
    if not _is_plain_entry(parent_meta) or not stat.S_ISDIR(parent_meta.st_mode):
        raise ValueError(f"Parent of {label} must be a regular directory")
    return path


def split_dep_spec(raw: str) -> tuple[str, str]:
    """Split a pacman dependency or provides entry into (name, version_constraint)."""
    match = DEP_OP_RE.search(raw)
    if not match:
        return raw, ""
    return raw[: match.start()], raw[match.start() :]


def _parse_non_negative_int(raw: str, field_name: str, pkg_name: str) -> int:
    text = raw.strip()
    if not text or not text.isdigit():
        raise ValueError(f"Invalid %{field_name}% value for package {pkg_name}")
    return int(text)


def parse_desc_text(text: str, entry_label: str = "desc") -> dict[str, Any]:
    """Parse selected Arch pacman desc fields from UTF-8 text.

    Only reads %NAME%, %VERSION%, %DESC%, %ARCH%, %LICENSE%, %ISIZE% or %SIZE%,
    %REASON%, %GROUPS%, %DEPENDS%, %PROVIDES%, and %OPTDEPENDS%.
    """
    sections: dict[str, list[str]] = {}
    current_field: str | None = None
    current_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_field, current_lines
        if current_field is None:
            return
        while current_lines and current_lines[-1] == "":
            current_lines.pop()
        if current_field in ALLOWED_DESC_FIELDS:
            if current_field in sections:
                sections[current_field].extend(current_lines)
            else:
                sections[current_field] = list(current_lines)
        current_field = None
        current_lines = []

    for line in text.splitlines():
        header_match = SECTION_HEADER_RE.match(line)
        if header_match:
            _flush()
            current_field = header_match.group(1)
            current_lines = []
        elif current_field is not None:
            current_lines.append(line)
    _flush()

    name_vals = [v for v in sections.get("NAME", []) if v != ""]
    if len(name_vals) != 1:
        raise ValueError(f"Missing or invalid %NAME% in {entry_label}")
    name = name_vals[0]

    version_vals = [v for v in sections.get("VERSION", []) if v != ""]
    if len(version_vals) != 1:
        raise ValueError(f"Missing or invalid %VERSION% for package {name}")
    version = version_vals[0]

    desc_lines = sections.get("DESC", [])
    description = "\n".join(desc_lines) if desc_lines else ""

    arch_vals = [v for v in sections.get("ARCH", []) if v != ""]
    arch = arch_vals[0] if arch_vals else ""

    licenses = [v for v in sections.get("LICENSE", []) if v != ""]

    installed_size: int | None = None
    isize_vals = [v for v in sections.get("ISIZE", []) if v != ""]
    size_vals = [v for v in sections.get("SIZE", []) if v != ""]
    if isize_vals:
        if len(isize_vals) != 1:
            raise ValueError(f"Multiple %ISIZE% values for package {name}")
        installed_size = _parse_non_negative_int(isize_vals[0], "ISIZE", name)
    if size_vals:
        if len(size_vals) != 1:
            raise ValueError(f"Multiple %SIZE% values for package {name}")
        parsed_size = _parse_non_negative_int(size_vals[0], "SIZE", name)
        if installed_size is None:
            installed_size = parsed_size

    reason_vals = [v for v in sections.get("REASON", []) if v != ""]
    if not reason_vals:
        reason = "unspecified"
        reason_raw: str | None = None
    elif len(reason_vals) == 1:
        reason_raw = reason_vals[0]
        if reason_raw == "1":
            reason = "dependency"
        elif reason_raw == "0":
            reason = "explicit"
        else:
            reason = "other"
    else:
        raise ValueError(f"Multiple %REASON% values for package {name}")

    groups = [v for v in sections.get("GROUPS", []) if v != ""]
    depends_raw = [v for v in sections.get("DEPENDS", []) if v != ""]
    provides = [v for v in sections.get("PROVIDES", []) if v != ""]
    optdepends = [v for v in sections.get("OPTDEPENDS", []) if v != ""]

    is_nautical = (
        name == "nautical"
        or name.startswith("nautical-")
        or any(g == "nautical" or g.startswith("nautical-") for g in groups)
    )

    return {
        "name": name,
        "version": version,
        "description": description,
        "arch": arch,
        "licenses": licenses,
        "installed_size": installed_size,
        "reason": reason,
        "reason_raw": reason_raw,
        "groups": groups,
        "nautical": is_nautical,
        "provides": provides,
        "depends_raw": depends_raw,
        "optdepends": optdepends,
    }


def parse_packages_text(text: str) -> dict[str, str]:
    """Parse pacman -Q output into an exact {package_name: version} mapping."""
    packages: dict[str, str] = {}
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line:
            raise ValueError(f"Blank line in packages list at line {line_no}")
        parts = line.split(" ")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ValueError(f"Malformed package entry at line {line_no}")
        name, version = parts
        if any(ch.isspace() for ch in name) or any(ch.isspace() for ch in version):
            raise ValueError(f"Unexpected whitespace in package entry at line {line_no}")
        if name in packages:
            raise ValueError(f"Duplicate package in packages list ({name})")
        packages[name] = version
    return packages


def load_local_db(local_db_dir: Path) -> dict[str, dict[str, Any]]:
    """Read all package desc files from a flat local pacman database directory."""
    records: dict[str, dict[str, Any]] = {}
    entries = sorted(local_db_dir.iterdir(), key=lambda p: p.name)
    for entry in entries:
        meta = entry.lstat()
        if not _is_plain_entry(meta):
            raise ValueError(f"Refusing non-plain entry in local db ({entry.name})")
        if stat.S_ISREG(meta.st_mode) and entry.name == "ALPM_DB_VERSION":
            continue
        if not stat.S_ISDIR(meta.st_mode):
            raise ValueError(f"Expected package subdirectory in local db ({entry.name})")
        desc_path = entry / "desc"
        desc_text = _read_regular_text(desc_path, MAX_DESC_BYTES, f"{entry.name}/desc")
        record = parse_desc_text(desc_text, entry_label=entry.name)
        name = record["name"]
        if name in records:
            raise ValueError(f"Duplicate package in local db ({name})")
        records[name] = record
    return records


def cross_check_packages(
    db_records: dict[str, dict[str, Any]],
    listed_packages: dict[str, str],
) -> None:
    """Verify exact name and version parity between local-db and pacman -Q list."""
    db_names = set(db_records.keys())
    list_names = set(listed_packages.keys())

    missing_in_db = sorted(list_names - db_names)
    if missing_in_db:
        sample = ", ".join(missing_in_db[:5])
        raise ValueError(
            f"Packages listed in packages file but missing from local db ({len(missing_in_db)}) — {sample}"
        )

    extra_in_db = sorted(db_names - list_names)
    if extra_in_db:
        sample = ", ".join(extra_in_db[:5])
        raise ValueError(
            f"Packages present in local db but missing from packages file ({len(extra_in_db)}) — {sample}"
        )

    mismatches: list[str] = []
    for name in sorted(db_names):
        db_ver = db_records[name]["version"]
        list_ver = listed_packages[name]
        if db_ver != list_ver:
            mismatches.append(f"{name} ({db_ver} != {list_ver})")
    if mismatches:
        sample = ", ".join(mismatches[:5])
        raise ValueError(
            f"Version mismatch between local db and packages file ({len(mismatches)}) — {sample}"
        )


def build_inventory_model(
    db_records: dict[str, dict[str, Any]],
    listed_packages: dict[str, str],
) -> dict[str, Any]:
    """Cross-check inputs, resolve dependencies by name only, and build the export model."""
    cross_check_packages(db_records, listed_packages)

    installed_names = set(db_records.keys())

    # Build virtual provider lookup map: provided_name -> sorted [provider_pkg_name, ...]
    providers_sets: dict[str, set[str]] = {}
    for name, rec in db_records.items():
        for raw_prov in rec["provides"]:
            prov_name, _ = split_dep_spec(raw_prov)
            if prov_name:
                providers_sets.setdefault(prov_name, set()).add(name)
    providers_map: dict[str, list[str]] = {
        prov: sorted(pkgs) for prov, pkgs in providers_sets.items()
    }

    reverse_links: dict[str, list[dict[str, Any]]] = {name: [] for name in installed_names}
    resolved_depends: dict[str, list[dict[str, Any]]] = {}
    unresolved_dep_entries = 0

    for name in sorted(installed_names):
        rec = db_records[name]
        dep_entries: list[dict[str, Any]] = []
        for raw_dep in rec["depends_raw"]:
            dep_name, constraint = split_dep_spec(raw_dep)
            if dep_name in installed_names:
                match_kind = "package"
                targets = [dep_name]
                if dep_name != name:
                    reverse_links[dep_name].append(
                        {"package": name, "raw": raw_dep, "via": None}
                    )
            elif dep_name in providers_map:
                match_kind = "virtual"
                targets = list(providers_map[dep_name])
                for target in targets:
                    if target != name:
                        reverse_links[target].append(
                            {"package": name, "raw": raw_dep, "via": dep_name}
                        )
            else:
                match_kind = "unresolved"
                targets = []
                unresolved_dep_entries += 1

            dep_entries.append(
                {
                    "raw": raw_dep,
                    "name": dep_name,
                    "constraint": constraint,
                    "match": match_kind,
                    "targets": targets,
                }
            )
        resolved_depends[name] = dep_entries

    license_counter: Counter[str] = Counter()
    total_installed_bytes = 0
    nautical_count = 0
    packages_out: list[dict[str, Any]] = []

    for name in sorted(installed_names):
        rec = db_records[name]
        if rec["nautical"]:
            nautical_count += 1
        if rec["installed_size"] is not None:
            total_installed_bytes += rec["installed_size"]
        for lic in set(rec["licenses"]):
            license_counter[lic] += 1

        # Group reverse links by (package, via) while preserving all raw specs.
        grouped_rev: dict[tuple[str, str | None], set[str]] = {}
        for item in reverse_links[name]:
            key = (item["package"], item["via"])
            grouped_rev.setdefault(key, set()).add(item["raw"])
        dedup_rev = [
            {
                "package": rev_pkg,
                "via": via,
                "specs": sorted(raw_specs),
            }
            for (rev_pkg, via), raw_specs in sorted(
                grouped_rev.items(),
                key=lambda kv: (kv[0][0], kv[0][1] or ""),
            )
        ]

        packages_out.append(
            {
                "name": rec["name"],
                "version": rec["version"],
                "description": rec["description"],
                "arch": rec["arch"],
                "licenses": rec["licenses"],
                "installed_size": rec["installed_size"],
                "reason": rec["reason"],
                "reason_raw": rec["reason_raw"],
                "groups": rec["groups"],
                "nautical": rec["nautical"],
                "provides": rec["provides"],
                "depends": resolved_depends[name],
                "optdepends": rec["optdepends"],
                "required_by": dedup_rev,
            }
        )

    licenses_out = [
        {"id": lic_id, "count": count}
        for lic_id, count in sorted(license_counter.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    return {
        "schema": SCHEMA_VERSION,
        "release": RELEASE_LABEL,
        "scope": {
            "target": "Base installed-system SquashFS target only",
            "dependency_resolution": (
                "Name-only matching against installed packages and known virtual provides "
                "without version constraint solving"
            ),
            "limitations": [
                "Base installed target image only",
                "Packaged license identifiers come from pacman metadata and are not a legal license review",
                "Optional model weights, extra runtime payloads, live environment packages, embedded dependencies, and later system changes are outside scope",
                "Missing pacman reason metadata is not used to infer installation intention, and no necessity or removal claims are made",
            ],
        },
        "summary": {
            "package_count": len(packages_out),
            "nautical_count": nautical_count,
            "total_installed_bytes": total_installed_bytes,
            "unique_licenses": len(licenses_out),
            "unresolved_dependency_entries": unresolved_dep_entries,
            "virtual_provider_names": len(providers_map),
        },
        "licenses": licenses_out,
        "packages": packages_out,
    }


def generate_inventory(local_db_raw: str, packages_raw: str) -> dict[str, Any]:
    """Load inputs from disk, validate parity, and return the inventory model."""
    local_db_dir = _validate_input_dir(local_db_raw, "--local-db")
    packages_path = _validate_path_string(packages_raw, "--packages")
    packages_text = _read_regular_text(packages_path, MAX_PACKAGES_FILE_BYTES, "--packages")
    listed_packages = parse_packages_text(packages_text)
    db_records = load_local_db(local_db_dir)
    return build_inventory_model(db_records, listed_packages)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate an offline Nautical 0.1.0 desktop package explorer and JSON export."
    )
    parser.add_argument(
        "--local-db",
        required=True,
        help="Path to locally extracted var/lib/pacman/local directory",
    )
    parser.add_argument(
        "--packages",
        required=True,
        help="Path to pacman -Q package list file",
    )
    parser.add_argument(
        "--html",
        default=None,
        help="Output path for standalone offline HTML page",
    )
    parser.add_argument(
        "--json",
        default=None,
        help="Output path for machine-readable JSON export",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.html and not args.json:
        print("Error specify at least one of --html or --json", file=sys.stderr)
        return 2

    try:
        html_path = validate_output_path(args.html, "--html") if args.html else None
        json_path = validate_output_path(args.json, "--json") if args.json else None
        if html_path is not None and json_path is not None:
            if html_path.resolve() == json_path.resolve():
                raise ValueError("--html and --json must point to different files")

        model = generate_inventory(args.local_db, args.packages)

        if json_path is not None:
            json_text = json.dumps(model, ensure_ascii=True, indent=2) + "\n"
            with json_path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(json_text)

        if html_path is not None:
            html_text = render_html(model)
            with html_path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(html_text)
    except (OSError, ValueError) as exc:
        print(f"Error {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
