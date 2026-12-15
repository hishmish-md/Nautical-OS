"""Load the checked-in Nautical catalog from its trusted repo path.

This module relies on packaging/catalog.py as the single source of truth for
profile resolution, dependency propagation, direct Arch package requests, and
template fingerprints.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TRUSTED_CATALOG_PATH = REPO_ROOT / "packaging" / "catalog.py"

PROFILE_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$", re.ASCII)
MODULE_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]*$", re.ASCII)
PACKAGE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9@._+-]*$", re.ASCII)
GROUP_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$", re.ASCII)
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$", re.ASCII)

FORBIDDEN_GROUPS = frozenset({"live", "live-extra", "build-deps"})
PINNED_MODULES = frozenset({"desktop", "keyring", "identity", "art"})

SAFE_NEW_PROFILE_IDS = (
    "trial-local",
    "custom-local",
    "trimmed-local",
    "workstation-local",
)

BASE_PACKAGE_FILES = (
    ("base", "config/packages/base.txt", "Base Arch system, kernel, bootloader, and core CLI"),
    ("target", "config/packages/target.txt", "Target hardware drivers, snapshots, audio, and utilities"),
    ("desktop-list", "desktop/packages.txt", "Hyprland, Openbox fallback, portals, fonts, and desktop apps"),
)

PROFILE_SUMMARIES = {
    "standard": (
        "Full desktop, development, hosting, voice, and assistant features. "
        "Supports both Desktop and Complete images."
    ),
    "no-assistant": (
        "Development and hosting kept. Assistant, UI, speech payload, and model "
        "runtime dropped at build time. Desktop image only."
    ),
    "desktop-core": (
        "Desktop, handbook, and recovery kept. Development, hosting, assistant, "
        "and inference groups dropped. Desktop image only."
    ),
}

GROUP_PURPOSES = {
    "development": "Compilers, Git, Node.js, Rust, Go, and Python tooling",
    "hosting": "Docker engine, Compose, and Buildx",
    "voice": "Offline speech synthesis and Whisper CLI runtime",
    "models": "Local llama.cpp inference binary",
}

COMPONENT_RISKS = {
    "keyring": {
        "level": "pinned",
        "text": "Pinned core dependency. Required by the UEFI desktop installer and local repository trust.",
    },
    "identity": {
        "level": "pinned",
        "text": "Pinned core dependency. Required for Nautical distribution defaults and identity.",
    },
    "art": {
        "level": "pinned",
        "text": "Pinned core dependency. Required for GRUB boot theme and terminal assets.",
    },
    "desktop": {
        "level": "pinned",
        "text": "Pinned core dependency. Required for Hyprland, Openbox fallback, and display login.",
    },
    "assistant": {
        "level": "moderate",
        "text": "Removes local CLI diagnostics and typed administration. Also drops Nautical UI and voice data.",
    },
    "runtime": {
        "level": "moderate",
        "text": "Removes loopback model inference and disables Complete image builds. Also drops Nautical UI and voice data.",
    },
    "app": {
        "level": "low",
        "text": "Removes Nautical graphical assistant, floating chat, sidebar, and voice UI. Also drops offline English speech data.",
    },
    "voice": {
        "level": "low",
        "text": "Removes offline English Whisper recognition data. Speech packages in the voice group remain under --omit.",
    },
    "workbench": {
        "level": "low",
        "text": "Removes Nautical project templates and rootless container helpers. Development and hosting groups remain under --omit.",
    },
    "host": {
        "level": "low",
        "text": "Removes local service and container status viewer. Hosting group packages remain under --omit.",
    },
    "recovery": {
        "level": "essential",
        "text": "Essential service risk. Removes snapshot checks, local backup, restore, hardware checks, and nautical-update.",
    },
    "handbook": {
        "level": "caution",
        "text": "Offline documentation risk. Removes searchable offline handbook and desktop shortcut guide.",
    },
}

COMPONENT_GROUP_LINKS = {
    "workbench": ["development", "hosting"],
    "host": ["hosting"],
    "runtime": ["models"],
    "app": ["voice"],
    "voice": ["voice"],
}


def validate_token(value: Any, pattern: re.Pattern[str], label: str) -> str:
    """Validate that a value is a string matching an ASCII allowlist pattern."""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def load_catalog_module() -> ModuleType:
    """Import packaging/catalog.py from its full trusted repository path."""
    trusted_dir = (REPO_ROOT / "packaging").resolve()
    catalog_path = TRUSTED_CATALOG_PATH
    if catalog_path.is_symlink() or not catalog_path.is_file():
        raise FileNotFoundError(f"Trusted catalog file not found: {catalog_path}")
    resolved = catalog_path.resolve()
    if resolved.parent != trusted_dir or resolved.name != "catalog.py":
        raise ValueError(f"Refusing to load catalog outside trusted path: {resolved}")

    spec = importlib.util.spec_from_file_location("nautical_trusted_catalog", resolved)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module spec from {resolved}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _compute_edges(raw_catalog: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """Build sorted direct local dependency edges for each component."""
    by_name = {record["name"]: key for key, record in raw_catalog.items()}
    edges: dict[str, list[str]] = {}
    for key, record in raw_catalog.items():
        validate_token(key, MODULE_KEY_RE, "component key")
        validate_token(record["name"], PACKAGE_NAME_RE, "package name")
        deps = set(record.get("requires", []))
        for pkg in record["depends"]:
            validate_token(pkg, PACKAGE_NAME_RE, "dependency package name")
            if pkg.startswith("nautical-"):
                if pkg not in by_name:
                    raise ValueError(f"Missing local dependency {pkg}")
                deps.add(by_name[pkg])
        if not deps <= raw_catalog.keys():
            raise ValueError(f"Unknown module dependency under {key}")
        edges[key] = sorted(deps)
    return edges


def _compute_reverse_closure(
    keys: list[str],
    edges: dict[str, list[str]],
) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, dict[str, list[str]]]]:
    """Compute direct dependants, transitive dependants, and shortest drop chains."""
    dependants: dict[str, list[str]] = {k: [] for k in keys}
    for key, deps in edges.items():
        for dep in deps:
            dependants[dep].append(key)
    for k in dependants:
        dependants[k].sort()

    transitive: dict[str, list[str]] = {}
    paths: dict[str, dict[str, list[str]]] = {}
    for root in keys:
        seen: dict[str, list[str]] = {root: [root]}
        queue = [root]
        while queue:
            current = queue.pop(0)
            for nxt in dependants[current]:
                if nxt not in seen:
                    seen[nxt] = seen[current] + [nxt]
                    queue.append(nxt)
        del seen[root]
        transitive[root] = [k for k in keys if k in seen]
        paths[root] = seen
    return dependants, transitive, paths


def _pick_suggested_ids(existing_profiles: set[str]) -> list[str]:
    """Return safe, non-colliding profile IDs for the config/profiles.toml snippet."""
    choices = [pid for pid in SAFE_NEW_PROFILE_IDS if pid not in existing_profiles]
    counter = 1
    while len(choices) < 3:
        candidate = f"trial-local-{counter}"
        if candidate not in existing_profiles and candidate not in choices:
            choices.append(candidate)
        counter += 1
    return choices


def build_model(catalog_mod: ModuleType | None = None) -> dict[str, Any]:
    """Build the complete validated configurator dataset from the real catalog."""
    mod = catalog_mod if catalog_mod is not None else load_catalog_module()

    raw_project = mod.read("config/project.toml")
    raw_profiles = mod.read("config/profiles.toml")
    raw_catalog = mod.read("packaging/components.toml")

    if not raw_profiles:
        raise ValueError("config/profiles.toml defines no profiles")
    if not raw_catalog:
        raise ValueError("packaging/components.toml defines no components")

    module_order = list(raw_catalog.keys())
    edges = _compute_edges(raw_catalog)
    dependants, transitive_dependants, drop_paths = _compute_reverse_closure(
        module_order, edges
    )

    # Read base package files using catalog.py's own words() validator.
    base_sources: dict[str, dict[str, Any]] = {}
    for source_id, rel_path, purpose in BASE_PACKAGE_FILES:
        pkgs = sorted(set(mod.words(rel_path)))
        base_sources[source_id] = {
            "id": source_id,
            "path": rel_path,
            "purpose": purpose,
            "packages": pkgs,
        }

    # Resolve every profile via catalog.manifest() as the source of truth.
    profiles: dict[str, dict[str, Any]] = {}
    profile_order: list[str] = []
    all_groups: set[str] = set()

    for profile_id, raw_entry in raw_profiles.items():
        validate_token(profile_id, PROFILE_ID_RE, "profile id")
        manifest_data = mod.manifest(profile_id)
        declared_omit = list(raw_entry["omit"])
        groups = list(raw_entry["groups"])
        for grp in groups:
            validate_token(grp, GROUP_NAME_RE, "group name")
            if grp in FORBIDDEN_GROUPS:
                raise ValueError(f"Invalid installed package group {grp!r}")
            all_groups.add(grp)

        effective_omit = [m for m in module_order if m not in manifest_data["modules"]]
        complete_supported = "runtime" in manifest_data["modules"]
        summary = PROFILE_SUMMARIES.get(
            profile_id,
            "Custom profile loaded from config/profiles.toml.",
        )

        profiles[profile_id] = {
            "id": profile_id,
            "summary": summary,
            "declared_omit": declared_omit,
            "effective_omit": effective_omit,
            "groups": groups,
            "complete_supported": complete_supported,
            "edition_support": (
                "Desktop and Complete images"
                if complete_supported
                else "Desktop image only (model runtime omitted)"
            ),
            "manifest": manifest_data,
        }
        profile_order.append(profile_id)

    # Read all referenced group package lists via catalog.py's words().
    group_sources: dict[str, dict[str, Any]] = {}
    for group_name in sorted(all_groups):
        rel_path = f"config/packages/{group_name}.txt"
        pkgs = sorted(set(mod.words(rel_path)))
        group_sources[group_name] = {
            "id": group_name,
            "path": rel_path,
            "purpose": GROUP_PURPOSES.get(
                group_name,
                f"External Arch packages from {rel_path}",
            ),
            "packages": pkgs,
        }

    # Build component records with data-driven edges and group overlaps.
    components: dict[str, dict[str, Any]] = {}
    for key in module_order:
        record = raw_catalog[key]
        arch_deps = sorted(
            {pkg for pkg in record["depends"] if not pkg.startswith("nautical-")}
        )
        linked_groups: list[str] = []
        explicit_links = set(COMPONENT_GROUP_LINKS.get(key, []))
        for group_name in sorted(all_groups):
            grp_pkgs = set(group_sources[group_name]["packages"])
            if group_name in explicit_links or (set(arch_deps) & grp_pkgs):
                linked_groups.append(group_name)

        risk_info = COMPONENT_RISKS.get(
            key,
            {
                "level": "low",
                "text": "Optional component. Review package and workflow impact before omitting.",
            },
        )
        components[key] = {
            "key": key,
            "name": record["name"],
            "description": record["description"],
            "compile": bool(record.get("compile", False)),
            "programs": list(record.get("programs", [])),
            "depends": list(record["depends"]),
            "local_depends": edges[key],
            "arch_depends": arch_deps,
            "dependants": dependants[key],
            "transitive_dependants": transitive_dependants[key],
            "drop_paths": drop_paths[key],
            "pinned": key in PINNED_MODULES,
            "risk": risk_info,
            "linked_groups": linked_groups,
        }

    # Validate parity between our decomposed package sources and catalog.manifest().
    model = {
        "project": {
            "name": str(raw_project["project"]["name"]),
            "id": str(raw_project["project"]["id"]),
            "version": validate_token(
                raw_project["project"]["version"], VERSION_RE, "project version"
            ),
            "architecture": str(raw_project["project"]["architecture"]),
            "desktop": dict(raw_project.get("desktop", {})),
            "installation": dict(raw_project.get("installation", {})),
            "models": dict(raw_project.get("models", {})),
        },
        "default_profile": (
            mod.DEFAULT if mod.DEFAULT in profiles else profile_order[0]
        ),
        "profile_order": profile_order,
        "profiles": profiles,
        "module_order": module_order,
        "pinned_modules": sorted(PINNED_MODULES),
        "components": components,
        "base_sources": base_sources,
        "group_sources": group_sources,
        "suggested_new_ids": _pick_suggested_ids(set(profiles.keys())),
    }

    for profile_id in profile_order:
        computed = resolve_profile_state(model, profile_id, extra_omit=())
        authoritative = profiles[profile_id]["manifest"]
        for field in ("modules", "packages", "compile", "programs", "requested"):
            if computed[field] != authoritative[field]:
                raise RuntimeError(
                    f"Parity check failed for profile {profile_id!r} field {field!r}"
                )

    return model


def resolve_profile_state(
    model: dict[str, Any],
    profile_id: str,
    extra_omit: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Evaluate a profile with optional extra omissions using the model data.

    Mirrors the exact propagation and package-union rules of packaging/catalog.py
    so tests can verify 100% parity across all valid omission subsets.
    """
    if profile_id not in model["profiles"]:
        raise ValueError(f"Unknown build profile {profile_id!r}")

    profile = model["profiles"][profile_id]
    components = model["components"]
    module_order = model["module_order"]

    explicit_omit = set(profile["declared_omit"])
    for item in extra_omit:
        if item not in components:
            raise ValueError(f"Unknown component {item!r}")
        explicit_omit.add(item)

    absent = set(explicit_omit)
    while True:
        extra = {
            key
            for key in module_order
            if key not in absent and (set(components[key]["local_depends"]) & absent)
        }
        if not extra:
            break
        absent.update(extra)

    pinned_hit = set(model["pinned_modules"]) & absent
    if pinned_hit:
        raise ValueError(
            f"Pinned core dependencies cannot be omitted: {sorted(pinned_hit)}"
        )

    active_modules = [k for k in module_order if k not in absent]
    active_packages = [components[k]["name"] for k in active_modules]
    compile_units = [k for k in active_modules if components[k]["compile"]]
    programs = sorted(
        {p for k in active_modules for p in components[k]["programs"]}
    )

    requested_set: set[str] = set()
    for src in model["base_sources"].values():
        requested_set.update(src["packages"])
    for grp in profile["groups"]:
        requested_set.update(model["group_sources"][grp]["packages"])
    for k in active_modules:
        requested_set.update(components[k]["arch_depends"])

    return {
        "profile": profile_id,
        "modules": active_modules,
        "packages": active_packages,
        "compile": compile_units,
        "programs": programs,
        "requested": sorted(requested_set),
        "absent": [k for k in module_order if k in absent],
        "groups": list(profile["groups"]),
        "complete_supported": "runtime" in active_modules,
    }
