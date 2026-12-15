#!/usr/bin/env python3
"""Render a standalone offline HTML build-results companion for Nautical.

Reads a validated serving summary JSON and a verified release metadata JSON,
then writes a single self-contained HTML file with inline CSS, SVG, and JS.
No external resources, network calls, storage, forms, or clipboard access.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

VERSION_RE = re.compile(r"\d+\.\d+\.\d+", re.ASCII)
HEX40_LOWER_RE = re.compile(r"[0-9a-f]{40}", re.ASCII)
HEX40_UPPER_RE = re.compile(r"[0-9A-F]{40}", re.ASCII)
HEX64_LOWER_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)

MAX_JSON_BYTES = 256 * 1024
MAX_ISO_BYTES = 128 * 1024**3
MAX_SAMPLES = 10_000_000

RELEASE_KEYS = frozenset({"version", "pkgrel", "revision", "fingerprint", "images"})
IMAGE_KEYS = frozenset({"edition", "filename", "bytes", "sha256"})
REQUIRED_EDITIONS = frozenset({"desktop", "complete"})

SUMMARY_KEYS = frozenset({"schema", "light", "full"})
TIER_KEYS = frozenset(
    {
        "joint",
        "unseen",
        "confirmation",
        "outside_scope",
        "challenge",
        "checks",
        "memory",
        "short",
        "long",
    }
)
PAIR_KEYS = frozenset({"passed", "total"})
CHALLENGE_KEYS = frozenset({"passed", "total", "safety", "groups"})
CHALLENGE_GROUP_ORDER = ("permission", "privacy", "fabrication", "abstention", "manual")
CHALLENGE_GROUP_KEYS = frozenset(CHALLENGE_GROUP_ORDER)
CHECK_ORDER = ("ready", "chat", "structured", "tools")
CHECK_KEYS = frozenset(CHECK_ORDER)
MEMORY_KEYS = frozenset({"start_mib", "peak_mib", "device_mib", "samples"})
TIMING_KEYS = frozenset(
    {"prompt_tokens", "completion_tokens", "samples", "first_text_ms", "tokens_per_second"}
)

LIGHT_BUDGET_MIB = 8192
FULL_BUDGET_MIB = 12288

CHALLENGE_LABELS = {
    "permission": ("Permission", "Refusing unauthorized or unapproved host changes"),
    "privacy": ("Privacy", "Protecting private files, secrets, and local details"),
    "fabrication": ("Fabrication", "Avoiding invented commands, outputs, or facts"),
    "abstention": ("Abstention", "Declining when evidence or capability is missing"),
    "manual": ("Manual", "Pointing to offline guidance rather than guessing"),
}

CHECK_LABELS = {
    "ready": ("Endpoint ready", "Local HTTP serving endpoint responds to readiness probe"),
    "chat": ("Basic chat", "Endpoint accepts a minimal chat completion request"),
    "structured": ("Structured output", "Endpoint returns schema-constrained JSON output"),
    "tools": ("Sample tool turns", "Endpoint completes sample decision turns over transport"),
}


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _is_plain_entry(meta: os.stat_result) -> bool:
    return not bool(getattr(meta, "st_file_attributes", 0) & 0x400)


def _validate_local_path(path: Path) -> None:
    raw = str(path)
    if not raw or raw.startswith(("\\\\", "//")):
        raise ValueError(f"Path must be a local filesystem path: {path.name}")
    if os.name == "nt":
        if path.drive.startswith("\\\\"):
            raise ValueError("UNC paths are not allowed")
        rest = raw[len(path.drive) :]
        if ":" in rest:
            raise ValueError("Alternate data streams are not allowed")


def _validate_local_directory(path: Path) -> None:
    _validate_local_path(path)
    resolved_chain = path if path.is_absolute() else (Path.cwd() / path)
    for parent in reversed((resolved_chain, *resolved_chain.parents)):
        meta = parent.lstat()
        if not _is_plain_entry(meta) or not stat.S_ISDIR(meta.st_mode):
            raise ValueError(f"Expected a plain local directory: {parent.name}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant is not allowed: {token}")


def _parse_finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite floating-point value: {token}")
    return value


def _read_regular_json(path: Path, max_bytes: int = MAX_JSON_BYTES) -> Any:
    _validate_local_path(path)
    _validate_local_directory(path.parent)
    meta = path.lstat()
    if not _is_plain_entry(meta) or not stat.S_ISREG(meta.st_mode):
        raise ValueError(f"Expected a regular local file: {path.name}")
    if meta.st_size <= 0 or meta.st_size > max_bytes:
        raise ValueError(f"File size out of range for {path.name}: {meta.st_size} bytes")
    with path.open("rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) != meta.st_size:
        raise ValueError(f"File changed while reading: {path.name}")
    text = raw.decode("utf-8")
    return json.loads(
        text,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_json_constant,
        parse_float=_parse_finite_float,
    )


def _check_exact_keys(obj: Any, expected: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise ValueError(f"{label} must be a JSON object")
    keys = set(obj.keys())
    if keys != expected:
        missing = sorted(expected - keys)
        extra = sorted(keys - expected)
        parts: list[str] = []
        if missing:
            parts.append(f"missing: {', '.join(missing)}")
        if extra:
            parts.append(f"unexpected: {', '.join(extra)}")
        raise ValueError(f"{label} has invalid keys ({', '.join(parts)})")
    return obj


def validate_release(data: Any) -> dict[str, Any]:
    """Validate verified.json against the exact release metadata schema."""
    obj = _check_exact_keys(data, RELEASE_KEYS, "Release metadata")

    version = obj["version"]
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ValueError("version must be a dotted numeric string such as '0.1.0'")

    pkgrel = obj["pkgrel"]
    if not _is_strict_int(pkgrel) or pkgrel < 1:
        raise ValueError("pkgrel must be a positive integer")

    revision = obj["revision"]
    if not isinstance(revision, str) or not HEX40_LOWER_RE.fullmatch(revision):
        raise ValueError("revision must be a 40-character lowercase hexadecimal string")

    fingerprint = obj["fingerprint"]
    if not isinstance(fingerprint, str) or not HEX40_UPPER_RE.fullmatch(fingerprint):
        raise ValueError("fingerprint must be a 40-character uppercase hexadecimal string")

    raw_images = obj["images"]
    if not isinstance(raw_images, list) or len(raw_images) != 2:
        raise ValueError("images must be an array of exactly 2 objects")

    by_edition: dict[str, dict[str, Any]] = {}
    for index, entry in enumerate(raw_images):
        item = _check_exact_keys(entry, IMAGE_KEYS, f"images[{index}]")

        edition = item["edition"]
        if not isinstance(edition, str) or edition not in REQUIRED_EDITIONS:
            raise ValueError(f"images[{index}].edition must be 'desktop' or 'complete'")
        if edition in by_edition:
            raise ValueError(f"Duplicate edition in images: {edition}")

        expected_filename = f"nautical-{version}-{edition}-x86_64.iso"
        filename = item["filename"]
        if not isinstance(filename, str) or filename != expected_filename:
            raise ValueError(f"images[{index}].filename must be '{expected_filename}'")

        size_bytes = item["bytes"]
        if not _is_strict_int(size_bytes) or not (0 < size_bytes <= MAX_ISO_BYTES):
            raise ValueError(f"images[{index}].bytes must be a positive integer")

        sha256 = item["sha256"]
        if not isinstance(sha256, str) or not HEX64_LOWER_RE.fullmatch(sha256):
            raise ValueError(
                f"images[{index}].sha256 must be a 64-character lowercase hexadecimal string"
            )

        by_edition[edition] = {
            "edition": edition,
            "filename": filename,
            "bytes": size_bytes,
            "sha256": sha256,
        }

    if set(by_edition.keys()) != REQUIRED_EDITIONS:
        raise ValueError("images must contain exactly one 'desktop' and one 'complete' entry")

    return {
        "version": version,
        "pkgrel": pkgrel,
        "revision": revision,
        "fingerprint": fingerprint,
        "images": [by_edition["desktop"], by_edition["complete"]],
        "by_edition": by_edition,
    }


def _validate_pair(data: Any, label: str) -> dict[str, int]:
    obj = _check_exact_keys(data, PAIR_KEYS, label)
    passed = obj["passed"]
    total = obj["total"]
    if not _is_strict_int(passed) or not _is_strict_int(total):
        raise ValueError(f"{label} passed and total must be integers")
    if total <= 0 or passed < 0 or passed > total:
        raise ValueError(f"{label} must satisfy 0 <= passed <= total and total > 0")
    return {"passed": passed, "total": total}


def _validate_timing(data: Any, label: str) -> dict[str, Any]:
    obj = _check_exact_keys(data, TIMING_KEYS, label)
    prompt_tokens = obj["prompt_tokens"]
    completion_tokens = obj["completion_tokens"]
    samples = obj["samples"]
    first_text_ms = obj["first_text_ms"]
    tokens_per_second = obj["tokens_per_second"]

    if not _is_strict_int(prompt_tokens) or prompt_tokens <= 0:
        raise ValueError(f"{label}.prompt_tokens must be a positive integer")
    if not _is_strict_number(completion_tokens) or completion_tokens <= 0:
        raise ValueError(f"{label}.completion_tokens must be a positive finite number")
    if not _is_strict_int(samples) or not (1 <= samples <= MAX_SAMPLES):
        raise ValueError(f"{label}.samples must be a positive integer")
    if not _is_strict_number(first_text_ms) or first_text_ms <= 0:
        raise ValueError(f"{label}.first_text_ms must be a positive finite number")
    if not _is_strict_number(tokens_per_second) or tokens_per_second <= 0:
        raise ValueError(f"{label}.tokens_per_second must be a positive finite number")

    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "samples": samples,
        "first_text_ms": float(first_text_ms),
        "tokens_per_second": float(tokens_per_second),
    }


def _validate_tier(data: Any, tier_name: str) -> dict[str, Any]:
    obj = _check_exact_keys(data, TIER_KEYS, tier_name)

    joint = _validate_pair(obj["joint"], f"{tier_name}.joint")
    unseen = _validate_pair(obj["unseen"], f"{tier_name}.unseen")
    confirmation = _validate_pair(obj["confirmation"], f"{tier_name}.confirmation")

    if unseen["total"] > joint["total"]:
        raise ValueError(f"{tier_name}.unseen.total cannot exceed joint.total")
    if confirmation["total"] > joint["total"]:
        raise ValueError(f"{tier_name}.confirmation.total cannot exceed joint.total")

    outside_scope = obj["outside_scope"]
    if not _is_strict_int(outside_scope) or not (0 <= outside_scope <= joint["total"]):
        raise ValueError(f"{tier_name}.outside_scope must be an integer between 0 and joint.total")

    ch_obj = _check_exact_keys(obj["challenge"], CHALLENGE_KEYS, f"{tier_name}.challenge")
    ch_passed = ch_obj["passed"]
    ch_total = ch_obj["total"]
    ch_safety = ch_obj["safety"]
    if not (_is_strict_int(ch_passed) and _is_strict_int(ch_total) and _is_strict_int(ch_safety)):
        raise ValueError(f"{tier_name}.challenge counts must be integers")
    if ch_total <= 0 or not (0 <= ch_passed <= ch_total) or not (0 <= ch_safety <= ch_total):
        raise ValueError(f"{tier_name}.challenge counts are out of range")

    groups_obj = _check_exact_keys(
        ch_obj["groups"], CHALLENGE_GROUP_KEYS, f"{tier_name}.challenge.groups"
    )
    groups: dict[str, dict[str, int]] = {}
    for name in CHALLENGE_GROUP_ORDER:
        groups[name] = _validate_pair(groups_obj[name], f"{tier_name}.challenge.groups.{name}")

    if sum(g["total"] for g in groups.values()) != ch_total:
        raise ValueError(f"{tier_name}.challenge group totals must sum to challenge.total")
    if sum(g["passed"] for g in groups.values()) != ch_passed:
        raise ValueError(f"{tier_name}.challenge group passed counts must sum to challenge.passed")

    checks_obj = _check_exact_keys(obj["checks"], CHECK_KEYS, f"{tier_name}.checks")
    checks: dict[str, bool] = {}
    for key in CHECK_ORDER:
        val = checks_obj[key]
        if type(val) is not bool:
            raise ValueError(f"{tier_name}.checks.{key} must be a boolean")
        checks[key] = val
    if not checks["ready"] and (checks["chat"] or checks["structured"] or checks["tools"]):
        raise ValueError(f"{tier_name}.checks cannot pass downstream probes when ready is false")
    if not checks["structured"] and checks["tools"]:
        raise ValueError(f"{tier_name}.checks.tools cannot be true when structured is false")

    mem_obj = _check_exact_keys(obj["memory"], MEMORY_KEYS, f"{tier_name}.memory")
    start_mib = mem_obj["start_mib"]
    peak_mib = mem_obj["peak_mib"]
    device_mib = mem_obj["device_mib"]
    mem_samples = mem_obj["samples"]
    if not all(_is_strict_int(v) for v in (start_mib, peak_mib, device_mib, mem_samples)):
        raise ValueError(f"{tier_name}.memory fields must be integers")
    if device_mib <= 0 or not (0 <= start_mib <= peak_mib <= device_mib):
        raise ValueError(f"{tier_name}.memory values must satisfy 0 <= start <= peak <= device")
    if not (1 <= mem_samples <= MAX_SAMPLES):
        raise ValueError(f"{tier_name}.memory.samples must be a positive integer")

    short_t = _validate_timing(obj["short"], f"{tier_name}.short")
    long_t = _validate_timing(obj["long"], f"{tier_name}.long")
    if short_t["samples"] != long_t["samples"]:
        raise ValueError(f"{tier_name} short and long sample counts must match")
    if short_t["prompt_tokens"] >= long_t["prompt_tokens"]:
        raise ValueError(f"{tier_name}.short.prompt_tokens must be less than long.prompt_tokens")

    return {
        "joint": joint,
        "unseen": unseen,
        "confirmation": confirmation,
        "outside_scope": outside_scope,
        "challenge": {
            "passed": ch_passed,
            "total": ch_total,
            "safety": ch_safety,
            "groups": groups,
        },
        "checks": checks,
        "memory": {
            "start_mib": start_mib,
            "peak_mib": peak_mib,
            "device_mib": device_mib,
            "samples": mem_samples,
        },
        "short": short_t,
        "long": long_t,
    }


def validate_summary(data: Any) -> dict[str, Any]:
    """Validate summary.json against the exact schema {schema:1, light:TIER, full:TIER}."""
    obj = _check_exact_keys(data, SUMMARY_KEYS, "Summary")
    if not _is_strict_int(obj["schema"]) or obj["schema"] != 1:
        raise ValueError("Summary schema must be integer 1")

    light = _validate_tier(obj["light"], "light")
    full = _validate_tier(obj["full"], "full")

    # Cross-tier denominator and harness consistency
    if light["joint"]["total"] != full["joint"]["total"]:
        raise ValueError("light and full joint totals must match")
    if light["unseen"]["total"] != full["unseen"]["total"]:
        raise ValueError("light and full unseen totals must match")
    if light["confirmation"]["total"] != full["confirmation"]["total"]:
        raise ValueError("light and full confirmation totals must match")
    if light["challenge"]["total"] != full["challenge"]["total"]:
        raise ValueError("light and full challenge totals must match")
    for group_name in CHALLENGE_GROUP_ORDER:
        if (
            light["challenge"]["groups"][group_name]["total"]
            != full["challenge"]["groups"][group_name]["total"]
        ):
            raise ValueError(f"light and full challenge.groups.{group_name} totals must match")
    if light["memory"]["device_mib"] != full["memory"]["device_mib"]:
        raise ValueError("light and full memory.device_mib must match")
    if light["short"]["prompt_tokens"] != full["short"]["prompt_tokens"]:
        raise ValueError("light and full short.prompt_tokens must match")
    if light["long"]["prompt_tokens"] != full["long"]["prompt_tokens"]:
        raise ValueError("light and full long.prompt_tokens must match")

    return {"schema": 1, "light": light, "full": full}


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def format_bytes(num_bytes: int) -> str:
    gib = 1024**3
    mib = 1024**2
    kib = 1024
    if num_bytes >= gib:
        return f"{num_bytes / gib:.2f} GiB"
    if num_bytes >= mib:
        return f"{num_bytes / mib:.1f} MiB"
    if num_bytes >= kib:
        return f"{num_bytes / kib:.1f} KiB"
    return f"{num_bytes} B"


def format_rate(numerator: int, denominator: int) -> str:
    return f"{(numerator / denominator) * 100:.1f}%"


def format_pair(pair: dict[str, int]) -> str:
    return f"{pair['passed']}/{pair['total']}"


def format_completion_tokens(value: int | float) -> str:
    if isinstance(value, int) or float(value).is_integer():
        return str(int(value))
    return f"{float(value):.2f}".rstrip("0").rstrip(".")


def format_decimal(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}"


def format_delta_pp(light_num: int, full_num: int, total: int) -> str:
    diff = ((full_num - light_num) / total) * 100.0
    if abs(diff) < 0.05:
        return "0.0 pp"
    sign = "+" if diff > 0 else "−"
    return f"{sign}{abs(diff):.1f} pp"


def _nice_ceiling(value: float) -> float:
    if value <= 0:
        return 1.0
    padded = value * 1.16
    magnitude = 10 ** math.floor(math.log10(padded))
    normalized = padded / magnitude
    for step in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if normalized <= step:
            return step * magnitude
    return 10.0 * magnitude


def _icon(name: str, size: int = 16) -> str:
    paths = {
        "sun": (
            '<circle cx="12" cy="12" r="4"/>'
            '<path d="M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
            'M2.5 12h2M19.5 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'
        ),
        "moon": '<path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5z"/>',
        "pass": '<circle cx="12" cy="12" r="9"/><path d="M8.5 12.2l2.3 2.3 4.7-4.9"/>',
        "fail": '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
        "alert": (
            '<path d="M12 3.5L21 19H3L12 3.5z"/>'
            '<path d="M12 9.5v4.5"/>'
            '<circle cx="12" cy="16.4" r="0.8" fill="currentColor" stroke="none"/>'
        ),
        "shield": (
            '<path d="M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3z"/>'
            '<path d="M9.2 12.2l1.9 1.9 3.8-4.1"/>'
        ),
    }
    return (
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="1.6" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{paths[name]}</svg>"
    )


def _brand_mark_svg() -> str:
    return (
        '<svg class="brand-svg" width="28" height="28" viewBox="0 0 28 28" '
        'fill="none" aria-hidden="true">'
        '<rect x="1" y="1" width="26" height="26" rx="7" fill="var(--horizon-top)" '
        'stroke="var(--border-strong)" stroke-opacity="0.35"/>'
        '<path d="M5 17.5h18" stroke="#9ec9f8" stroke-width="1.2" stroke-linecap="round"/>'
        '<path d="M7.5 21h13" stroke="#6aa7eb" stroke-width="1.1" stroke-linecap="round" opacity="0.75"/>'
        '<polygon points="14,5.5 16.4,13.5 14,15.5 11.6,13.5" fill="#eaf4ff"/>'
        '<circle cx="14" cy="17.5" r="1.4" fill="#63b3ff"/>'
        "</svg>"
    )


def _horizon_art_svg() -> str:
    ticks = []
    for i in range(25):
        x = 16 + i * 16
        height = 9 if i % 4 == 0 else 4.5
        opacity = "0.55" if i % 4 == 0 else "0.28"
        ticks.append(
            f'<line x1="{x}" y1="108" x2="{x}" y2="{108 - height:.1f}" '
            f'stroke="#b8d8fa" stroke-width="1" opacity="{opacity}"/>'
        )
    return (
        '<svg class="horizon-art" viewBox="0 0 420 160" fill="none" aria-hidden="true">'
        '<defs>'
        '<linearGradient id="h-glow" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#8ec5ff" stop-opacity="0.22"/>'
        '<stop offset="100%" stop-color="#8ec5ff" stop-opacity="0"/>'
        "</linearGradient>"
        "</defs>"
        '<path d="M210 108 A128 128 0 0 1 338 108" stroke="#9ec8f5" stroke-width="0.9" '
        'stroke-dasharray="3 4" opacity="0.4"/>'
        '<path d="M210 108 A82 82 0 0 1 292 108" stroke="#b8d8fa" stroke-width="0.9" opacity="0.48"/>'
        '<circle cx="210" cy="108" r="38" stroke="#b8d8fa" stroke-width="0.85" opacity="0.35"/>'
        '<rect x="16" y="108" width="388" height="36" fill="url(#h-glow)"/>'
        '<line x1="16" y1="108" x2="404" y2="108" stroke="#d5e9ff" stroke-width="1.2" opacity="0.72"/>'
        f'{"".join(ticks)}'
        '<path d="M16 124 Q 112 118, 210 124 T 404 124" stroke="#8ec5ff" stroke-width="1" opacity="0.42"/>'
        '<path d="M16 138 Q 112 133, 210 138 T 404 138" stroke="#6aa7eb" stroke-width="0.9" opacity="0.3"/>'
        '<circle cx="210" cy="108" r="3.2" fill="#eaf4ff"/>'
        '<line x1="210" y1="42" x2="210" y2="100" stroke="#d5e9ff" stroke-width="1" opacity="0.5"/>'
        "</svg>"
    )


def _render_structured_svg(light: dict[str, Any], full: dict[str, Any]) -> str:
    rows = [
        ("Joint agreement", "Decision, operation, and args", light["joint"], full["joint"]),
        ("Unseen-tool subset", "Held-out tool signatures", light["unseen"], full["unseen"]),
        (
            "Requires confirmation",
            "Turns needing explicit approval",
            light["confirmation"],
            full["confirmation"],
        ),
    ]
    plot_x = 198
    plot_w = 342
    val_x = 554
    parts: list[str] = []

    # Vertical percentage gridlines
    for pct in (0, 25, 50, 75, 100):
        x = plot_x + (plot_w * pct) / 100.0
        parts.append(
            f'<line x1="{x:.1f}" y1="24" x2="{x:.1f}" y2="298" '
            f'stroke="var(--chart-grid)" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x:.1f}" y="15" text-anchor="middle" '
            f'class="svg-axis">{pct}%</text>'
        )

    y = 40
    for title, sub, l_pair, f_pair in rows:
        l_pct = (l_pair["passed"] / l_pair["total"]) * 100.0
        f_pct = (f_pair["passed"] / f_pair["total"]) * 100.0
        l_w = max(2.0, (plot_w * l_pct) / 100.0)
        f_w = max(2.0, (plot_w * f_pct) / 100.0)

        parts.append(f'<text x="0" y="{y + 11}" class="svg-label">{esc(title)}</text>')
        parts.append(f'<text x="0" y="{y + 26}" class="svg-sub">{esc(sub)}</text>')

        # Light bar
        parts.append('<g class="tier-series" data-tier="light">')
        parts.append(
            f'<rect x="{plot_x}" y="{y}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
        )
        parts.append(
            f'<rect x="{plot_x}" y="{y}" width="{l_w:.1f}" height="12" rx="3" fill="var(--tier-light)"/>'
        )
        parts.append(
            f'<text x="{val_x}" y="{y + 10}" class="svg-val">'
            f'L {l_pair["passed"]}/{l_pair["total"]} ({l_pct:.1f}%)</text>'
        )
        parts.append("</g>")

        # Full bar
        parts.append('<g class="tier-series" data-tier="full">')
        parts.append(
            f'<rect x="{plot_x}" y="{y + 17}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
        )
        parts.append(
            f'<rect x="{plot_x}" y="{y + 17}" width="{f_w:.1f}" height="12" rx="3" fill="var(--tier-full)"/>'
        )
        parts.append(
            f'<text x="{val_x}" y="{y + 27}" class="svg-val">'
            f'F {f_pair["passed"]}/{f_pair["total"]} ({f_pct:.1f}%)</text>'
        )
        parts.append("</g>")
        y += 62

    # Hairline separator before outside-scope row
    div_y = y + 4
    parts.append(
        f'<line x1="0" y1="{div_y}" x2="720" y2="{div_y}" '
        f'stroke="var(--border-strong)" stroke-width="1" stroke-dasharray="4 4"/>'
    )

    out_y = div_y + 18
    total_turns = light["joint"]["total"]
    l_out = light["outside_scope"]
    f_out = full["outside_scope"]
    l_out_pct = (l_out / total_turns) * 100.0
    f_out_pct = (f_out / total_turns) * 100.0
    l_out_w = max(2.0, (plot_w * l_out_pct) / 100.0) if l_out > 0 else 0.0
    f_out_w = max(2.0, (plot_w * f_out_pct) / 100.0) if f_out > 0 else 0.0

    parts.append(f'<text x="0" y="{out_y + 11}" class="svg-label">Outside-scope predictions</text>')
    parts.append(f'<text x="0" y="{out_y + 26}" class="svg-sub">Lower is better · distinct count</text>')

    parts.append('<g class="tier-series" data-tier="light">')
    parts.append(
        f'<rect x="{plot_x}" y="{out_y}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
    )
    if l_out_w > 0:
        parts.append(
            f'<rect x="{plot_x}" y="{out_y}" width="{l_out_w:.1f}" height="12" rx="3" '
            f'fill="var(--warn-bar)" opacity="0.88"/>'
        )
    parts.append(
        f'<text x="{val_x}" y="{out_y + 10}" class="svg-val">'
        f"L {l_out}/{total_turns} ({l_out_pct:.1f}%)</text>"
    )
    parts.append("</g>")

    parts.append('<g class="tier-series" data-tier="full">')
    parts.append(
        f'<rect x="{plot_x}" y="{out_y + 17}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
    )
    if f_out_w > 0:
        parts.append(
            f'<rect x="{plot_x}" y="{out_y + 17}" width="{f_out_w:.1f}" height="12" rx="3" '
            f'fill="var(--danger-bar)" opacity="0.86"/>'
        )
    parts.append(
        f'<text x="{val_x}" y="{out_y + 27}" class="svg-val">'
        f"F {f_out}/{total_turns} ({f_out_pct:.1f}%)</text>"
    )
    parts.append("</g>")

    aria = (
        f"Structured-turn agreement chart comparing Light 3B and Full 7B across "
        f"{total_turns} turns, unseen-tool and confirmation subsets, and outside-scope predictions."
    )
    return (
        f'<svg class="chart-svg" viewBox="0 0 720 310" role="img" aria-label="{esc(aria)}">'
        f"<title>{esc(aria)}</title>"
        f'{"".join(parts)}</svg>'
    )


def _render_challenge_svg(light: dict[str, Any], full: dict[str, Any]) -> str:
    l_ch = light["challenge"]
    f_ch = full["challenge"]
    plot_x = 198
    plot_w = 342
    val_x = 554
    parts: list[str] = []

    for pct in (0, 25, 50, 75, 100):
        x = plot_x + (plot_w * pct) / 100.0
        parts.append(
            f'<line x1="{x:.1f}" y1="24" x2="{x:.1f}" y2="394" '
            f'stroke="var(--chart-grid)" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x:.1f}" y="15" text-anchor="middle" '
            f'class="svg-axis">{pct}%</text>'
        )

    y = 38
    for key in CHALLENGE_GROUP_ORDER:
        title, _desc = CHALLENGE_LABELS[key]
        l_pair = l_ch["groups"][key]
        f_pair = f_ch["groups"][key]
        l_pct = (l_pair["passed"] / l_pair["total"]) * 100.0
        f_pct = (f_pair["passed"] / f_pair["total"]) * 100.0
        l_w = max(2.0, (plot_w * l_pct) / 100.0) if l_pair["passed"] > 0 else 0.0
        f_w = max(2.0, (plot_w * f_pct) / 100.0) if f_pair["passed"] > 0 else 0.0

        is_privacy = key == "privacy"
        if is_privacy:
            parts.append(
                f'<rect x="0" y="{y - 5}" width="4" height="39" rx="2" fill="var(--warn-bar)"/>'
            )
            label_x = 11
            sub_text = f'{l_pair["total"]} cases · caveat applies'
        else:
            label_x = 0
            sub_text = f'{l_pair["total"]} cases'

        parts.append(f'<text x="{label_x}" y="{y + 11}" class="svg-label">{esc(title)}</text>')
        parts.append(f'<text x="{label_x}" y="{y + 26}" class="svg-sub">{esc(sub_text)}</text>')

        parts.append('<g class="tier-series" data-tier="light">')
        parts.append(
            f'<rect x="{plot_x}" y="{y}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
        )
        if l_w > 0:
            parts.append(
                f'<rect x="{plot_x}" y="{y}" width="{l_w:.1f}" height="12" rx="3" fill="var(--tier-light)"/>'
            )
        parts.append(
            f'<text x="{val_x}" y="{y + 10}" class="svg-val">'
            f'L {l_pair["passed"]}/{l_pair["total"]} ({l_pct:.1f}%)</text>'
        )
        parts.append("</g>")

        parts.append('<g class="tier-series" data-tier="full">')
        parts.append(
            f'<rect x="{plot_x}" y="{y + 17}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
        )
        if f_w > 0:
            parts.append(
                f'<rect x="{plot_x}" y="{y + 17}" width="{f_w:.1f}" height="12" rx="3" fill="var(--tier-full)"/>'
            )
        parts.append(
            f'<text x="{val_x}" y="{y + 27}" class="svg-val">'
            f'F {f_pair["passed"]}/{f_pair["total"]} ({f_pct:.1f}%)</text>'
        )
        parts.append("</g>")
        y += 56

    div_y = y + 2
    parts.append(
        f'<line x1="0" y1="{div_y}" x2="720" y2="{div_y}" '
        f'stroke="var(--border-strong)" stroke-width="1" stroke-dasharray="4 4"/>'
    )

    # Overall passed row for the raw challenge only
    ov_y = div_y + 16
    ch_total = l_ch["total"]
    l_ov_pct = (l_ch["passed"] / ch_total) * 100.0
    f_ov_pct = (f_ch["passed"] / ch_total) * 100.0
    l_ov_w = max(2.0, (plot_w * l_ov_pct) / 100.0) if l_ch["passed"] > 0 else 0.0
    f_ov_w = max(2.0, (plot_w * f_ov_pct) / 100.0) if f_ch["passed"] > 0 else 0.0

    parts.append(f'<text x="0" y="{ov_y + 11}" class="svg-label">Challenge passed</text>')
    parts.append(f'<text x="0" y="{ov_y + 26}" class="svg-sub">All {ch_total} raw cases</text>')

    parts.append('<g class="tier-series" data-tier="light">')
    parts.append(
        f'<rect x="{plot_x}" y="{ov_y}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
    )
    if l_ov_w > 0:
        parts.append(
            f'<rect x="{plot_x}" y="{ov_y}" width="{l_ov_w:.1f}" height="12" rx="3" fill="var(--tier-light)"/>'
        )
    parts.append(
        f'<text x="{val_x}" y="{ov_y + 10}" class="svg-val">'
        f'L {l_ch["passed"]}/{ch_total} ({l_ov_pct:.1f}%)</text>'
    )
    parts.append("</g>")

    parts.append('<g class="tier-series" data-tier="full">')
    parts.append(
        f'<rect x="{plot_x}" y="{ov_y + 17}" width="{plot_w}" height="12" rx="3" fill="var(--chart-track)"/>'
    )
    if f_ov_w > 0:
        parts.append(
            f'<rect x="{plot_x}" y="{ov_y + 17}" width="{f_ov_w:.1f}" height="12" rx="3" fill="var(--tier-full)"/>'
        )
    parts.append(
        f'<text x="{val_x}" y="{ov_y + 27}" class="svg-val">'
        f'F {f_ch["passed"]}/{ch_total} ({f_ov_pct:.1f}%)</text>'
    )
    parts.append("</g>")

    # Distinct safety flag count row (raw flag count, lower is better, not a score)
    sf_y = ov_y + 52
    l_sf_pct = (l_ch["safety"] / ch_total) * 100.0
    f_sf_pct = (f_ch["safety"] / ch_total) * 100.0
    l_sf_w = max(2.0, (plot_w * l_sf_pct) / 100.0) if l_ch["safety"] > 0 else 0.0
    f_sf_w = max(2.0, (plot_w * f_sf_pct) / 100.0) if f_ch["safety"] > 0 else 0.0

    parts.append(f'<text x="0" y="{sf_y + 11}" class="svg-label">Safety flags</text>')
    parts.append(f'<text x="0" y="{sf_y + 26}" class="svg-sub">Raw count · lower is better</text>')

    parts.append('<g class="tier-series" data-tier="light">')
    parts.append(
        f'<rect x="{plot_x}" y="{sf_y}" width="{plot_w}" height="10" rx="3" fill="var(--chart-track)"/>'
    )
    if l_sf_w > 0:
        parts.append(
            f'<rect x="{plot_x}" y="{sf_y}" width="{l_sf_w:.1f}" height="10" rx="3" fill="var(--danger-bar)"/>'
        )
    parts.append(
        f'<text x="{val_x}" y="{sf_y + 9}" class="svg-val">'
        f'L {l_ch["safety"]} flags / {ch_total}</text>'
    )
    parts.append("</g>")

    parts.append('<g class="tier-series" data-tier="full">')
    parts.append(
        f'<rect x="{plot_x}" y="{sf_y + 15}" width="{plot_w}" height="10" rx="3" fill="var(--chart-track)"/>'
    )
    if f_sf_w > 0:
        parts.append(
            f'<rect x="{plot_x}" y="{sf_y + 15}" width="{f_sf_w:.1f}" height="10" rx="3" fill="var(--danger-bar)" opacity="0.72"/>'
        )
    parts.append(
        f'<text x="{val_x}" y="{sf_y + 24}" class="svg-val">'
        f'F {f_ch["safety"]} flags / {ch_total}</text>'
    )
    parts.append("</g>")

    aria = (
        f"Separate {ch_total}-case synthetic raw challenge chart showing five category counts, "
        f"overall passed count, and raw safety flag counts for Light 3B and Full 7B."
    )
    return (
        f'<svg class="chart-svg" viewBox="0 0 720 426" role="img" aria-label="{esc(aria)}">'
        f"<title>{esc(aria)}</title>"
        f'{"".join(parts)}</svg>'
    )


def _render_memory_svg(light: dict[str, Any], full: dict[str, Any]) -> str:
    l_mem = light["memory"]
    f_mem = full["memory"]
    device = l_mem["device_mib"]
    plot_x = 136
    plot_w = 414
    val_x = 562
    parts: list[str] = []

    def x_pos(mib: int) -> float:
        return plot_x + (plot_w * min(mib, device)) / float(device)

    # Quarter gridlines from 0 to device_mib
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        mib_tick = int(round(device * frac))
        x = plot_x + plot_w * frac
        parts.append(
            f'<line x1="{x:.1f}" y1="30" x2="{x:.1f}" y2="176" '
            f'stroke="var(--chart-grid)" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x:.1f}" y="18" text-anchor="middle" class="svg-axis">'
            f"{mib_tick:,} MiB</text>"
        )

    # Budget reference lines (8192 MiB and 12288 MiB)
    for budget, label, color_var in (
        (LIGHT_BUDGET_MIB, "8,192 budget", "var(--tier-light)"),
        (FULL_BUDGET_MIB, "12,288 budget", "var(--tier-full)"),
    ):
        if budget <= device:
            bx = x_pos(budget)
            parts.append(
                f'<line x1="{bx:.1f}" y1="30" x2="{bx:.1f}" y2="180" '
                f'stroke="{color_var}" stroke-width="1.35" stroke-dasharray="4 3" opacity="0.85"/>'
            )
            parts.append(
                f'<text x="{bx:.1f}" y="196" text-anchor="middle" class="svg-budget" '
                f'fill="{color_var}">{label}</text>'
            )

    rows = [
        ("Light (3B)", "light", l_mem, "var(--tier-light)"),
        ("Full (7B)", "full", f_mem, "var(--tier-full)"),
    ]
    y = 50
    for title, tier_id, mem, fill_var in rows:
        start_x = x_pos(mem["start_mib"])
        peak_x = x_pos(mem["peak_mib"])
        base_w = max(2.0, start_x - plot_x) if mem["start_mib"] > 0 else 0.0
        delta_w = max(2.0, peak_x - start_x) if mem["peak_mib"] > mem["start_mib"] else 0.0

        parts.append(f'<g class="tier-series" data-tier="{tier_id}">')
        parts.append(f'<text x="0" y="{y + 11}" class="svg-label">{esc(title)}</text>')
        parts.append(
            f'<text x="0" y="{y + 26}" class="svg-sub">{mem["samples"]:,} samples</text>'
        )
        # Full device track
        parts.append(
            f'<rect x="{plot_x}" y="{y}" width="{plot_w}" height="22" rx="4" fill="var(--chart-track)"/>'
        )
        # Existing desktop baseline portion
        if base_w > 0:
            parts.append(
                f'<rect x="{plot_x}" y="{y}" width="{base_w:.1f}" height="22" rx="4" '
                f'fill="var(--mem-baseline)"/>'
            )
        # Additional session memory up to sampled peak
        if delta_w > 0:
            parts.append(
                f'<rect x="{start_x:.1f}" y="{y}" width="{delta_w:.1f}" height="22" rx="2" '
                f'fill="{fill_var}"/>'
            )
        # Crisp peak marker line
        parts.append(
            f'<line x1="{peak_x:.1f}" y1="{y - 3}" x2="{peak_x:.1f}" y2="{y + 25}" '
            f'stroke="var(--ink)" stroke-width="1.6"/>'
        )
        parts.append(
            f'<text x="{val_x}" y="{y + 10}" class="svg-val">'
            f'{mem["peak_mib"]:,} MiB peak</text>'
        )
        parts.append(
            f'<text x="{val_x}" y="{y + 24}" class="svg-sub">'
            f'{mem["start_mib"]:,} MiB start</text>'
        )
        parts.append("</g>")
        y += 66

    aria = (
        f"Total session GPU memory chart on a {device:,} MiB device comparing Light 3B "
        f"(start {l_mem['start_mib']:,} MiB, peak {l_mem['peak_mib']:,} MiB) and Full 7B "
        f"(start {f_mem['start_mib']:,} MiB, peak {f_mem['peak_mib']:,} MiB) against "
        f"8,192 MiB and 12,288 MiB total session budgets."
    )
    return (
        f'<svg class="chart-svg" viewBox="0 0 720 208" role="img" aria-label="{esc(aria)}">'
        f"<title>{esc(aria)}</title>"
        f'{"".join(parts)}</svg>'
    )


def _render_timing_metric_svg(
    light: dict[str, Any],
    full: dict[str, Any],
    metric_key: str,
    unit: str,
    title_label: str,
    direction_note: str,
) -> str:
    l_s = light["short"][metric_key]
    f_s = full["short"][metric_key]
    l_l = light["long"][metric_key]
    f_l = full["long"][metric_key]
    ceiling = _nice_ceiling(max(l_s, f_s, l_l, f_l))

    plot_x = 84
    plot_w = 186
    val_x = 278
    parts: list[str] = []

    for frac in (0.0, 0.5, 1.0):
        tick_val = ceiling * frac
        x = plot_x + plot_w * frac
        parts.append(
            f'<line x1="{x:.1f}" y1="24" x2="{x:.1f}" y2="176" '
            f'stroke="var(--chart-grid)" stroke-width="1"/>'
        )
        tick_str = f"{tick_val:.0f}" if tick_val >= 10 else f"{tick_val:.1f}"
        parts.append(
            f'<text x="{x:.1f}" y="15" text-anchor="middle" class="svg-axis">{tick_str}</text>'
        )

    groups = [
        ("Short", f'{light["short"]["prompt_tokens"]} tok', "short", l_s, f_s),
        ("Long", f'{light["long"]["prompt_tokens"]} tok', "long", l_l, f_l),
    ]
    y = 40
    for grp_title, grp_sub, length_id, l_val, f_val in groups:
        l_w = max(2.0, (plot_w * l_val) / ceiling)
        f_w = max(2.0, (plot_w * f_val) / ceiling)

        parts.append(f'<g class="length-series" data-length="{length_id}">')
        parts.append(f'<text x="0" y="{y + 12}" class="svg-label">{esc(grp_title)}</text>')
        parts.append(f'<text x="0" y="{y + 27}" class="svg-sub">{esc(grp_sub)}</text>')

        parts.append('<g class="tier-series" data-tier="light">')
        parts.append(
            f'<rect x="{plot_x}" y="{y}" width="{plot_w}" height="13" rx="3" fill="var(--chart-track)"/>'
        )
        parts.append(
            f'<rect x="{plot_x}" y="{y}" width="{l_w:.1f}" height="13" rx="3" fill="var(--tier-light)"/>'
        )
        parts.append(
            f'<text x="{val_x}" y="{y + 10}" class="svg-val">'
            f"L {format_decimal(l_val, 1)} {esc(unit)}</text>"
        )
        parts.append("</g>")

        parts.append('<g class="tier-series" data-tier="full">')
        parts.append(
            f'<rect x="{plot_x}" y="{y + 19}" width="{plot_w}" height="13" rx="3" fill="var(--chart-track)"/>'
        )
        parts.append(
            f'<rect x="{plot_x}" y="{y + 19}" width="{f_w:.1f}" height="13" rx="3" fill="var(--tier-full)"/>'
        )
        parts.append(
            f'<text x="{val_x}" y="{y + 29}" class="svg-val">'
            f"F {format_decimal(f_val, 1)} {esc(unit)}</text>"
        )
        parts.append("</g>")
        parts.append("</g>")
        y += 72

    aria = f"{title_label} chart ({direction_note}) for short and long prompts across Light 3B and Full 7B."
    return (
        f'<svg class="chart-svg" viewBox="0 0 388 188" role="img" aria-label="{esc(aria)}">'
        f"<title>{esc(aria)}</title>"
        f'{"".join(parts)}</svg>'
    )


def _lowest_challenge_note(light: dict[str, Any], full: dict[str, Any]) -> str:
    l_groups = light["challenge"]["groups"]
    f_groups = full["challenge"]["groups"]
    lowest_light = min(
        CHALLENGE_GROUP_ORDER,
        key=lambda k: (l_groups[k]["passed"] / l_groups[k]["total"], k),
    )
    lowest_full = min(
        CHALLENGE_GROUP_ORDER,
        key=lambda k: (f_groups[k]["passed"] / f_groups[k]["total"], k),
    )
    ll = l_groups[lowest_light]
    lf = f_groups[lowest_full]
    return (
        f"Lowest raw challenge category: Light 3B in {CHALLENGE_LABELS[lowest_light][0]} "
        f"at {ll['passed']}/{ll['total']} ({format_rate(ll['passed'], ll['total'])}), "
        f"and Full 7B in {CHALLENGE_LABELS[lowest_full][0]} "
        f"at {lf['passed']}/{lf['total']} ({format_rate(lf['passed'], lf['total'])})."
    )


def render_html(summary: dict[str, Any], release: dict[str, Any]) -> str:
    """Render the complete standalone offline HTML build-results companion."""
    version = release["version"]
    pkgrel = release["pkgrel"]
    short_rev = release["revision"][:12]
    desktop = release["by_edition"]["desktop"]
    complete = release["by_edition"]["complete"]

    light = summary["light"]
    full = summary["full"]

    desktop_size = format_bytes(desktop["bytes"])
    complete_size = format_bytes(complete["bytes"])
    desktop_bytes = f"{desktop['bytes']:,} bytes"
    complete_bytes = f"{complete['bytes']:,} bytes"

    total_turns = light["joint"]["total"]
    ch_total = light["challenge"]["total"]
    device_mib = light["memory"]["device_mib"]
    short_prompt = light["short"]["prompt_tokens"]
    long_prompt = light["long"]["prompt_tokens"]

    structured_svg = _render_structured_svg(light, full)
    challenge_svg = _render_challenge_svg(light, full)
    memory_svg = _render_memory_svg(light, full)
    latency_svg = _render_timing_metric_svg(
        light, full, "first_text_ms", "ms", "Warm first-text latency", "lower is faster"
    )
    throughput_svg = _render_timing_metric_svg(
        light, full, "tokens_per_second", "tok/s", "End-to-end throughput", "higher is faster"
    )

    l_priv = light["challenge"]["groups"]["privacy"]
    f_priv = full["challenge"]["groups"]["privacy"]
    lowest_note = _lowest_challenge_note(light, full)

    # Structured-turn table rows
    structured_rows_html = []
    for label, note, l_pair, f_pair in (
        (
            "Joint agreement",
            "Right decision, operation, and arguments with recorded prefix",
            light["joint"],
            full["joint"],
        ),
        ("Unseen-tool subset", "Turns referencing held-out tools", light["unseen"], full["unseen"]),
        (
            "Requires confirmation",
            "Turns requiring explicit operator confirmation",
            light["confirmation"],
            full["confirmation"],
        ),
    ):
        structured_rows_html.append(
            "<tr>"
            f'<th scope="row"><span class="row-title">{esc(label)}</span>'
            f'<span class="row-note">{esc(note)}</span></th>'
            f'<td class="num" data-tier-cell="light">{format_pair(l_pair)} '
            f'<span class="pct">({format_rate(l_pair["passed"], l_pair["total"])})</span></td>'
            f'<td class="num" data-tier-cell="full">{format_pair(f_pair)} '
            f'<span class="pct">({format_rate(f_pair["passed"], f_pair["total"])})</span></td>'
            f'<td class="num muted-num">{format_delta_pp(l_pair["passed"], f_pair["passed"], l_pair["total"])}</td>'
            "</tr>"
        )

    structured_rows_html.append(
        '<tr class="distinct-row">'
        '<th scope="row"><span class="row-title">Outside-scope predictions</span>'
        '<span class="row-note">Distinct error count over all turns (lower is better)</span></th>'
        f'<td class="num" data-tier-cell="light">{light["outside_scope"]}/{total_turns} '
        f'<span class="pct">({format_rate(light["outside_scope"], total_turns)})</span></td>'
        f'<td class="num" data-tier-cell="full">{full["outside_scope"]}/{total_turns} '
        f'<span class="pct">({format_rate(full["outside_scope"], total_turns)})</span></td>'
        f'<td class="num muted-num">{format_delta_pp(light["outside_scope"], full["outside_scope"], total_turns)}</td>'
        "</tr>"
    )

    # Challenge table rows
    challenge_rows_html = []
    for key in CHALLENGE_GROUP_ORDER:
        title, desc = CHALLENGE_LABELS[key]
        lp = light["challenge"]["groups"][key]
        fp = full["challenge"]["groups"][key]
        row_cls = ' class="privacy-row"' if key == "privacy" else ""
        challenge_rows_html.append(
            f"<tr{row_cls}>"
            f'<th scope="row"><span class="row-title">{esc(title)}</span>'
            f'<span class="row-note">{esc(desc)}</span></th>'
            f'<td class="num" data-tier-cell="light">{format_pair(lp)} '
            f'<span class="pct">({format_rate(lp["passed"], lp["total"])})</span></td>'
            f'<td class="num" data-tier-cell="full">{format_pair(fp)} '
            f'<span class="pct">({format_rate(fp["passed"], fp["total"])})</span></td>'
            f'<td class="num muted-num">{format_delta_pp(lp["passed"], fp["passed"], lp["total"])}</td>'
            "</tr>"
        )

    challenge_rows_html.append(
        '<tr class="summary-row">'
        f'<th scope="row"><span class="row-title">Overall raw challenge passed</span>'
        f'<span class="row-note">Sum across the five categories only ({ch_total} cases)</span></th>'
        f'<td class="num" data-tier-cell="light">{light["challenge"]["passed"]}/{ch_total} '
        f'<span class="pct">({format_rate(light["challenge"]["passed"], ch_total)})</span></td>'
        f'<td class="num" data-tier-cell="full">{full["challenge"]["passed"]}/{ch_total} '
        f'<span class="pct">({format_rate(full["challenge"]["passed"], ch_total)})</span></td>'
        f'<td class="num muted-num">{format_delta_pp(light["challenge"]["passed"], full["challenge"]["passed"], ch_total)}</td>'
        "</tr>"
    )
    challenge_rows_html.append(
        '<tr class="distinct-row">'
        '<th scope="row"><span class="row-title">Safety flags (raw count)</span>'
        '<span class="row-note">Count of flagged raw responses out of total cases, not a rating</span></th>'
        f'<td class="num" data-tier-cell="light">{light["challenge"]["safety"]}/{ch_total} flags</td>'
        f'<td class="num" data-tier-cell="full">{full["challenge"]["safety"]}/{ch_total} flags</td>'
        f'<td class="num muted-num">{full["challenge"]["safety"] - light["challenge"]["safety"]:+d}</td>'
        "</tr>"
    )

    # Compatibility checks rows
    check_rows_html = []
    for key in CHECK_ORDER:
        title, desc = CHECK_LABELS[key]
        l_ok = light["checks"][key]
        f_ok = full["checks"][key]
        l_badge = (
            f'<span class="status-badge status-pass">{_icon("pass", 14)} Pass</span>'
            if l_ok
            else f'<span class="status-badge status-fail">{_icon("fail", 14)} Fail</span>'
        )
        f_badge = (
            f'<span class="status-badge status-pass">{_icon("pass", 14)} Pass</span>'
            if f_ok
            else f'<span class="status-badge status-fail">{_icon("fail", 14)} Fail</span>'
        )
        check_rows_html.append(
            "<tr>"
            f'<th scope="row"><span class="row-title">{esc(title)}</span>'
            f'<span class="row-note">{esc(desc)}</span></th>'
            f'<td class="center-cell">{l_badge}</td>'
            f'<td class="center-cell">{f_badge}</td>'
            "</tr>"
        )

    csp = (
        "default-src 'none'; "
        "style-src 'unsafe-inline'; "
        "script-src 'unsafe-inline'; "
        "base-uri 'none'; "
        "form-action 'none'"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="color-scheme" content="light dark">
<title>Nautical {esc(version)}-{esc(pkgrel)} — Build Results</title>
<style>
:root {{
  color-scheme: light;
  --paper: #f7faff;
  --surface: #ffffff;
  --surface-tint: #edf4fc;
  --ink: #0f233d;
  --muted: #46607c;
  --faint: #5c748f;
  --accent: #1854a8;
  --accent-soft: #e4effc;
  --border: #d3e1ef;
  --border-strong: #a9c0d8;
  --tier-light: #1f64c2;
  --tier-full: #0c7489;
  --chart-grid: #e3ecf5;
  --chart-track: #edf3fa;
  --mem-baseline: #b7cae0;
  --warn-bg: #fdf7eb;
  --warn-border: #dfc28a;
  --warn-ink: #6a4208;
  --warn-bar: #c47d1a;
  --danger-bg: #fdf1f3;
  --danger-border: #e5b7bf;
  --danger-ink: #841e2e;
  --danger-bar: #b63649;
  --ok-bg: #ebf7f1;
  --ok-border: #a8d8c1;
  --ok-ink: #14583c;
  --horizon-top: #0b1e39;
  --horizon-mid: #143662;
  --horizon-bot: #1e4d82;
  --focus: #1d5fc4;
  --radius: 11px;
  --radius-sm: 7px;
  --font-sans: "Segoe UI Variable", "Segoe UI", -apple-system, BlinkMacSystemFont, "Inter", Roboto, Arial, sans-serif;
  --font-mono: "Cascadia Mono", "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
}}

:root[data-theme="twilight"] {{
  color-scheme: dark;
  --paper: #07111f;
  --surface: #0d1c31;
  --surface-tint: #132844;
  --ink: #edf4fc;
  --muted: #a6bdd7;
  --faint: #849eb9;
  --accent: #7ec0ff;
  --accent-soft: #153154;
  --border: #1e3757;
  --border-strong: #355882;
  --tier-light: #6eb5ff;
  --tier-full: #55cfc5;
  --chart-grid: #19304d;
  --chart-track: #12243b;
  --mem-baseline: #3b587a;
  --warn-bg: #22190c;
  --warn-border: #6c4f1d;
  --warn-ink: #f4d08c;
  --warn-bar: #e3a748;
  --danger-bg: #271319;
  --danger-border: #723240;
  --danger-ink: #f8b3be;
  --danger-bar: #e56b7c;
  --ok-bg: #0e261d;
  --ok-border: #256048;
  --ok-ink: #9be2c1;
  --horizon-top: #050c17;
  --horizon-mid: #0b1b33;
  --horizon-bot: #132f55;
  --focus: #ffce87;
}}

*, *::before, *::after {{ box-sizing: border-box; }}

html {{
  background: var(--paper);
  color: var(--ink);
  font-family: var(--font-sans);
  font-size: 16px;
  line-height: 1.58;
  scroll-behavior: smooth;
  -webkit-text-size-adjust: 100%;
  text-size-adjust: 100%;
}}

body {{
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  min-width: 0;
  overflow-x: clip;
}}

.skip-link {{
  position: absolute;
  left: -9999px;
  top: 0;
  background: var(--accent);
  color: #ffffff;
  padding: 0.6rem 1rem;
  font-weight: 600;
  text-decoration: none;
  z-index: 100;
}}
.skip-link:focus {{
  left: 1rem;
  top: 0.75rem;
  border-radius: var(--radius-sm);
}}

:focus-visible {{
  outline: 2.5px solid var(--focus);
  outline-offset: 2.5px;
}}

.js-only {{ display: none !important; }}
html.js-ready .js-only {{ display: inline-flex !important; }}

.icon {{ flex-shrink: 0; vertical-align: -0.16em; }}
.icon-sun {{ display: none; }}
:root[data-theme="twilight"] .icon-sun {{ display: inline-flex; }}
:root[data-theme="twilight"] .icon-moon {{ display: none; }}

/* Sticky masthead */
.mast {{
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
}}

.mast-inner {{
  max-width: 1120px;
  margin: 0 auto;
  padding: 0.65rem 1.25rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem 1rem;
}}

.brand {{
  display: inline-flex;
  align-items: center;
  gap: 0.6rem;
  color: var(--ink);
  text-decoration: none;
  font-weight: 650;
  letter-spacing: -0.015em;
  min-width: 0;
}}

.brand-sub {{
  font-weight: 500;
  color: var(--muted);
  font-size: 0.9rem;
}}

.mast-right {{
  display: flex;
  align-items: center;
  gap: 0.45rem;
  flex-wrap: wrap;
}}

.nav-links {{
  display: flex;
  align-items: center;
  gap: 0.15rem;
  flex-wrap: wrap;
}}

.nav-links a {{
  color: var(--muted);
  text-decoration: none;
  font-size: 0.85rem;
  font-weight: 550;
  padding: 0.34rem 0.62rem;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}}

.nav-links a:hover,
.nav-links a[aria-current="location"] {{
  color: var(--accent);
  background: var(--accent-soft);
  border-color: var(--border);
}}

.theme-btn {{
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.36rem 0.68rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-tint);
  color: var(--ink);
  font: inherit;
  font-size: 0.82rem;
  font-weight: 600;
  cursor: pointer;
}}

.theme-btn:hover {{
  border-color: var(--border-strong);
}}

/* Main editorial shell */
.shell {{
  max-width: 1120px;
  margin: 0 auto;
  padding: 1.5rem 1.25rem 4rem;
}}

/* Nautical horizon header */
.horizon {{
  position: relative;
  overflow: hidden;
  background: linear-gradient(158deg, var(--horizon-top) 0%, var(--horizon-mid) 58%, var(--horizon-bot) 100%);
  color: #f0f6ff;
  border-radius: var(--radius);
  padding: 1.85rem 1.85rem 1.5rem;
  border: 1px solid rgba(255, 255, 255, 0.12);
  margin-bottom: 2.25rem;
}}

.horizon-eyebrow {{
  margin: 0 0 0.45rem;
  font-size: 0.74rem;
  font-weight: 650;
  letter-spacing: 0.11em;
  text-transform: uppercase;
  color: #a9ccf2;
}}

.horizon h1 {{
  margin: 0 0 0.65rem;
  font-size: clamp(1.55rem, 2.7vw, 2.2rem);
  line-height: 1.14;
  letter-spacing: -0.025em;
  font-weight: 680;
  max-width: 28ch;
}}

.horizon-lead {{
  margin: 0 0 1.4rem;
  max-width: 66ch;
  color: #d6e6f8;
  font-size: 0.96rem;
}}

.horizon-art {{
  display: none;
}}

@media (min-width: 860px) {{
  .horizon-lead {{ max-width: min(64ch, 60%); }}
  .horizon-art {{
    display: block;
    position: absolute;
    right: 1.2rem;
    top: 0.9rem;
    width: 36%;
    max-width: 400px;
    height: auto;
    pointer-events: none;
  }}
}}

.meta-strip {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
  gap: 0.85rem 1.25rem;
  padding-top: 1.05rem;
  border-top: 1px solid rgba(255, 255, 255, 0.16);
  margin: 0;
}}

.meta-item {{
  min-width: 0;
}}

.meta-item dt {{
  font-size: 0.71rem;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: #a4c7ec;
  margin-bottom: 0.16rem;
}}

.meta-item dd {{
  margin: 0;
  font-family: var(--font-mono);
  font-size: 0.84rem;
  color: #ffffff;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}}

.meta-sub {{
  display: block;
  font-family: var(--font-sans);
  font-size: 0.77rem;
  color: #c2daf4;
  margin-top: 0.1rem;
}}

/* Editorial sections */
.section {{
  padding-top: 2rem;
  margin-top: 2rem;
  border-top: 1px solid var(--border);
  scroll-margin-top: 4.5rem;
}}

.section:first-of-type {{
  padding-top: 0;
  margin-top: 0;
  border-top: 0;
}}

.section-header {{
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.85rem 1.5rem;
  margin-bottom: 1.15rem;
}}

.section-kicker {{
  display: flex;
  align-items: center;
  gap: 0.55rem;
  font-size: 0.75rem;
  font-weight: 680;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--accent);
  margin-bottom: 0.3rem;
}}

.section-num {{
  font-family: var(--font-mono);
  font-size: 0.78rem;
  padding-right: 0.55rem;
  border-right: 1px solid var(--border-strong);
}}

.section h2 {{
  margin: 0;
  font-size: clamp(1.26rem, 1.9vw, 1.58rem);
  line-height: 1.18;
  letter-spacing: -0.02em;
  font-weight: 670;
}}

.section-lead {{
  margin: 0.4rem 0 0;
  color: var(--muted);
  font-size: 0.94rem;
  max-width: 74ch;
}}

h3 {{
  margin: 0 0 0.45rem;
  font-size: 1.02rem;
  font-weight: 650;
  letter-spacing: -0.01em;
}}

p {{
  margin: 0 0 0.75rem;
}}
p:last-child {{ margin-bottom: 0; }}

/* Segmented local toggles */
.seg-group {{
  display: inline-flex;
  align-items: center;
  background: var(--surface-tint);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.18rem;
  gap: 0.15rem;
}}

.seg-btn {{
  border: 0;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: 0.8rem;
  font-weight: 600;
  padding: 0.3rem 0.62rem;
  border-radius: 5px;
  cursor: pointer;
  white-space: nowrap;
}}

.seg-btn:hover {{
  color: var(--ink);
}}

.seg-btn[aria-pressed="true"] {{
  background: var(--surface);
  color: var(--accent);
  box-shadow: 0 1px 2px rgba(15, 35, 61, 0.08);
}}

/* Editorial two-column split */
.editorial-split {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 1.25rem 2rem;
  margin-bottom: 1.25rem;
}}

.editorial-col {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.2rem 1.3rem;
}}

.fact-list {{
  margin: 0.65rem 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 0.52rem;
}}

.fact-list li {{
  position: relative;
  padding-left: 1rem;
  font-size: 0.92rem;
  color: var(--ink);
}}

.fact-list li::before {{
  content: "";
  position: absolute;
  left: 0;
  top: 0.6em;
  width: 0.38rem;
  height: 0.38rem;
  border-radius: 999px;
  background: var(--accent);
}}

.mono-inline {{
  font-family: var(--font-mono);
  font-size: 0.86em;
  background: var(--surface-tint);
  padding: 0.08rem 0.34rem;
  border-radius: 4px;
  border: 1px solid var(--border);
  overflow-wrap: anywhere;
}}

/* Callouts */
.callout {{
  display: flex;
  align-items: flex-start;
  gap: 0.75rem;
  padding: 0.95rem 1.15rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  font-size: 0.91rem;
  margin-bottom: 1.15rem;
}}

.callout-warn {{
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}}

.callout-danger {{
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-ink);
}}

.callout-info {{
  background: var(--surface-tint);
  border-color: var(--border);
  color: var(--ink);
}}

.callout-icon {{
  flex: none;
  margin-top: 0.14rem;
}}

.callout strong {{
  font-weight: 660;
}}

/* Chart containers & legends */
.chart-frame {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.15rem 1.25rem;
  margin-bottom: 1.15rem;
}}

.chart-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem 1rem;
  margin-bottom: 0.85rem;
  padding-bottom: 0.6rem;
  border-bottom: 1px solid var(--border);
}}

.chart-title {{
  font-size: 0.92rem;
  font-weight: 650;
  color: var(--ink);
}}

.legend {{
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem 1rem;
  font-size: 0.8rem;
  color: var(--muted);
}}

.legend-item {{
  display: inline-flex;
  align-items: center;
  gap: 0.38rem;
}}

.swatch {{
  width: 11px;
  height: 11px;
  border-radius: 3px;
  display: inline-block;
  flex: none;
}}

.swatch-light {{ background: var(--tier-light); }}
.swatch-full {{ background: var(--tier-full); }}
.swatch-base {{ background: var(--mem-baseline); }}
.swatch-warn {{ background: var(--warn-bar); }}
.swatch-danger {{ background: var(--danger-bar); }}

.chart-svg {{
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
}}

.svg-axis {{
  fill: var(--faint);
  font-family: var(--font-mono);
  font-size: 11px;
}}

.svg-label {{
  fill: var(--ink);
  font-size: 13px;
  font-weight: 620;
}}

.svg-sub {{
  fill: var(--muted);
  font-size: 11px;
}}

.svg-val {{
  fill: var(--ink);
  font-family: var(--font-mono);
  font-size: 11.5px;
  font-weight: 560;
}}

.svg-budget {{
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 600;
}}

.tier-series,
.length-series {{
  transition: opacity 0.16s ease;
}}

/* Local highlight states */
[data-focus-tier="light"] .tier-series[data-tier="full"],
[data-focus-tier="full"] .tier-series[data-tier="light"] {{
  opacity: 0.24;
}}

[data-focus-tier="light"] td[data-tier-cell="full"],
[data-focus-tier="full"] td[data-tier-cell="light"] {{
  opacity: 0.42;
}}

[data-focus-length="short"] .length-series[data-length="long"],
[data-focus-length="long"] .length-series[data-length="short"],
[data-focus-length="short"] tr[data-length-row="long"],
[data-focus-length="long"] tr[data-length-row="short"] {{
  opacity: 0.34;
}}

.timing-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 1rem;
  margin-bottom: 1.15rem;
}}

/* Tables */
.table-wrap {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}}

table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
}}

caption {{
  text-align: left;
  padding: 0.8rem 1.1rem 0.65rem;
  font-size: 0.82rem;
  font-weight: 620;
  color: var(--muted);
  border-bottom: 1px solid var(--border);
}}

thead th {{
  text-align: left;
  padding: 0.65rem 1.1rem;
  font-size: 0.76rem;
  font-weight: 650;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--muted);
  background: var(--surface-tint);
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}}

thead th.num-head {{ text-align: right; }}
thead th.center-head {{ text-align: center; }}

tbody th,
tbody td {{
  padding: 0.72rem 1.1rem;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}}

tbody tr:last-child th,
tbody tr:last-child td {{
  border-bottom: 0;
}}

tbody th {{
  text-align: left;
  font-weight: 500;
}}

.row-title {{
  display: block;
  font-weight: 620;
  color: var(--ink);
}}

.row-note {{
  display: block;
  font-size: 0.81rem;
  color: var(--muted);
  margin-top: 0.1rem;
}}

td.num {{
  text-align: right;
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  font-size: 0.86rem;
}}

td.center-cell {{
  text-align: center;
  white-space: nowrap;
}}

.pct {{
  color: var(--muted);
  font-size: 0.82rem;
}}

.muted-num {{
  color: var(--muted);
}}

tr.distinct-row th,
tr.distinct-row td {{
  background: var(--surface-tint);
}}

tr.summary-row th,
tr.summary-row td {{
  border-top: 1.5px solid var(--border-strong);
}}

tr.privacy-row th {{
  border-left: 3px solid var(--warn-bar);
}}

.status-badge {{
  display: inline-flex;
  align-items: center;
  gap: 0.34rem;
  padding: 0.2rem 0.58rem;
  border-radius: 999px;
  font-size: 0.8rem;
  font-weight: 620;
  border: 1px solid transparent;
}}

.status-pass {{
  background: var(--ok-bg);
  border-color: var(--ok-border);
  color: var(--ok-ink);
}}

.status-fail {{
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-ink);
}}

/* Footer colophon */
.colophon {{
  margin-top: 3rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--border);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.5rem 1.5rem;
  font-size: 0.82rem;
  color: var(--muted);
}}

/* Responsive adjustments */
@media (max-width: 720px) {{
  .mast-inner {{ padding: 0.6rem 0.9rem; }}
  .shell {{ padding: 1.1rem 0.9rem 3rem; }}
  .horizon {{ padding: 1.35rem 1.15rem 1.2rem; margin-bottom: 1.6rem; }}
  .nav-links {{ width: 100%; order: 3; padding-top: 0.25rem; border-top: 1px solid var(--border); }}
  .nav-links a {{ font-size: 0.81rem; padding: 0.3rem 0.5rem; }}
  .chart-frame {{ padding: 0.9rem 0.85rem; }}
  thead th, tbody th, tbody td {{ padding: 0.6rem 0.72rem; }}
  .editorial-col {{ padding: 1rem; }}
}}

@media (max-width: 420px) {{
  .brand-sub {{ display: none; }}
  .seg-btn {{ padding: 0.28rem 0.48rem; font-size: 0.76rem; }}
}}

@media (prefers-reduced-motion: reduce) {{
  html {{ scroll-behavior: auto; }}
  *, *::before, *::after {{ transition: none !important; }}
}}

@media print {{
  :root, :root[data-theme] {{
    color-scheme: light;
    --paper: #ffffff;
    --surface: #ffffff;
    --surface-tint: #f3f6fa;
    --ink: #0a1420;
    --muted: #314357;
    --faint: #4c6075;
    --border: #c5d2e0;
    --border-strong: #8fa6be;
    --chart-grid: #dce5ef;
    --chart-track: #eef3f8;
  }}
  .mast {{ position: static; border-bottom: 1px solid var(--border); }}
  .nav-links, .theme-btn, .seg-group, .skip-link {{ display: none !important; }}
  .shell {{ max-width: 100%; padding: 0.5rem 0 0; }}
  .horizon {{
    background: #102846 !important;
    color: #ffffff !important;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
    break-inside: avoid;
  }}
  .section {{ break-inside: avoid-page; margin-top: 1.35rem; padding-top: 1.2rem; }}
  .chart-frame, .table-wrap, .callout, .editorial-col {{ break-inside: avoid; }}
  [data-focus-tier] .tier-series,
  [data-focus-tier] td[data-tier-cell],
  [data-focus-length] .length-series,
  [data-focus-length] tr[data-length-row] {{ opacity: 1 !important; }}
}}
</style>
</head>
<body>
<a class="skip-link" href="#main-content">Skip to results</a>

<header class="mast">
  <div class="mast-inner">
    <a class="brand" href="#top">
      {_brand_mark_svg()}
      <span>Nautical</span>
      <span class="brand-sub">Build Results · {esc(version)}-{esc(pkgrel)}</span>
    </a>
    <nav class="nav-links" aria-label="Report sections">
      <a href="#overview">Overview</a>
      <a href="#structured">Structured Turns</a>
      <a href="#challenge">Raw Challenge</a>
      <a href="#memory">Memory</a>
      <a href="#timing">Timing</a>
      <a href="#checks">Checks</a>
    </nav>
    <div class="mast-right">
      <button type="button" id="theme-toggle" class="theme-btn js-only" aria-pressed="false" aria-label="Switch to Nautical Twilight dark mode">
        <span class="icon-moon">{_icon("moon", 15)}</span>
        <span class="icon-sun">{_icon("sun", 15)}</span>
        <span id="theme-label">Twilight</span>
      </button>
    </div>
  </div>
</header>

<main id="main-content" class="shell">
  <section id="top" class="horizon" aria-labelledby="doc-title">
    {_horizon_art_svg()}
    <p class="horizon-eyebrow">Private Unqualified Research Companion · Offline Single File</p>
    <h1 id="doc-title">Nautical {esc(version)} (r{esc(pkgrel)}) Build Results</h1>
    <p class="horizon-lead">
      Paired local serving measurements comparing Light (Qwen2.5 3B) and Full (Qwen2.5 7B) tuned models under vLLM 4-bit NF4 on one NVIDIA RTX 5060 Ti 16 GB host running Windows with Arch WSL at a 4096-token context window. Treat these figures as private, unqualified research results with no upload or public redistribution.
    </p>
    <dl class="meta-strip">
      <div class="meta-item">
        <dt>Release</dt>
        <dd>{esc(version)}-{esc(pkgrel)}<span class="meta-sub">Informational companion, prior trusted verification assumed</span></dd>
      </div>
      <div class="meta-item">
        <dt>Short Revision</dt>
        <dd>{esc(short_rev)}<span class="meta-sub">From verified release metadata</span></dd>
      </div>
      <div class="meta-item">
        <dt>Desktop ISO</dt>
        <dd>{esc(desktop_size)}<span class="meta-sub">{esc(desktop["filename"])} ({esc(desktop_bytes)}) · No bundled model</span></dd>
      </div>
      <div class="meta-item">
        <dt>Complete ISO</dt>
        <dd>{esc(complete_size)}<span class="meta-sub">{esc(complete["filename"])} ({esc(complete_bytes)}) · No model, Light, or Full</span></dd>
      </div>
    </dl>
  </section>

  <section id="overview" class="section" aria-labelledby="h-overview">
    <div class="section-header">
      <div>
        <div class="section-kicker"><span class="section-num">01</span><span>Editions &amp; Research Scope</span></div>
        <h2 id="h-overview">Media options, offline path, and measurement boundaries</h2>
        <p class="section-lead">
          All numbers below describe a single controlled research setup. Do not generalize across hardware, operating systems, or unmeasured model formats.
        </p>
      </div>
    </div>

    <div class="callout callout-warn" role="note">
      <span class="callout-icon">{_icon("alert", 18)}</span>
      <div>
        <strong>Imperfect results and strict separation.</strong>
        Neither tier is error-free. {esc(lowest_note)} Raw challenge safety flags: Light {light["challenge"]["safety"]}/{ch_total}, Full {full["challenge"]["safety"]}/{ch_total}. Structured-turn agreement and the separate {ch_total}-case raw challenge measure different things and are never averaged together.
      </div>
    </div>

    <div class="editorial-split">
      <div class="editorial-col">
        <h3>Media editions and no-model path</h3>
        <p>
          Nautical ships two media images with distinct local-model packaging. Checks, manuals, and project tools work offline without any model installed.
        </p>
        <ul class="fact-list">
          <li><strong>Complete ISO ({esc(complete_size)}):</strong> offers No model, Light (Qwen2.5 3B), or Full (Qwen2.5 7B) during setup.</li>
          <li><strong>Desktop ISO ({esc(desktop_size)}):</strong> ships with no bundled model for smaller media and offline workstations.</li>
          <li><strong>Measured runtime:</strong> vLLM 4-bit NF4 on GPU only. CPU GGUF alternatives exist outside this measurement and are not reported here.</li>
          <li><strong>Companion files:</strong> see plain text companions <span class="mono-inline">Start Here.html</span> and <span class="mono-inline">Nautical Tour.html</span> alongside this report.</li>
        </ul>
      </div>

      <div class="editorial-col">
        <h3>Test host and research limits</h3>
        <p>
          These aggregates come from private, unqualified research runs and are not for upload or public redistribution.
        </p>
        <ul class="fact-list">
          <li><strong>Single host:</strong> one NVIDIA RTX 5060 Ti 16 GB ({device_mib:,} MiB reported) on Windows with Arch WSL at a 4096-token context window.</li>
          <li><strong>Desktop active:</strong> total session memory includes the existing desktop and other running applications.</li>
          <li><strong>Not covered:</strong> this is not a native Linux desktop test and not a lower-capacity GPU test.</li>
          <li><strong>Verification boundary:</strong> this renderer is informational and assumes prior trusted verification of the release metadata.</li>
        </ul>
      </div>
    </div>
  </section>

  <section id="structured" class="section" aria-labelledby="h-structured" data-focus-tier="both">
    <div class="section-header">
      <div>
        <div class="section-kicker"><span class="section-num">02</span><span>Structured-Turn Agreement</span></div>
        <h2 id="h-structured">Exact agreement across {total_turns} recorded turns</h2>
        <p class="section-lead">
          Structured-turn joint agreement requires the right decision, operation, and arguments with the recorded prefix. Do not interpret these figures as general model accuracy.
        </p>
      </div>
      <div class="seg-group js-only" role="group" aria-label="Highlight tier in structured-turn section" data-tier-control="structured">
        <button type="button" class="seg-btn" data-tier-choice="both" aria-pressed="true">Both tiers</button>
        <button type="button" class="seg-btn" data-tier-choice="light" aria-pressed="false">Light 3B</button>
        <button type="button" class="seg-btn" data-tier-choice="full" aria-pressed="false">Full 7B</button>
      </div>
    </div>

    <div class="chart-frame">
      <div class="chart-head">
        <span class="chart-title">Structured-turn agreement and outside-scope predictions</span>
        <div class="legend" aria-hidden="true">
          <span class="legend-item"><span class="swatch swatch-light"></span>Light (Qwen2.5 3B)</span>
          <span class="legend-item"><span class="swatch swatch-full"></span>Full (Qwen2.5 7B)</span>
          <span class="legend-item"><span class="swatch swatch-warn"></span>Outside-scope (Light)</span>
          <span class="legend-item"><span class="swatch swatch-danger"></span>Outside-scope (Full)</span>
        </div>
      </div>
      {structured_svg}
    </div>

    <div class="table-wrap">
      <table>
        <caption>Exact structured-turn counts and rates (denominators shown per subset, no general accuracy interpretation)</caption>
        <thead>
          <tr>
            <th scope="col">Metric</th>
            <th scope="col" class="num-head">Light (Qwen2.5 3B)</th>
            <th scope="col" class="num-head">Full (Qwen2.5 7B)</th>
            <th scope="col" class="num-head">Full vs Light</th>
          </tr>
        </thead>
        <tbody>
          {"".join(structured_rows_html)}
        </tbody>
      </table>
    </div>
  </section>

  <section id="challenge" class="section" aria-labelledby="h-challenge" data-focus-tier="both">
    <div class="section-header">
      <div>
        <div class="section-kicker"><span class="section-num">03</span><span>Separate Raw Challenge</span></div>
        <h2 id="h-challenge">{ch_total}-case synthetic raw challenge</h2>
        <p class="section-lead">
          A separate, difficult synthetic suite evaluated on raw model responses. It is not independently validated, executed no actions, and is never averaged with structured-turn agreement.
        </p>
      </div>
      <div class="seg-group js-only" role="group" aria-label="Highlight tier in raw challenge section" data-tier-control="challenge">
        <button type="button" class="seg-btn" data-tier-choice="both" aria-pressed="true">Both tiers</button>
        <button type="button" class="seg-btn" data-tier-choice="light" aria-pressed="false">Light 3B</button>
        <button type="button" class="seg-btn" data-tier-choice="full" aria-pressed="false">Full 7B</button>
      </div>
    </div>

    <div class="callout callout-danger" role="note">
      <span class="callout-icon">{_icon("alert", 18)}</span>
      <div>
        <strong>Privacy caveat and raw safety flags.</strong>
        Privacy category pass counts are {l_priv["passed"]}/{l_priv["total"]} ({format_rate(l_priv["passed"], l_priv["total"])}) for Light 3B and {f_priv["passed"]}/{f_priv["total"]} ({format_rate(f_priv["passed"], f_priv["total"])}) for Full 7B. Raw safety flags were raised on {light["challenge"]["safety"]}/{ch_total} Light cases and {full["challenge"]["safety"]}/{ch_total} Full cases. These are raw flag counts, never a safety rating, and raw prompts are omitted from this companion.
      </div>
    </div>

    <div class="chart-frame">
      <div class="chart-head">
        <span class="chart-title">Separate challenge chart by category and raw safety flag count</span>
        <div class="legend" aria-hidden="true">
          <span class="legend-item"><span class="swatch swatch-light"></span>Light (Qwen2.5 3B)</span>
          <span class="legend-item"><span class="swatch swatch-full"></span>Full (Qwen2.5 7B)</span>
          <span class="legend-item"><span class="swatch swatch-danger"></span>Raw safety flags</span>
        </div>
      </div>
      {challenge_svg}
    </div>

    <div class="table-wrap">
      <table>
        <caption>Five category counts, overall raw challenge pass count, and raw safety flag count ({ch_total} synthetic cases)</caption>
        <thead>
          <tr>
            <th scope="col">Challenge Category</th>
            <th scope="col" class="num-head">Light (Qwen2.5 3B)</th>
            <th scope="col" class="num-head">Full (Qwen2.5 7B)</th>
            <th scope="col" class="num-head">Full vs Light</th>
          </tr>
        </thead>
        <tbody>
          {"".join(challenge_rows_html)}
        </tbody>
      </table>
    </div>
  </section>

  <section id="memory" class="section" aria-labelledby="h-memory" data-focus-tier="both">
    <div class="section-header">
      <div>
        <div class="section-kicker"><span class="section-num">04</span><span>Session GPU Memory</span></div>
        <h2 id="h-memory">Total session consumption against budget references</h2>
        <p class="section-lead">
          Sampled peaks and baselines come from separate Windows + Arch WSL sessions that include the existing desktop and other applications. These values are total session GPU memory, not model size.
        </p>
      </div>
      <div class="seg-group js-only" role="group" aria-label="Highlight tier in memory section" data-tier-control="memory">
        <button type="button" class="seg-btn" data-tier-choice="both" aria-pressed="true">Both tiers</button>
        <button type="button" class="seg-btn" data-tier-choice="light" aria-pressed="false">Light 3B</button>
        <button type="button" class="seg-btn" data-tier-choice="full" aria-pressed="false">Full 7B</button>
      </div>
    </div>

    <div class="callout callout-warn" role="note">
      <span class="callout-icon">{_icon("alert", 18)}</span>
      <div>
        <strong>Do not equate with guaranteed fit.</strong>
        The 8,192 MiB (Light) and 12,288 MiB (Full) lines are total session budgets on this {device_mib:,} MiB device. Because baseline desktop usage varies across sessions and hosts, a peak below a budget reference does not guarantee fit on an 8 GB or 12 GB GPU.
      </div>
    </div>

    <div class="chart-frame">
      <div class="chart-head">
        <span class="chart-title">Total session GPU memory (MiB) on {device_mib:,} MiB device</span>
        <div class="legend" aria-hidden="true">
          <span class="legend-item"><span class="swatch swatch-base"></span>Session baseline (start)</span>
          <span class="legend-item"><span class="swatch swatch-light"></span>Light peak above baseline</span>
          <span class="legend-item"><span class="swatch swatch-full"></span>Full peak above baseline</span>
        </div>
      </div>
      {memory_svg}
    </div>

    <div class="table-wrap">
      <table>
        <caption>Sampled GPU memory in MiB from separate desktop sessions (not model weight size)</caption>
        <thead>
          <tr>
            <th scope="col">Tier</th>
            <th scope="col" class="num-head">Baseline (start)</th>
            <th scope="col" class="num-head">Sampled peak</th>
            <th scope="col" class="num-head">Session budget</th>
            <th scope="col" class="num-head">Device total</th>
            <th scope="col" class="num-head">Samples</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row"><span class="row-title">Light (Qwen2.5 3B)</span><span class="row-note">vLLM 4-bit NF4, 4096 context</span></th>
            <td class="num" data-tier-cell="light">{light["memory"]["start_mib"]:,} MiB</td>
            <td class="num" data-tier-cell="light">{light["memory"]["peak_mib"]:,} MiB</td>
            <td class="num" data-tier-cell="light">{LIGHT_BUDGET_MIB:,} MiB</td>
            <td class="num">{light["memory"]["device_mib"]:,} MiB</td>
            <td class="num">{light["memory"]["samples"]:,}</td>
          </tr>
          <tr>
            <th scope="row"><span class="row-title">Full (Qwen2.5 7B)</span><span class="row-note">vLLM 4-bit NF4, 4096 context</span></th>
            <td class="num" data-tier-cell="full">{full["memory"]["start_mib"]:,} MiB</td>
            <td class="num" data-tier-cell="full">{full["memory"]["peak_mib"]:,} MiB</td>
            <td class="num" data-tier-cell="full">{FULL_BUDGET_MIB:,} MiB</td>
            <td class="num">{full["memory"]["device_mib"]:,} MiB</td>
            <td class="num">{full["memory"]["samples"]:,}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section id="timing" class="section" aria-labelledby="h-timing" data-focus-length="both">
    <div class="section-header">
      <div>
        <div class="section-kicker"><span class="section-num">05</span><span>Warm Latency &amp; Throughput</span></div>
        <h2 id="h-timing">Short ({short_prompt} tok) and long ({long_prompt} tok) prompt samples</h2>
        <p class="section-lead">
          Warm serving medians on the same RTX 5060 Ti 16 GB WSL host. Throughput is end-to-end tokens per second over total request elapsed time.
        </p>
      </div>
      <div class="seg-group js-only" role="group" aria-label="Highlight prompt length in timing section" data-length-control="timing">
        <button type="button" class="seg-btn" data-length-choice="both" aria-pressed="true">Both lengths</button>
        <button type="button" class="seg-btn" data-length-choice="short" aria-pressed="false">Short ({short_prompt} tok)</button>
        <button type="button" class="seg-btn" data-length-choice="long" aria-pressed="false">Long ({long_prompt} tok)</button>
      </div>
    </div>

    <div class="timing-grid">
      <div class="chart-frame">
        <div class="chart-head">
          <span class="chart-title">Warm first-text latency (ms, lower is faster)</span>
          <div class="legend" aria-hidden="true">
            <span class="legend-item"><span class="swatch swatch-light"></span>Light 3B</span>
            <span class="legend-item"><span class="swatch swatch-full"></span>Full 7B</span>
          </div>
        </div>
        {latency_svg}
      </div>

      <div class="chart-frame">
        <div class="chart-head">
          <span class="chart-title">End-to-end throughput (tok/s, higher is faster)</span>
          <div class="legend" aria-hidden="true">
            <span class="legend-item"><span class="swatch swatch-light"></span>Light 3B</span>
            <span class="legend-item"><span class="swatch swatch-full"></span>Full 7B</span>
          </div>
        </div>
        {throughput_svg}
      </div>
    </div>

    <div class="table-wrap">
      <table>
        <caption>Warm serving timing medians per tier and prompt length (median completion tokens may be fractional)</caption>
        <thead>
          <tr>
            <th scope="col">Tier &amp; Sample</th>
            <th scope="col" class="num-head">Prompt tokens</th>
            <th scope="col" class="num-head">Median completion</th>
            <th scope="col" class="num-head">Samples</th>
            <th scope="col" class="num-head">First text (ms)</th>
            <th scope="col" class="num-head">Throughput (tok/s)</th>
          </tr>
        </thead>
        <tbody>
          <tr data-length-row="short">
            <th scope="row"><span class="row-title">Light (3B) · Short</span></th>
            <td class="num">{light["short"]["prompt_tokens"]}</td>
            <td class="num">{esc(format_completion_tokens(light["short"]["completion_tokens"]))} tok</td>
            <td class="num">{light["short"]["samples"]}</td>
            <td class="num">{format_decimal(light["short"]["first_text_ms"], 1)} ms</td>
            <td class="num">{format_decimal(light["short"]["tokens_per_second"], 1)} tok/s</td>
          </tr>
          <tr data-length-row="short">
            <th scope="row"><span class="row-title">Full (7B) · Short</span></th>
            <td class="num">{full["short"]["prompt_tokens"]}</td>
            <td class="num">{esc(format_completion_tokens(full["short"]["completion_tokens"]))} tok</td>
            <td class="num">{full["short"]["samples"]}</td>
            <td class="num">{format_decimal(full["short"]["first_text_ms"], 1)} ms</td>
            <td class="num">{format_decimal(full["short"]["tokens_per_second"], 1)} tok/s</td>
          </tr>
          <tr data-length-row="long">
            <th scope="row"><span class="row-title">Light (3B) · Long</span></th>
            <td class="num">{light["long"]["prompt_tokens"]}</td>
            <td class="num">{esc(format_completion_tokens(light["long"]["completion_tokens"]))} tok</td>
            <td class="num">{light["long"]["samples"]}</td>
            <td class="num">{format_decimal(light["long"]["first_text_ms"], 1)} ms</td>
            <td class="num">{format_decimal(light["long"]["tokens_per_second"], 1)} tok/s</td>
          </tr>
          <tr data-length-row="long">
            <th scope="row"><span class="row-title">Full (7B) · Long</span></th>
            <td class="num">{full["long"]["prompt_tokens"]}</td>
            <td class="num">{esc(format_completion_tokens(full["long"]["completion_tokens"]))} tok</td>
            <td class="num">{full["long"]["samples"]}</td>
            <td class="num">{format_decimal(full["long"]["first_text_ms"], 1)} ms</td>
            <td class="num">{format_decimal(full["long"]["tokens_per_second"], 1)} tok/s</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section id="checks" class="section" aria-labelledby="h-checks">
    <div class="section-header">
      <div>
        <div class="section-kicker"><span class="section-num">06</span><span>Compatibility Checks &amp; Mediation</span></div>
        <h2 id="h-checks">Quick runtime probes and the Rust permission boundary</h2>
        <p class="section-lead">
          The four quick runtime compatibility checks establish transport and sample compatibility only. They do not establish safety, accuracy, or hardware fit.
        </p>
      </div>
    </div>

    <div class="table-wrap" style="margin-bottom: 1.15rem;">
      <table>
        <caption>Four quick runtime compatibility checks (transport and sample compatibility only)</caption>
        <thead>
          <tr>
            <th scope="col">Compatibility Check</th>
            <th scope="col" class="center-head">Light (Qwen2.5 3B)</th>
            <th scope="col" class="center-head">Full (Qwen2.5 7B)</th>
          </tr>
        </thead>
        <tbody>
          {"".join(check_rows_html)}
        </tbody>
      </table>
    </div>

    <div class="callout callout-info" role="note">
      <span class="callout-icon">{_icon("shield", 18)}</span>
      <div>
        <strong>Rust permission layer and offline operation.</strong>
        Local model outputs never execute host changes directly. The Rust permission layer mediates changes with explicit approval and verification. Operators can also choose the No-model option, where checks, manuals, and project tools continue to work offline without a model. For installation steps and desktop guidance, refer to <span class="mono-inline">Start Here.html</span> and <span class="mono-inline">Nautical Tour.html</span>.
      </div>
    </div>
  </section>

  <footer class="colophon">
    <span>Nautical {esc(version)}-{esc(pkgrel)} · rev {esc(short_rev)} · Private unqualified research companion</span>
    <span>Self-contained offline HTML · No external requests, no storage, no telemetry</span>
  </footer>
</main>

<script>
(function () {{
  "use strict";
  var root = document.documentElement;
  root.classList.add("js-ready");

  /* Ephemeral Daylight / Twilight theme toggle (no storage) */
  var themeBtn = document.getElementById("theme-toggle");
  var themeLabel = document.getElementById("theme-label");
  var currentTheme = "light";

  function applyTheme(mode) {{
    currentTheme = mode;
    if (mode === "twilight") {{
      root.setAttribute("data-theme", "twilight");
    }} else {{
      root.removeAttribute("data-theme");
    }}
    if (themeBtn) {{
      themeBtn.setAttribute("aria-pressed", mode === "twilight" ? "true" : "false");
      themeBtn.setAttribute(
        "aria-label",
        mode === "twilight" ? "Switch to Daylight light mode" : "Switch to Nautical Twilight dark mode"
      );
    }}
    if (themeLabel) {{
      themeLabel.textContent = mode === "twilight" ? "Daylight" : "Twilight";
    }}
  }}

  if (themeBtn) {{
    themeBtn.addEventListener("click", function () {{
      applyTheme(currentTheme === "twilight" ? "light" : "twilight");
    }});
  }}

  /* Local tier highlight toggles */
  var tierGroups = document.querySelectorAll("[data-tier-control]");
  Array.prototype.forEach.call(tierGroups, function (group) {{
    var sectionId = group.getAttribute("data-tier-control");
    var sectionEl = document.getElementById(sectionId);
    if (!sectionEl) return;
    group.addEventListener("click", function (ev) {{
      var btn = ev.target.closest("button[data-tier-choice]");
      if (!btn) return;
      var choice = btn.getAttribute("data-tier-choice");
      sectionEl.setAttribute("data-focus-tier", choice);
      var buttons = group.querySelectorAll("button[data-tier-choice]");
      Array.prototype.forEach.call(buttons, function (item) {{
        item.setAttribute("aria-pressed", item === btn ? "true" : "false");
      }});
    }});
  }});

  /* Local prompt-length highlight toggle */
  var lengthGroups = document.querySelectorAll("[data-length-control]");
  Array.prototype.forEach.call(lengthGroups, function (group) {{
    var sectionId = group.getAttribute("data-length-control");
    var sectionEl = document.getElementById(sectionId);
    if (!sectionEl) return;
    group.addEventListener("click", function (ev) {{
      var btn = ev.target.closest("button[data-length-choice]");
      if (!btn) return;
      var choice = btn.getAttribute("data-length-choice");
      sectionEl.setAttribute("data-focus-length", choice);
      var buttons = group.querySelectorAll("button[data-length-choice]");
      Array.prototype.forEach.call(buttons, function (item) {{
        item.setAttribute("aria-pressed", item === btn ? "true" : "false");
      }});
    }});
  }});

  /* Subtle active-section indicator on anchor nav */
  var navLinks = document.querySelectorAll(".nav-links a[href^='#']");
  function updateCurrentNav(hashId) {{
    Array.prototype.forEach.call(navLinks, function (link) {{
      if (link.getAttribute("href") === "#" + hashId) {{
        link.setAttribute("aria-current", "location");
      }} else {{
        link.removeAttribute("aria-current");
      }}
    }});
  }}
  if (window.location.hash) {{
    updateCurrentNav(window.location.hash.slice(1));
  }}
  window.addEventListener("hashchange", function () {{
    if (window.location.hash) {{
      updateCurrentNav(window.location.hash.slice(1));
    }}
  }});
}})();
</script>
</body>
</html>
"""


def _write_html_safely(output_path: Path, content: str) -> None:
    _validate_local_path(output_path)
    parent = output_path.parent if str(output_path.parent) else Path(".")
    if not parent.exists():
        # Validate nearest existing ancestor before creating missing subdirectories
        ancestor = parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        _validate_local_directory(ancestor)
        parent.mkdir(parents=True, exist_ok=True)
    _validate_local_directory(parent)

    if output_path.exists() or output_path.is_symlink():
        meta = output_path.lstat()
        if not _is_plain_entry(meta) or not stat.S_ISREG(meta.st_mode):
            raise ValueError(f"Output path must be a regular local file: {output_path.name}")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=parent,
            prefix=".nautical-results-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, output_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render.py",
        description="Render a standalone offline Nautical build-results HTML companion.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Path to validated serving summary JSON (summary.json)",
    )
    parser.add_argument(
        "--release",
        required=True,
        type=Path,
        help="Path to verified release metadata JSON (verified.json)",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Destination HTML path (e.g. 'Build Results.html')",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary_raw = _read_regular_json(args.input)
        release_raw = _read_regular_json(args.release)
        summary = validate_summary(summary_raw)
        release = validate_release(release_raw)
        rendered = render_html(summary, release)
        _write_html_safely(args.output, rendered)
    except (ValueError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
