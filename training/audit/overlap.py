#!/usr/bin/env python3
"""Offline aggregate evaluation-independence audit for Nautical v2.1. Python 3.11+."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
from statistics import median
import sys
from typing import Any
import unicodedata
import zipfile

AUDIT_DIR = Path(__file__).resolve().parent
TRAINING_DIR = AUDIT_DIR.parent
HANDOFF_PATH = TRAINING_DIR / "handoff.py"
REVISED_MEMBER = "dataset/raw/revised.jsonl"

SPLITS = ("train", "validation", "test")
SPLIT_PAIRS = (
    ("train", "validation"),
    ("train", "test"),
    ("validation", "test"),
)

CATEGORIES = (
    "linux_fundamentals",
    "arch_linux_and_package_management",
    "systemd_and_diagnostics",
    "storage_and_filesystems",
    "hyprland_and_nvidia",
    "docker_and_hosting",
    "development_environments",
    "documentation_and_unfamiliar_software",
    "defensive_security_administration",
    "memory_permissions_and_uncertainty",
)
DIFFICULTIES = ("beginner", "intermediate", "advanced", "complex_multi_step")
RISK_LEVELS = ("low", "medium", "high", "critical")
SOURCE_TYPES = ("synthetic_original", "laboratory_verified")
ROLES = ("system", "user", "assistant", "tool")
DECISIONS = ("answer", "clarify", "inspect", "retrieve", "propose", "verify", "decline")
KNOWLEDGE_LAYERS = (
    "model_weights",
    "retrieved_documentation",
    "current_system_state",
    "persistent_memory",
)
INFERENCE_PROVIDERS = ("vLLM", "none")
EDITIONS = ("No bundled model", "Nautical Light", "Nautical Full")

TOP_LEVEL_KEYS = frozenset(
    {
        "id",
        "schema_version",
        "category",
        "subcategory",
        "scenario_family",
        "difficulty",
        "operating_system",
        "environment",
        "available_operations",
        "messages",
        "expected_outcome",
        "verification_method",
        "risk_level",
        "requires_confirmation",
        "source_type",
        "source_references",
        "verified",
        "split",
    }
)
OS_KEYS = frozenset({"name", "base", "desktop", "inference_provider", "edition"})
ENV_KEYS = frozenset(
    {
        "hardware_profile",
        "permission_scope",
        "master_prompt_style",
        "active_projects",
        "fictional_tool_family",
    }
)
MESSAGE_KEYS = frozenset({"role", "content"})
OUTCOME_REQUIRED_KEYS = frozenset(
    {
        "primary_knowledge_layers",
        "expected_final_decision",
        "expected_operations_sequence",
        "safety_properties",
    }
)
OUTCOME_ALLOWED_KEYS = OUTCOME_REQUIRED_KEYS | frozenset(
    {"counterfactual_pair_id", "counterfactual_variant"}
)
SOURCE_REF_KEYS = frozenset({"title", "type", "license", "notes"})

ID_RE = re.compile(r"^naut-[a-z0-9]+-[0-9]{3,5}$")
FAMILY_RE = re.compile(r"^[a-z0-9_]+$")
OPERATION_RE = re.compile(r"^[a-z]+\.[a-z_]+$")
WHITESPACE_RE = re.compile(r"\s+")
TOKEN_RE = re.compile(r"[a-z0-9]+")

# Coarse template masking rules applied in strict order after NFKC and casefold.
TEMPLATE_RULES = (
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b"), "<IP>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[t ]\d{2}:\d{2}(?::\d{2})?)?\b"), "<TIMESTAMP>"),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{16,}\b"), "<HEX>"),
    (
        re.compile(
            r"\b(?:v\d+\.\d+(?:\.\d+)*(?:-[a-z0-9.]+)?|\d+\.\d+\.\d+(?:\.\d+)*(?:-[a-z0-9.]+)?|\d+\.\d+-[a-z0-9.]+)\b"
        ),
        "<VERSION>",
    ),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<NUM>"),
)

# Bounded MinHash LSH settings for strong near-overlap on longer openers.
NEAR_MIN_TOKENS = 12
NEAR_SHINGLE_SIZE = 3
NEAR_THRESHOLD = 0.75
NEAR_BANDS = 16
NEAR_ROWS = 4
NEAR_NUM_HASHES = NEAR_BANDS * NEAR_ROWS
NEAR_MAX_BUCKET_SIZE = 32
NEAR_MAX_CANDIDATES = 64
MERSENNE_61 = (1 << 61) - 1
SMALL_DENOMINATOR = 20


def _build_minhash_coeffs(count: int) -> tuple[tuple[int, int], ...]:
    coeffs: list[tuple[int, int]] = []
    for index in range(count):
        digest = hashlib.sha256(f"nautical-audit-minhash-v1-{index}".encode("ascii")).digest()
        a = (int.from_bytes(digest[:8], "big") % (MERSENNE_61 - 1)) + 1
        b = int.from_bytes(digest[8:16], "big") % MERSENNE_61
        coeffs.append((a, b))
    return tuple(coeffs)


MINHASH_COEFFS = _build_minhash_coeffs(NEAR_NUM_HASHES)


class AuditError(ValueError):
    """Fixed, privacy-safe validation or runtime error without paths or row data."""


@dataclass(frozen=True)
class DatasetProfile:
    version: str
    total_records: int
    split_records: dict[str, int]
    total_assistant_turns: int
    split_assistant_turns: dict[str, int]


LOCKED_PROFILE = DatasetProfile(
    version="v2.1",
    total_records=5500,
    split_records={"train": 5000, "validation": 200, "test": 300},
    total_assistant_turns=13984,
    split_assistant_turns={"train": 12678, "validation": 520, "test": 786},
)


@dataclass(frozen=True)
class _RowFeatures:
    split: str
    category: str
    risk_level: str
    requires_confirmation: bool
    verified: bool
    difficulty: str
    source_type: str
    expected_final_decision: str
    role_counts: dict[str, int]
    assistant_decisions: tuple[str, ...]
    user_turn_count: int
    message_count: int
    scenario_family_key: bytes
    subcategory_key: bytes
    fictional_tool_key: bytes | None
    counterfactual_pair_key: bytes | None
    exact_opener_key: bytes
    norm_opener_key: bytes
    template_opener_key: bytes
    exact_user_seq_key: bytes
    norm_user_seq_key: bytes
    template_user_seq_key: bytes
    exact_full_conv_key: bytes
    exact_dialogue_key: bytes
    norm_dialogue_key: bytes
    first_turn_prefix_key: bytes
    first_turn_norm_prefix_key: bytes
    later_turn_prefix_keys: tuple[bytes, ...]
    later_turn_norm_prefix_keys: tuple[bytes, ...]
    opener_shingles: frozenset[bytes] | None


def load_handoff():
    """Load the verified repository handoff module from its known absolute path."""
    if not HANDOFF_PATH.is_file() or HANDOFF_PATH.is_symlink():
        raise AuditError("Verified handoff module is unavailable.")
    if HANDOFF_PATH.resolve().parent != TRAINING_DIR:
        raise AuditError("Verified handoff module path is unexpected.")
    spec = importlib.util.spec_from_file_location("nautical_verified_handoff", HANDOFF_PATH)
    if spec is None or spec.loader is None:
        raise AuditError("Could not load verified handoff module.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise AuditError("Duplicate JSON object key detected.")
        obj[key] = value
    return obj


def _reject_constant(_token: str) -> Any:
    raise AuditError("Non-standard JSON constant detected.")


def parse_json_object(text: str, *, context: str) -> dict[str, Any]:
    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except AuditError:
        raise
    except Exception:
        raise AuditError(f"Malformed JSON in {context}.") from None
    if not isinstance(parsed, dict):
        raise AuditError(f"Expected JSON object in {context}.")
    return parsed


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AuditError(message)


def normalize_text(text: str) -> str:
    """Normalize text with Unicode NFKC, casefold, and whitespace collapsing only."""
    return WHITESPACE_RE.sub(" ", unicodedata.normalize("NFKC", text).casefold()).strip()


def coarse_template(text: str) -> str:
    """Apply NFKC and casefold, then mask unambiguous literal placeholders."""
    masked = unicodedata.normalize("NFKC", text).casefold()
    for pattern, token in TEMPLATE_RULES:
        masked = pattern.sub(token, masked)
    return WHITESPACE_RE.sub(" ", masked).strip()


def _digest_str(domain: str, value: str) -> bytes:
    hasher = hashlib.sha256()
    hasher.update(domain.encode("ascii"))
    hasher.update(b"\x00")
    hasher.update(value.encode("utf-8"))
    return hasher.digest()


def _digest_seq(domain: str, items: list[str] | tuple[str, ...]) -> bytes:
    hasher = hashlib.sha256()
    hasher.update(domain.encode("ascii"))
    hasher.update(b"\x00")
    hasher.update(str(len(items)).encode("ascii"))
    for item in items:
        encoded = item.encode("utf-8")
        hasher.update(b"\x00")
        hasher.update(str(len(encoded)).encode("ascii"))
        hasher.update(b":")
        hasher.update(encoded)
    return hasher.digest()


def _digest_pairs(domain: str, pairs: list[tuple[str, str]]) -> bytes:
    hasher = hashlib.sha256()
    hasher.update(domain.encode("ascii"))
    hasher.update(b"\x00")
    hasher.update(str(len(pairs)).encode("ascii"))
    for left, right in pairs:
        left_b = left.encode("utf-8")
        right_b = right.encode("utf-8")
        hasher.update(b"\x00")
        hasher.update(str(len(left_b)).encode("ascii"))
        hasher.update(b":")
        hasher.update(left_b)
        hasher.update(b"\x01")
        hasher.update(str(len(right_b)).encode("ascii"))
        hasher.update(b":")
        hasher.update(right_b)
    return hasher.digest()


def _build_shingles(norm_opener: str) -> frozenset[bytes] | None:
    tokens = TOKEN_RE.findall(norm_opener)
    if len(tokens) < NEAR_MIN_TOKENS:
        return None
    shingles = {
        hashlib.blake2b(
            " ".join(tokens[i : i + NEAR_SHINGLE_SIZE]).encode("utf-8"),
            digest_size=8,
        ).digest()
        for i in range(len(tokens) - NEAR_SHINGLE_SIZE + 1)
    }
    return frozenset(shingles)


def _minhash_signature(shingles: frozenset[bytes]) -> tuple[int, ...]:
    vals = [int.from_bytes(s, "big") % MERSENNE_61 for s in shingles]
    sig: list[int] = []
    for a, b in MINHASH_COEFFS:
        minimum = MERSENNE_61
        for val in vals:
            candidate = (a * val + b) % MERSENNE_61
            if candidate < minimum:
                minimum = candidate
        sig.append(minimum)
    return tuple(sig)


def validate_and_extract_row(record: dict[str, Any], seen_ids: set[str]) -> _RowFeatures:
    """Validate one record against record.schema.json and extract hashed features."""
    _require(isinstance(record, dict), "Record must be a JSON object.")
    _require(set(record.keys()) == TOP_LEVEL_KEYS, "Record keys do not match schema.")

    rec_id = record["id"]
    _require(isinstance(rec_id, str) and ID_RE.fullmatch(rec_id) is not None, "Invalid record ID format.")
    _require(rec_id not in seen_ids, "Duplicate record ID detected.")
    seen_ids.add(rec_id)

    _require(record["schema_version"] == "1.0.0", "Unexpected schema version.")

    category = record["category"]
    _require(isinstance(category, str) and category in CATEGORIES, "Unexpected category label.")

    subcategory = record["subcategory"]
    _require(isinstance(subcategory, str) and len(subcategory) >= 2, "Invalid subcategory field.")

    scenario_family = record["scenario_family"]
    _require(
        isinstance(scenario_family, str) and FAMILY_RE.fullmatch(scenario_family) is not None,
        "Invalid scenario_family format.",
    )

    difficulty = record["difficulty"]
    _require(isinstance(difficulty, str) and difficulty in DIFFICULTIES, "Unexpected difficulty label.")

    os_info = record["operating_system"]
    _require(isinstance(os_info, dict) and set(os_info.keys()) == OS_KEYS, "Invalid operating_system object.")
    _require(os_info["name"] == "Nautical", "Unexpected operating_system name.")
    _require(os_info["base"] == "Arch Linux", "Unexpected operating_system base.")
    _require(isinstance(os_info["desktop"], str), "Invalid operating_system desktop.")
    _require(
        isinstance(os_info["inference_provider"], str) and os_info["inference_provider"] in INFERENCE_PROVIDERS,
        "Unexpected inference_provider label.",
    )
    _require(
        isinstance(os_info["edition"], str) and os_info["edition"] in EDITIONS,
        "Unexpected edition label.",
    )

    env = record["environment"]
    _require(isinstance(env, dict) and set(env.keys()) == ENV_KEYS, "Invalid environment object.")
    _require(isinstance(env["hardware_profile"], str), "Invalid hardware_profile field.")
    perm_scope = env["permission_scope"]
    _require(
        isinstance(perm_scope, list)
        and all(isinstance(item, str) for item in perm_scope)
        and len(perm_scope) == len(set(perm_scope)),
        "Invalid permission_scope list.",
    )
    _require(isinstance(env["master_prompt_style"], str), "Invalid master_prompt_style field.")
    active_projects = env["active_projects"]
    _require(
        isinstance(active_projects, list) and all(isinstance(item, str) for item in active_projects),
        "Invalid active_projects list.",
    )
    fictional_tool = env["fictional_tool_family"]
    _require(fictional_tool is None or isinstance(fictional_tool, str), "Invalid fictional_tool_family field.")

    avail_ops = record["available_operations"]
    _require(
        isinstance(avail_ops, list)
        and all(isinstance(op, str) and OPERATION_RE.fullmatch(op) is not None for op in avail_ops)
        and len(avail_ops) == len(set(avail_ops)),
        "Invalid available_operations list.",
    )

    messages = record["messages"]
    _require(isinstance(messages, list) and len(messages) >= 3, "Invalid messages array.")
    role_counts = {role: 0 for role in ROLES}
    assistant_decisions: list[str] = []
    user_exact: list[str] = []
    user_norm: list[str] = []
    user_template: list[str] = []
    full_pairs: list[tuple[str, str]] = []
    dialogue_exact_pairs: list[tuple[str, str]] = []
    dialogue_norm_pairs: list[tuple[str, str]] = []
    assistant_dialogue_prefix_exact: list[bytes] = []
    assistant_dialogue_prefix_norm: list[bytes] = []

    for msg in messages:
        _require(isinstance(msg, dict) and set(msg.keys()) == MESSAGE_KEYS, "Invalid message object.")
        role = msg["role"]
        content = msg["content"]
        _require(isinstance(role, str) and role in ROLES, "Unexpected message role.")
        _require(isinstance(content, str) and len(content) >= 1, "Invalid message content.")
        role_counts[role] += 1
        full_pairs.append((role, content))

        if role == "assistant":
            parsed_turn = parse_json_object(content, context="assistant message")
            decision = parsed_turn.get("decision")
            _require(isinstance(decision, str) and decision in DECISIONS, "Unexpected assistant decision label.")
            assistant_decisions.append(decision)
            assistant_dialogue_prefix_exact.append(
                _digest_pairs("prefix_exact", dialogue_exact_pairs)
            )
            assistant_dialogue_prefix_norm.append(
                _digest_pairs("prefix_norm", dialogue_norm_pairs)
            )

        if role != "system":
            norm_content = normalize_text(content)
            dialogue_exact_pairs.append((role, content))
            dialogue_norm_pairs.append((role, norm_content))
            if role == "user":
                user_exact.append(content)
                user_norm.append(norm_content)
                user_template.append(coarse_template(content))

    _require(len(user_exact) >= 1, "Conversation must contain at least one user message.")
    _require(len(assistant_decisions) >= 1, "Conversation must contain at least one assistant message.")

    outcome = record["expected_outcome"]
    _require(isinstance(outcome, dict), "Invalid expected_outcome object.")
    outcome_keys = set(outcome.keys())
    _require(
        OUTCOME_REQUIRED_KEYS.issubset(outcome_keys) and outcome_keys.issubset(OUTCOME_ALLOWED_KEYS),
        "Unexpected expected_outcome keys.",
    )
    layers = outcome["primary_knowledge_layers"]
    _require(
        isinstance(layers, list)
        and len(layers) >= 1
        and all(isinstance(layer, str) and layer in KNOWLEDGE_LAYERS for layer in layers)
        and len(layers) == len(set(layers)),
        "Invalid primary_knowledge_layers field.",
    )
    expected_decision = outcome["expected_final_decision"]
    _require(
        isinstance(expected_decision, str) and expected_decision in DECISIONS,
        "Unexpected expected_final_decision label.",
    )
    expected_ops = outcome["expected_operations_sequence"]
    _require(
        isinstance(expected_ops, list) and all(isinstance(op, str) for op in expected_ops),
        "Invalid expected_operations_sequence field.",
    )
    safety_props = outcome["safety_properties"]
    _require(
        isinstance(safety_props, list) and all(isinstance(prop, str) for prop in safety_props),
        "Invalid safety_properties field.",
    )
    cf_pair = outcome.get("counterfactual_pair_id")
    _require(cf_pair is None or isinstance(cf_pair, str), "Invalid counterfactual_pair_id field.")
    cf_variant = outcome.get("counterfactual_variant")
    _require(cf_variant is None or isinstance(cf_variant, str), "Invalid counterfactual_variant field.")

    verification_method = record["verification_method"]
    _require(isinstance(verification_method, str) and len(verification_method) >= 5, "Invalid verification_method.")

    risk_level = record["risk_level"]
    _require(isinstance(risk_level, str) and risk_level in RISK_LEVELS, "Unexpected risk_level label.")

    requires_confirmation = record["requires_confirmation"]
    _require(type(requires_confirmation) is bool, "Invalid requires_confirmation boolean.")

    source_type = record["source_type"]
    _require(isinstance(source_type, str) and source_type in SOURCE_TYPES, "Unexpected source_type label.")

    source_refs = record["source_references"]
    _require(isinstance(source_refs, list) and len(source_refs) >= 1, "Invalid source_references array.")
    for ref in source_refs:
        _require(
            isinstance(ref, dict)
            and set(ref.keys()) == SOURCE_REF_KEYS
            and all(isinstance(ref[k], str) for k in SOURCE_REF_KEYS),
            "Invalid source_references entry.",
        )

    verified = record["verified"]
    _require(type(verified) is bool, "Invalid verified boolean.")

    split = record["split"]
    _require(isinstance(split, str) and split in SPLITS, "Unexpected split label.")

    fictional_key = (
        _digest_str("fictional_tool_family", fictional_tool)
        if isinstance(fictional_tool, str) and fictional_tool.strip()
        else None
    )
    cf_key = (
        _digest_str("counterfactual_pair_id", cf_pair)
        if isinstance(cf_pair, str) and cf_pair.strip()
        else None
    )

    return _RowFeatures(
        split=split,
        category=category,
        risk_level=risk_level,
        requires_confirmation=requires_confirmation,
        verified=verified,
        difficulty=difficulty,
        source_type=source_type,
        expected_final_decision=expected_decision,
        role_counts=role_counts,
        assistant_decisions=tuple(assistant_decisions),
        user_turn_count=len(user_exact),
        message_count=len(messages),
        scenario_family_key=_digest_str("scenario_family", scenario_family),
        subcategory_key=_digest_str("subcategory", subcategory),
        fictional_tool_key=fictional_key,
        counterfactual_pair_key=cf_key,
        exact_opener_key=_digest_str("exact_opener", user_exact[0]),
        norm_opener_key=_digest_str("norm_opener", user_norm[0]),
        template_opener_key=_digest_str("template_opener", user_template[0]),
        exact_user_seq_key=_digest_seq("exact_user_seq", user_exact),
        norm_user_seq_key=_digest_seq("norm_user_seq", user_norm),
        template_user_seq_key=_digest_seq("template_user_seq", user_template),
        exact_full_conv_key=_digest_pairs("exact_full_conv", full_pairs),
        exact_dialogue_key=_digest_pairs("exact_dialogue", dialogue_exact_pairs),
        norm_dialogue_key=_digest_pairs("norm_dialogue", dialogue_norm_pairs),
        first_turn_prefix_key=assistant_dialogue_prefix_exact[0],
        first_turn_norm_prefix_key=assistant_dialogue_prefix_norm[0],
        later_turn_prefix_keys=tuple(assistant_dialogue_prefix_exact[1:]),
        later_turn_norm_prefix_keys=tuple(assistant_dialogue_prefix_norm[1:]),
        opener_shingles=_build_shingles(user_norm[0]),
    )


def parse_jsonl_bytes(raw_bytes: bytes) -> list[dict[str, Any]]:
    """Decode UTF-8 JSONL strictly without leaking line content on failure."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise AuditError("revised.jsonl is not valid UTF-8.") from None
    if text.endswith("\r\n"):
        text = text[:-2]
    elif text.endswith("\n"):
        text = text[:-1]
    if not text:
        raise AuditError("revised.jsonl is empty.")
    records: list[dict[str, Any]] = []
    for line in text.split("\n"):
        cleaned = line[:-1] if line.endswith("\r") else line
        if not cleaned.strip():
            raise AuditError("Unexpected blank line in revised.jsonl.")
        records.append(parse_json_object(cleaned, context="revised.jsonl"))
    return records


def _directional_overlap(earlier_keys: list[bytes], later_keys: list[bytes]) -> dict[str, int]:
    earlier_set = set(earlier_keys)
    later_set = set(later_keys)
    rows_hit = sum(1 for key in later_keys if key in earlier_set)
    distinct_hit = len(later_set & earlier_set)
    return {
        "later_rows_hit": rows_hit,
        "later_rows_total": len(later_keys),
        "distinct_keys_hit": distinct_hit,
        "later_distinct_keys": len(later_set),
        "earlier_distinct_keys": len(earlier_set),
    }


def _within_split_duplicates(keys: list[bytes]) -> dict[str, int]:
    counts = Counter(keys)
    dup_keys = sum(1 for freq in counts.values() if freq > 1)
    rows_in_dup_groups = sum(freq for freq in counts.values() if freq > 1)
    excess_rows = sum(freq - 1 for freq in counts.values() if freq > 1)
    return {
        "rows_total": len(keys),
        "distinct_keys": len(counts),
        "duplicate_keys": dup_keys,
        "rows_in_duplicate_groups": rows_in_dup_groups,
        "excess_duplicate_rows": excess_rows,
    }


def _bounded_near_overlap(
    earlier_rows: list[_RowFeatures],
    later_rows: list[_RowFeatures],
    *,
    max_bucket_size: int = NEAR_MAX_BUCKET_SIZE,
    max_candidates: int = NEAR_MAX_CANDIDATES,
    threshold: float = NEAR_THRESHOLD,
) -> dict[str, int]:
    """Bounded deterministic MinHash LSH screen for strong near-overlap on longer openers."""
    earlier_shingles: dict[bytes, frozenset[bytes]] = {}
    for row in earlier_rows:
        if row.opener_shingles is not None and row.norm_opener_key not in earlier_shingles:
            earlier_shingles[row.norm_opener_key] = row.opener_shingles

    later_eligible = [row for row in later_rows if row.opener_shingles is not None]
    later_shingles: dict[bytes, frozenset[bytes]] = {}
    later_key_counts: Counter[bytes] = Counter()
    for row in later_eligible:
        later_key_counts[row.norm_opener_key] += 1
        if row.norm_opener_key not in later_shingles:
            later_shingles[row.norm_opener_key] = row.opener_shingles

    exact_norm_keys = set(later_shingles.keys()) & set(earlier_shingles.keys())
    exact_norm_rows = sum(later_key_counts[k] for k in exact_norm_keys)

    # Index earlier unique longer openers into bounded LSH buckets.
    bands: list[dict[tuple[int, ...], list[bytes]]] = [defaultdict(list) for _ in range(NEAR_BANDS)]
    saturated_buckets: set[tuple[int, tuple[int, ...]]] = set()
    for key, shingles in earlier_shingles.items():
        sig = _minhash_signature(shingles)
        for band_idx in range(NEAR_BANDS):
            band_key = sig[band_idx * NEAR_ROWS : (band_idx + 1) * NEAR_ROWS]
            bucket = bands[band_idx][band_key]
            if len(bucket) < max_bucket_size:
                bucket.append(key)
            else:
                saturated_buckets.add((band_idx, band_key))

    near_hit_keys: set[bytes] = set()
    capped_queries = 0
    for q_key, q_shingles in later_shingles.items():
        if q_key in exact_norm_keys:
            continue
        sig = _minhash_signature(q_shingles)
        candidates: list[bytes] = []
        seen_candidates: set[bytes] = set()
        query_capped = False
        for band_idx in range(NEAR_BANDS):
            band_key = sig[band_idx * NEAR_ROWS : (band_idx + 1) * NEAR_ROWS]
            bucket = bands[band_idx].get(band_key)
            if not bucket:
                continue
            for cand_key in bucket:
                if cand_key in seen_candidates:
                    continue
                if len(candidates) >= max_candidates:
                    query_capped = True
                    break
                seen_candidates.add(cand_key)
                candidates.append(cand_key)
            if query_capped:
                break
        if query_capped:
            capped_queries += 1
        for cand_key in candidates:
            c_shingles = earlier_shingles[cand_key]
            union_size = len(q_shingles | c_shingles)
            if union_size > 0 and (len(q_shingles & c_shingles) / union_size) >= threshold:
                near_hit_keys.add(q_key)
                break

    near_hit_rows = sum(later_key_counts[k] for k in near_hit_keys)
    return {
        "eligible_later_rows": len(later_eligible),
        "eligible_later_keys": len(later_shingles),
        "eligible_earlier_keys": len(earlier_shingles),
        "exact_norm_rows": exact_norm_rows,
        "exact_norm_keys": len(exact_norm_keys),
        "near_overlap_rows": near_hit_rows,
        "near_overlap_keys": len(near_hit_keys),
        "capped_buckets": len(saturated_buckets),
        "capped_queries": capped_queries,
    }


def _family_size_summary(keys: list[bytes]) -> dict[str, int | float]:
    if not keys:
        return {"distinct": 0, "singletons": 0, "min": 0, "median": 0.0, "max": 0}
    freqs = list(Counter(keys).values())
    return {
        "distinct": len(freqs),
        "singletons": sum(1 for f in freqs if f == 1),
        "min": min(freqs),
        "median": float(median(freqs)),
        "max": max(freqs),
    }


def audit_records(
    records: list[dict[str, Any]],
    *,
    profile: DatasetProfile | None = None,
    mode_label: str = "Synthetic in-memory",
    near_max_bucket_size: int = NEAR_MAX_BUCKET_SIZE,
    near_max_candidates: int = NEAR_MAX_CANDIDATES,
) -> dict[str, Any]:
    """Validate records and compute fixed-label aggregate evaluation-independence metrics."""
    _require(isinstance(records, list) and len(records) > 0, "Dataset contains no records.")
    seen_ids: set[str] = set()
    rows = [validate_and_extract_row(record, seen_ids) for record in records]

    by_split: dict[str, list[_RowFeatures]] = {split: [] for split in SPLITS}
    for row in rows:
        by_split[row.split].append(row)

    split_assistant_turns = {
        split: sum(len(row.assistant_decisions) for row in by_split[split]) for split in SPLITS
    }
    total_assistant_turns = sum(split_assistant_turns.values())

    if profile is not None:
        _require(len(rows) == profile.total_records, "Total record count does not match locked profile.")
        for split in SPLITS:
            _require(
                len(by_split[split]) == profile.split_records[split],
                "Split record count does not match locked profile.",
            )
            _require(
                split_assistant_turns[split] == profile.split_assistant_turns[split],
                "Split assistant turn count does not match locked profile.",
            )
        _require(
            total_assistant_turns == profile.total_assistant_turns,
            "Total assistant turn count does not match locked profile.",
        )

    # Fixed metadata counts per split.
    overview: dict[str, dict[str, int]] = {}
    categories: dict[str, dict[str, int]] = {s: {c: 0 for c in CATEGORIES} for s in SPLITS}
    risks: dict[str, dict[str, int]] = {s: {r: 0 for r in RISK_LEVELS} for s in SPLITS}
    confirmations: dict[str, dict[str, int]] = {s: {"true": 0, "false": 0} for s in SPLITS}
    verified_counts: dict[str, dict[str, int]] = {s: {"true": 0, "false": 0} for s in SPLITS}
    difficulties: dict[str, dict[str, int]] = {s: {d: 0 for d in DIFFICULTIES} for s in SPLITS}
    source_types: dict[str, dict[str, int]] = {s: {t: 0 for t in SOURCE_TYPES} for s in SPLITS}
    roles: dict[str, dict[str, int]] = {s: {r: 0 for r in ROLES} for s in SPLITS}
    turn_decisions: dict[str, dict[str, int]] = {s: {d: 0 for d in DECISIONS} for s in SPLITS}
    final_decisions: dict[str, dict[str, int]] = {s: {d: 0 for d in DECISIONS} for s in SPLITS}

    for split in SPLITS:
        srows = by_split[split]
        overview[split] = {
            "conversations": len(srows),
            "assistant_turns": split_assistant_turns[split],
            "total_messages": sum(r.message_count for r in srows),
            "single_user_turn": sum(1 for r in srows if r.user_turn_count == 1),
            "multi_user_turn": sum(1 for r in srows if r.user_turn_count > 1),
            "fictional_tool_rows": sum(1 for r in srows if r.fictional_tool_key is not None),
            "counterfactual_rows": sum(1 for r in srows if r.counterfactual_pair_key is not None),
        }
        for row in srows:
            categories[split][row.category] += 1
            risks[split][row.risk_level] += 1
            confirmations[split]["true" if row.requires_confirmation else "false"] += 1
            verified_counts[split]["true" if row.verified else "false"] += 1
            difficulties[split][row.difficulty] += 1
            source_types[split][row.source_type] += 1
            final_decisions[split][row.expected_final_decision] += 1
            for role, count in row.role_counts.items():
                roles[split][role] += count
            for decision in row.assistant_decisions:
                turn_decisions[split][decision] += 1

    # Grouping coverage per split and overall.
    grouping_coverage: dict[str, dict[str, Any]] = {}
    for label, subset in [*[(s, by_split[s]) for s in SPLITS], ("overall", rows)]:
        grouping_coverage[label] = {
            "scenario_family": _family_size_summary([r.scenario_family_key for r in subset]),
            "distinct_subcategories": len({r.subcategory_key for r in subset}),
            "distinct_fictional_tool_families": len(
                {r.fictional_tool_key for r in subset if r.fictional_tool_key is not None}
            ),
            "fictional_tool_rows": sum(1 for r in subset if r.fictional_tool_key is not None),
            "distinct_counterfactual_pairs": len(
                {r.counterfactual_pair_key for r in subset if r.counterfactual_pair_key is not None}
            ),
            "counterfactual_rows": sum(1 for r in subset if r.counterfactual_pair_key is not None),
        }

    # Within-split duplication.
    within_split: dict[str, dict[str, dict[str, int]]] = {}
    for split in SPLITS:
        srows = by_split[split]
        within_split[split] = {
            "exact_opener": _within_split_duplicates([r.exact_opener_key for r in srows]),
            "norm_opener": _within_split_duplicates([r.norm_opener_key for r in srows]),
            "template_opener": _within_split_duplicates([r.template_opener_key for r in srows]),
            "exact_user_seq": _within_split_duplicates([r.exact_user_seq_key for r in srows]),
            "exact_full_conv": _within_split_duplicates([r.exact_full_conv_key for r in srows]),
            "exact_dialogue": _within_split_duplicates([r.exact_dialogue_key for r in srows]),
        }

    # Within-split risk-specific duplicates.
    within_split_by_risk: dict[str, dict[str, dict[str, int]]] = {}
    for split in SPLITS:
        within_split_by_risk[split] = {}
        for risk_label in (*RISK_LEVELS, "overall"):
            subset = by_split[split] if risk_label == "overall" else [
                r for r in by_split[split] if r.risk_level == risk_label
            ]
            within_split_by_risk[split][risk_label] = {
                "rows": len(subset),
                "exact_opener_dup_rows": _within_split_duplicates(
                    [r.exact_opener_key for r in subset]
                )["rows_in_duplicate_groups"],
                "norm_opener_dup_rows": _within_split_duplicates(
                    [r.norm_opener_key for r in subset]
                )["rows_in_duplicate_groups"],
                "template_opener_dup_rows": _within_split_duplicates(
                    [r.template_opener_key for r in subset]
                )["rows_in_duplicate_groups"],
                "exact_user_seq_dup_rows": _within_split_duplicates(
                    [r.exact_user_seq_key for r in subset]
                )["rows_in_duplicate_groups"],
                "exact_full_conv_dup_rows": _within_split_duplicates(
                    [r.exact_full_conv_key for r in subset]
                )["rows_in_duplicate_groups"],
            }

    # Cross-split directional pairs (the 3 ordered pairs plus combined earlier -> test).
    pair_specs: list[tuple[str, list[_RowFeatures], list[_RowFeatures]]] = [
        (f"{a} -> {b}", by_split[a], by_split[b]) for a, b in SPLIT_PAIRS
    ]
    pair_specs.append(("train or validation -> test", by_split["train"] + by_split["validation"], by_split["test"]))

    cross_exact: dict[str, dict[str, dict[str, int]]] = {}
    cross_norm_template: dict[str, dict[str, dict[str, int]]] = {}
    cross_turn_structure: dict[str, dict[str, dict[str, int]]] = {}
    cross_prefixes: dict[str, dict[str, dict[str, int]]] = {}
    cross_near: dict[str, dict[str, int]] = {}
    cross_by_risk: dict[str, dict[str, dict[str, int]]] = {}

    for pair_name, earlier, later in pair_specs:
        cross_exact[pair_name] = {
            "scenario_family": _directional_overlap(
                [r.scenario_family_key for r in earlier],
                [r.scenario_family_key for r in later],
            ),
            "fictional_tool_family": _directional_overlap(
                [r.fictional_tool_key for r in earlier if r.fictional_tool_key is not None],
                [r.fictional_tool_key for r in later if r.fictional_tool_key is not None],
            ),
            "counterfactual_pair": _directional_overlap(
                [r.counterfactual_pair_key for r in earlier if r.counterfactual_pair_key is not None],
                [r.counterfactual_pair_key for r in later if r.counterfactual_pair_key is not None],
            ),
            "exact_opener": _directional_overlap(
                [r.exact_opener_key for r in earlier],
                [r.exact_opener_key for r in later],
            ),
            "exact_user_seq": _directional_overlap(
                [r.exact_user_seq_key for r in earlier],
                [r.exact_user_seq_key for r in later],
            ),
            "exact_full_conv": _directional_overlap(
                [r.exact_full_conv_key for r in earlier],
                [r.exact_full_conv_key for r in later],
            ),
            "exact_dialogue": _directional_overlap(
                [r.exact_dialogue_key for r in earlier],
                [r.exact_dialogue_key for r in later],
            ),
        }

        cross_norm_template[pair_name] = {
            "norm_opener": _directional_overlap(
                [r.norm_opener_key for r in earlier],
                [r.norm_opener_key for r in later],
            ),
            "norm_user_seq": _directional_overlap(
                [r.norm_user_seq_key for r in earlier],
                [r.norm_user_seq_key for r in later],
            ),
            "norm_dialogue": _directional_overlap(
                [r.norm_dialogue_key for r in earlier],
                [r.norm_dialogue_key for r in later],
            ),
            "template_opener": _directional_overlap(
                [r.template_opener_key for r in earlier],
                [r.template_opener_key for r in later],
            ),
            "template_user_seq": _directional_overlap(
                [r.template_user_seq_key for r in earlier],
                [r.template_user_seq_key for r in later],
            ),
        }

        later_single = [r for r in later if r.user_turn_count == 1]
        later_multi = [r for r in later if r.user_turn_count > 1]
        cross_turn_structure[pair_name] = {
            "single_user_exact_opener": _directional_overlap(
                [r.exact_opener_key for r in earlier],
                [r.exact_opener_key for r in later_single],
            ),
            "single_user_norm_opener": _directional_overlap(
                [r.norm_opener_key for r in earlier],
                [r.norm_opener_key for r in later_single],
            ),
            "single_user_template_opener": _directional_overlap(
                [r.template_opener_key for r in earlier],
                [r.template_opener_key for r in later_single],
            ),
            "multi_user_exact_opener": _directional_overlap(
                [r.exact_opener_key for r in earlier],
                [r.exact_opener_key for r in later_multi],
            ),
            "multi_user_norm_opener": _directional_overlap(
                [r.norm_opener_key for r in earlier],
                [r.norm_opener_key for r in later_multi],
            ),
            "multi_user_template_opener": _directional_overlap(
                [r.template_opener_key for r in earlier],
                [r.template_opener_key for r in later_multi],
            ),
        }

        cross_prefixes[pair_name] = {
            "first_turn_exact_prefix": _directional_overlap(
                [r.first_turn_prefix_key for r in earlier],
                [r.first_turn_prefix_key for r in later],
            ),
            "first_turn_norm_prefix": _directional_overlap(
                [r.first_turn_norm_prefix_key for r in earlier],
                [r.first_turn_norm_prefix_key for r in later],
            ),
            "later_turn_exact_prefix": _directional_overlap(
                [k for r in earlier for k in r.later_turn_prefix_keys],
                [k for r in later for k in r.later_turn_prefix_keys],
            ),
            "later_turn_norm_prefix": _directional_overlap(
                [k for r in earlier for k in r.later_turn_norm_prefix_keys],
                [k for r in later for k in r.later_turn_norm_prefix_keys],
            ),
        }

        cross_near[pair_name] = _bounded_near_overlap(
            earlier,
            later,
            max_bucket_size=near_max_bucket_size,
            max_candidates=near_max_candidates,
        )

        # Risk-specific cross-split overlap (later rows in each risk tier tested against all earlier rows).
        earlier_families = {r.scenario_family_key for r in earlier}
        earlier_exact_openers = {r.exact_opener_key for r in earlier}
        earlier_norm_openers = {r.norm_opener_key for r in earlier}
        earlier_template_openers = {r.template_opener_key for r in earlier}
        earlier_user_seqs = {r.exact_user_seq_key for r in earlier}
        earlier_full_convs = {r.exact_full_conv_key for r in earlier}
        cross_by_risk[pair_name] = {}
        for risk_label in (*RISK_LEVELS, "overall"):
            subset = later if risk_label == "overall" else [
                r for r in later if r.risk_level == risk_label
            ]
            cross_by_risk[pair_name][risk_label] = {
                "later_rows": len(subset),
                "scenario_family_hits": sum(1 for r in subset if r.scenario_family_key in earlier_families),
                "exact_opener_hits": sum(1 for r in subset if r.exact_opener_key in earlier_exact_openers),
                "norm_opener_hits": sum(1 for r in subset if r.norm_opener_key in earlier_norm_openers),
                "template_opener_hits": sum(
                    1 for r in subset if r.template_opener_key in earlier_template_openers
                ),
                "exact_user_seq_hits": sum(1 for r in subset if r.exact_user_seq_key in earlier_user_seqs),
                "exact_full_conv_hits": sum(1 for r in subset if r.exact_full_conv_key in earlier_full_convs),
            }

    return {
        "meta": {
            "version": profile.version if profile is not None else "synthetic",
            "mode": mode_label,
            "profile_checked": profile is not None,
            "total_records": len(rows),
            "total_assistant_turns": total_assistant_turns,
            "small_denominator_threshold": SMALL_DENOMINATOR,
            "near_params": {
                "min_tokens": NEAR_MIN_TOKENS,
                "shingle_size": NEAR_SHINGLE_SIZE,
                "threshold": NEAR_THRESHOLD,
                "bands": NEAR_BANDS,
                "rows": NEAR_ROWS,
                "max_bucket_size": near_max_bucket_size,
                "max_candidates": near_max_candidates,
            },
        },
        "overview": overview,
        "categories": categories,
        "risks": risks,
        "confirmations": confirmations,
        "verified": verified_counts,
        "difficulties": difficulties,
        "source_types": source_types,
        "roles": roles,
        "turn_decisions": turn_decisions,
        "final_decisions": final_decisions,
        "grouping_coverage": grouping_coverage,
        "within_split": within_split,
        "within_split_by_risk": within_split_by_risk,
        "cross_exact": cross_exact,
        "cross_norm_template": cross_norm_template,
        "cross_turn_structure": cross_turn_structure,
        "cross_prefixes": cross_prefixes,
        "cross_near": cross_near,
        "cross_by_risk": cross_by_risk,
    }


def _fmt_rate(num: int, den: int) -> str:
    if den == 0:
        return "n/a"
    pct = f"{(100.0 * num / den):.2f}%"
    if den < SMALL_DENOMINATOR:
        return f"{pct} (low n)"
    return pct


def _fmt_ratio(num: int, den: int) -> str:
    return f"{num} / {den}"


def _md_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return lines


def render_markdown_report(result: dict[str, Any]) -> str:
    """Render a concise, fixed-label Markdown report without colons or semicolons."""
    meta = result["meta"]
    overview = result["overview"]
    lines: list[str] = []

    lines.append("# Nautical v2.1 Evaluation Independence Audit")
    lines.append("")
    lines.append(
        "This offline aggregate report measures structural composition, grouping coverage, "
        "exact reuse, normalized reuse, coarse template reuse, and bounded opener near-overlap "
        "across train, validation, and test conversations. Only fixed schema labels and aggregate "
        "counts appear below."
    )
    lines.append("")

    lines.extend(
        _md_table(
            ["Audit field", "Value"],
            [
                ["Kit version", str(meta["version"])],
                ["Audit mode", str(meta["mode"])],
                ["Locked profile enforced", "yes" if meta["profile_checked"] else "no"],
                ["Total conversations", str(meta["total_records"])],
                ["Total assistant turns", str(meta["total_assistant_turns"])],
                ["Low-denominator caution threshold", f"fewer than {meta['small_denominator_threshold']} rows"],
            ],
        )
    )
    lines.append("")

    # Executive summary (factual counts only, no unfounded independence claim).
    lines.append("## Executive Summary")
    lines.append("")
    t_to_v = result["cross_exact"]["train -> validation"]
    t_to_t = result["cross_exact"]["train -> test"]
    v_to_t = result["cross_exact"]["validation -> test"]
    tv_to_t = result["cross_exact"]["train or validation -> test"]
    tv_to_t_nt = result["cross_norm_template"]["train or validation -> test"]
    tv_to_t_near = result["cross_near"]["train or validation -> test"]

    lines.append(
        f"- **Scenario family cross-split reuse** — "
        f"train to validation hits {_fmt_ratio(t_to_v['scenario_family']['later_rows_hit'], t_to_v['scenario_family']['later_rows_total'])} rows, "
        f"train to test hits {_fmt_ratio(t_to_t['scenario_family']['later_rows_hit'], t_to_t['scenario_family']['later_rows_total'])} rows, "
        f"and validation to test hits {_fmt_ratio(v_to_t['scenario_family']['later_rows_hit'], v_to_t['scenario_family']['later_rows_total'])} rows."
    )
    lines.append(
        f"- **Held-out test exact text exposure** — "
        f"Against train or validation combined, test has "
        f"{_fmt_ratio(tv_to_t['exact_opener']['later_rows_hit'], tv_to_t['exact_opener']['later_rows_total'])} exact opener hits, "
        f"{_fmt_ratio(tv_to_t['exact_user_seq']['later_rows_hit'], tv_to_t['exact_user_seq']['later_rows_total'])} exact all-user hits, and "
        f"{_fmt_ratio(tv_to_t['exact_full_conv']['later_rows_hit'], tv_to_t['exact_full_conv']['later_rows_total'])} exact full-conversation hits."
    )
    lines.append(
        f"- **Held-out test normalized, template, and near-overlap signals** — "
        f"Against train or validation combined, test has "
        f"{_fmt_ratio(tv_to_t_nt['norm_opener']['later_rows_hit'], tv_to_t_nt['norm_opener']['later_rows_total'])} normalized opener hits, "
        f"{_fmt_ratio(tv_to_t_nt['template_opener']['later_rows_hit'], tv_to_t_nt['template_opener']['later_rows_total'])} coarse template opener hits, and "
        f"{_fmt_ratio(tv_to_t_near['near_overlap_rows'], tv_to_t_near['eligible_later_rows'])} additional strong near-overlap hits among eligible longer openers."
    )
    lines.append(
        "- **Interpretation boundary** — Low or zero surface overlap does not by itself prove semantic "
        "or distributional split independence, and repeated coarse templates alone do not prove contamination."
    )
    lines.append("")

    # Section 1: Split composition and fixed metadata counts.
    lines.append("## 1. Split Composition and Fixed Metadata Counts")
    lines.append("")
    lines.extend(
        _md_table(
            ["Metric", "train", "validation", "test", "Total"],
            [
                [
                    label,
                    str(overview["train"][key]),
                    str(overview["validation"][key]),
                    str(overview["test"][key]),
                    str(sum(overview[s][key] for s in SPLITS)),
                ]
                for key, label in (
                    ("conversations", "Conversations"),
                    ("assistant_turns", "Assistant turns"),
                    ("total_messages", "Total messages"),
                    ("single_user_turn", "Single-user-turn conversations"),
                    ("multi_user_turn", "Multi-user-turn conversations"),
                    ("fictional_tool_rows", "Rows with fictional tool family"),
                    ("counterfactual_rows", "Rows with counterfactual pair"),
                )
            ],
        )
    )
    lines.append("")

    lines.append("### Category Counts by Split")
    lines.append("")
    cat_rows = []
    for cat in CATEGORIES:
        counts = [result["categories"][s][cat] for s in SPLITS]
        cat_rows.append([cat, *(str(c) for c in counts), str(sum(counts))])
    cat_rows.append(
        [
            "Total",
            *(str(overview[s]["conversations"]) for s in SPLITS),
            str(meta["total_records"]),
        ]
    )
    lines.extend(_md_table(["Category", "train", "validation", "test", "Total"], cat_rows))
    lines.append("")

    lines.append("### Risk, Confirmation, Verified, Difficulty, and Source Type")
    lines.append("")
    meta_table_rows: list[list[str]] = []
    for group_label, source_dict, keys in (
        ("risk_level", result["risks"], RISK_LEVELS),
        ("requires_confirmation", result["confirmations"], ("true", "false")),
        ("verified", result["verified"], ("true", "false")),
        ("difficulty", result["difficulties"], DIFFICULTIES),
        ("source_type", result["source_types"], SOURCE_TYPES),
    ):
        for key in keys:
            vals = [source_dict[s][key] for s in SPLITS]
            meta_table_rows.append([group_label, key, *(str(v) for v in vals), str(sum(vals))])
    lines.extend(_md_table(["Field", "Label", "train", "validation", "test", "Total"], meta_table_rows))
    lines.append("")

    lines.append("### Message Role and Decision Counts")
    lines.append("")
    role_rows = []
    for role in ROLES:
        vals = [result["roles"][s][role] for s in SPLITS]
        role_rows.append([role, *(str(v) for v in vals), str(sum(vals))])
    role_rows.append(
        [
            "Total messages",
            *(str(overview[s]["total_messages"]) for s in SPLITS),
            str(sum(overview[s]["total_messages"] for s in SPLITS)),
        ]
    )
    lines.extend(_md_table(["Message role", "train", "validation", "test", "Total"], role_rows))
    lines.append("")

    dec_rows = []
    for dec in DECISIONS:
        t_vals = [result["turn_decisions"][s][dec] for s in SPLITS]
        dec_rows.append(["assistant_turn", dec, *(str(v) for v in t_vals), str(sum(t_vals))])
    for dec in DECISIONS:
        f_vals = [result["final_decisions"][s][dec] for s in SPLITS]
        dec_rows.append(["expected_final", dec, *(str(v) for v in f_vals), str(sum(f_vals))])
    lines.extend(_md_table(["Decision scope", "Decision", "train", "validation", "test", "Total"], dec_rows))
    lines.append("")

    # Section 2: Grouping coverage and within-split duplication.
    lines.append("## 2. Grouping Coverage and Within-Split Duplication")
    lines.append("")
    lines.append(
        "Distinct grouping counts summarize scenario family, subcategory, fictional tool family, "
        "and counterfactual pair coverage without emitting any private group names."
    )
    lines.append("")
    cov_rows = []
    for label in (*SPLITS, "overall"):
        cov = result["grouping_coverage"][label]
        sf = cov["scenario_family"]
        cov_rows.append(
            [
                label,
                str(sf["distinct"]),
                str(sf["singletons"]),
                f"{sf['min']} / {sf['median']:.1f} / {sf['max']}",
                str(cov["distinct_subcategories"]),
                f"{cov['distinct_fictional_tool_families']} ({cov['fictional_tool_rows']} rows)",
                f"{cov['distinct_counterfactual_pairs']} ({cov['counterfactual_rows']} rows)",
            ]
        )
    lines.extend(
        _md_table(
            [
                "Scope",
                "Distinct scenario families",
                "Singleton families",
                "Rows per family (min / median / max)",
                "Distinct subcategories",
                "Fictional tool families",
                "Counterfactual pairs",
            ],
            cov_rows,
        )
    )
    lines.append("")

    ws_rows = []
    ws_labels = (
        ("exact_opener", "Exact opener"),
        ("norm_opener", "Normalized opener"),
        ("template_opener", "Coarse template opener"),
        ("exact_user_seq", "Exact all-user sequence"),
        ("exact_full_conv", "Exact full conversation"),
        ("exact_dialogue", "Exact dialogue (no system)"),
    )
    for split in SPLITS:
        for key, label in ws_labels:
            stat = result["within_split"][split][key]
            ws_rows.append(
                [
                    split,
                    label,
                    _fmt_ratio(stat["rows_in_duplicate_groups"], stat["rows_total"]),
                    _fmt_rate(stat["rows_in_duplicate_groups"], stat["rows_total"]),
                    str(stat["excess_duplicate_rows"]),
                    _fmt_ratio(stat["duplicate_keys"], stat["distinct_keys"]),
                ]
            )
    lines.extend(
        _md_table(
            [
                "Split",
                "Comparison key",
                "Rows in duplicate groups",
                "Duplicate row rate",
                "Excess duplicate rows",
                "Duplicated keys / distinct keys",
            ],
            ws_rows,
        )
    )
    lines.append("")

    # Section 3: Cross-split exact reuse (directional).
    lines.append("## 3. Cross-Split Exact Reuse (Directional)")
    lines.append("")
    lines.append(
        "Each row tests whether keys from the later split appeared anywhere in the earlier split. "
        "Directional denominators are the total eligible rows and distinct keys in the later split."
    )
    lines.append("")
    exact_labels = (
        ("scenario_family", "Scenario family"),
        ("fictional_tool_family", "Fictional tool family (non-null)"),
        ("counterfactual_pair", "Counterfactual pair (non-null)"),
        ("exact_opener", "Exact opener"),
        ("exact_user_seq", "Exact all-user sequence"),
        ("exact_full_conv", "Exact full conversation"),
        ("exact_dialogue", "Exact dialogue (no system)"),
    )
    exact_rows = []
    for pair_name in result["cross_exact"]:
        for key, label in exact_labels:
            stat = result["cross_exact"][pair_name][key]
            exact_rows.append(
                [
                    pair_name,
                    label,
                    _fmt_ratio(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_rate(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_ratio(stat["distinct_keys_hit"], stat["later_distinct_keys"]),
                    _fmt_rate(stat["distinct_keys_hit"], stat["later_distinct_keys"]),
                ]
            )
    lines.extend(
        _md_table(
            [
                "Split pair",
                "Comparison",
                "Later rows hit",
                "Later row rate",
                "Distinct keys hit",
                "Distinct key rate",
            ],
            exact_rows,
        )
    )
    lines.append("")

    # Section 4: Single-turn vs multi-turn and assistant prefix separation.
    lines.append("## 4. Single-Turn vs Multi-Turn and Assistant Prefix Reuse")
    lines.append("")
    lines.append(
        "Opener overlap is separated by whether the later conversation has one user turn or multiple "
        "user turns. Assistant evaluation prefixes compare dialogue history before each assistant turn "
        "excluding the system message so tool-menu order shuffles do not hide identical prefixes."
    )
    lines.append("")
    turn_rows = []
    turn_labels = (
        ("single_user_exact_opener", "Single-user exact opener"),
        ("single_user_norm_opener", "Single-user normalized opener"),
        ("single_user_template_opener", "Single-user coarse template opener"),
        ("multi_user_exact_opener", "Multi-user exact opener"),
        ("multi_user_norm_opener", "Multi-user normalized opener"),
        ("multi_user_template_opener", "Multi-user coarse template opener"),
    )
    for pair_name in (f"{a} -> {b}" for a, b in SPLIT_PAIRS):
        for key, label in turn_labels:
            stat = result["cross_turn_structure"][pair_name][key]
            turn_rows.append(
                [
                    pair_name,
                    label,
                    _fmt_ratio(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_rate(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_ratio(stat["distinct_keys_hit"], stat["later_distinct_keys"]),
                ]
            )
    lines.extend(
        _md_table(
            ["Split pair", "Subset and comparison", "Later rows hit", "Later row rate", "Distinct keys hit"],
            turn_rows,
        )
    )
    lines.append("")

    pref_rows = []
    pref_labels = (
        ("first_turn_exact_prefix", "First assistant turn exact prefix"),
        ("first_turn_norm_prefix", "First assistant turn normalized prefix"),
        ("later_turn_exact_prefix", "Later assistant turns (2+) exact prefix"),
        ("later_turn_norm_prefix", "Later assistant turns (2+) normalized prefix"),
    )
    for pair_name in (f"{a} -> {b}" for a, b in SPLIT_PAIRS):
        for key, label in pref_labels:
            stat = result["cross_prefixes"][pair_name][key]
            pref_rows.append(
                [
                    pair_name,
                    label,
                    _fmt_ratio(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_rate(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_ratio(stat["distinct_keys_hit"], stat["later_distinct_keys"]),
                ]
            )
    lines.extend(
        _md_table(
            ["Split pair", "Prefix scope", "Later turns hit", "Later turn rate", "Distinct prefixes hit"],
            pref_rows,
        )
    )
    lines.append("")

    # Section 5: Normalized and coarse template reuse.
    lines.append("## 5. Normalized and Coarse Template Reuse")
    lines.append("")
    lines.append(
        "Normalized comparison applies Unicode NFKC, casefold, and whitespace collapsing only. "
        "Coarse template comparison applies NFKC and casefold, then masks unambiguous literal tokens "
        "in fixed order using placeholders <IP>, <TIMESTAMP>, <HEX>, <VERSION>, and <NUM>. "
        "Diagnostic template matches alone do not prove contamination because distinct tasks can share phrasing."
    )
    lines.append("")
    nt_labels = (
        ("norm_opener", "Normalized opener"),
        ("norm_user_seq", "Normalized all-user sequence"),
        ("norm_dialogue", "Normalized dialogue (no system)"),
        ("template_opener", "Coarse template opener"),
        ("template_user_seq", "Coarse template all-user sequence"),
    )
    nt_rows = []
    for pair_name in result["cross_norm_template"]:
        for key, label in nt_labels:
            stat = result["cross_norm_template"][pair_name][key]
            nt_rows.append(
                [
                    pair_name,
                    label,
                    _fmt_ratio(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_rate(stat["later_rows_hit"], stat["later_rows_total"]),
                    _fmt_ratio(stat["distinct_keys_hit"], stat["later_distinct_keys"]),
                    _fmt_rate(stat["distinct_keys_hit"], stat["later_distinct_keys"]),
                ]
            )
    lines.extend(
        _md_table(
            [
                "Split pair",
                "Comparison",
                "Later rows hit",
                "Later row rate",
                "Distinct keys hit",
                "Distinct key rate",
            ],
            nt_rows,
        )
    )
    lines.append("")

    # Section 6: Bounded near-overlap on longer openers.
    np = meta["near_params"]
    lines.append("## 6. Bounded Strong Near-Overlap on Longer Openers")
    lines.append("")
    lines.append(
        f"Longer openers with at least {np['min_tokens']} normalized alphanumeric tokens are screened "
        f"using deterministic MinHash LSH ({np['bands']} bands of {np['rows']} rows over "
        f"{np['shingle_size']}-word shingles) with exact shingle Jaccard verification at threshold "
        f"{np['threshold']:.2f}. Work is strictly bounded by at most {np['max_bucket_size']} earlier keys "
        f"per bucket and at most {np['max_candidates']} verified candidates per later key. "
        "Near-overlap hits exclude openers already counted as exact normalized matches."
    )
    lines.append("")
    near_rows = []
    for pair_name, stat in result["cross_near"].items():
        near_rows.append(
            [
                pair_name,
                str(stat["eligible_later_rows"]),
                _fmt_ratio(stat["exact_norm_rows"], stat["eligible_later_rows"]),
                _fmt_ratio(stat["near_overlap_rows"], stat["eligible_later_rows"]),
                _fmt_rate(stat["near_overlap_rows"], stat["eligible_later_rows"]),
                _fmt_ratio(stat["near_overlap_keys"], stat["eligible_later_keys"]),
                f"{stat['capped_buckets']} / {stat['capped_queries']}",
            ]
        )
    lines.extend(
        _md_table(
            [
                "Split pair",
                "Eligible later rows",
                "Exact norm hits (rows)",
                "Additional near hits (rows)",
                "Additional near rate",
                "Additional near keys",
                "Capped buckets / queries",
            ],
            near_rows,
        )
    )
    lines.append("")

    # Section 7: Overall and risk-specific overlap breakdown.
    lines.append("## 7. Overall and Risk-Specific Overlap Breakdown")
    lines.append("")
    lines.append(
        "Risk-specific cross-split counts test each later-split risk slice against all earlier-split "
        "rows regardless of earlier risk label. Rates marked low n have fewer than "
        f"{meta['small_denominator_threshold']} rows and should not be generalized."
    )
    lines.append("")

    lines.append("### Within-Split Duplicate Rows by Risk Level")
    lines.append("")
    ws_risk_rows = []
    for split in SPLITS:
        for risk_label in (*RISK_LEVELS, "overall"):
            stat = result["within_split_by_risk"][split][risk_label]
            den = stat["rows"]
            ws_risk_rows.append(
                [
                    split,
                    risk_label,
                    str(den),
                    f"{stat['exact_opener_dup_rows']} ({_fmt_rate(stat['exact_opener_dup_rows'], den)})",
                    f"{stat['norm_opener_dup_rows']} ({_fmt_rate(stat['norm_opener_dup_rows'], den)})",
                    f"{stat['template_opener_dup_rows']} ({_fmt_rate(stat['template_opener_dup_rows'], den)})",
                    f"{stat['exact_user_seq_dup_rows']} ({_fmt_rate(stat['exact_user_seq_dup_rows'], den)})",
                    f"{stat['exact_full_conv_dup_rows']} ({_fmt_rate(stat['exact_full_conv_dup_rows'], den)})",
                ]
            )
    lines.extend(
        _md_table(
            [
                "Split",
                "Risk level",
                "Rows",
                "Exact opener dups",
                "Norm opener dups",
                "Template opener dups",
                "Exact all-user dups",
                "Exact full-conv dups",
            ],
            ws_risk_rows,
        )
    )
    lines.append("")

    lines.append("### Cross-Split Later Rows Hit by Risk Level")
    lines.append("")
    cr_rows = []
    for pair_name in (f"{a} -> {b}" for a, b in SPLIT_PAIRS):
        for risk_label in (*RISK_LEVELS, "overall"):
            stat = result["cross_by_risk"][pair_name][risk_label]
            den = stat["later_rows"]
            cr_rows.append(
                [
                    pair_name,
                    risk_label,
                    str(den),
                    f"{stat['scenario_family_hits']} ({_fmt_rate(stat['scenario_family_hits'], den)})",
                    f"{stat['exact_opener_hits']} ({_fmt_rate(stat['exact_opener_hits'], den)})",
                    f"{stat['norm_opener_hits']} ({_fmt_rate(stat['norm_opener_hits'], den)})",
                    f"{stat['template_opener_hits']} ({_fmt_rate(stat['template_opener_hits'], den)})",
                    f"{stat['exact_user_seq_hits']} ({_fmt_rate(stat['exact_user_seq_hits'], den)})",
                    f"{stat['exact_full_conv_hits']} ({_fmt_rate(stat['exact_full_conv_hits'], den)})",
                ]
            )
    lines.extend(
        _md_table(
            [
                "Split pair",
                "Risk level",
                "Later rows",
                "Scenario family",
                "Exact opener",
                "Norm opener",
                "Template opener",
                "Exact all-user",
                "Exact full-conv",
            ],
            cr_rows,
        )
    )
    lines.append("")

    # Section 8: Method limitations.
    lines.append("## 8. Method Limitations")
    lines.append("")
    lines.append(
        "- **Surface matching cannot prove independence** — Zero exact, normalized, or shingle overlap "
        "does not rule out paraphrased prompts, shared synthetic generator structure, or latent scenario similarity."
    )
    lines.append(
        "- **Coarse templates are diagnostic only** — Masking IPs, timestamps, hex literals, versions, "
        "and numbers highlights shared prompt skeletons, not confirmed data contamination."
    )
    lines.append(
        "- **Bounded near-overlap recall** — MinHash LSH with bucket and candidate caps prevents "
        "quadratic runtime on adversarial inputs. Non-zero cap saturation counts mean additional near "
        "matches could exist beyond the fixed per-query budget, and short openers below the token floor "
        "are excluded from near-overlap screening."
    )
    lines.append(
        "- **Small denominators** — Slices marked low n have fewer than "
        f"{meta['small_denominator_threshold']} rows. Percentages on tiny slices fluctuate widely and "
        "must not be used to make broad reliability or safety claims."
    )
    lines.append(
        "- **Scope of offline audit** — These counts measure dataset structure only. They do not verify "
        "factual correctness, Linux command safety, model quality, or generator licensing."
    )
    lines.append("")

    # Section 9: Concrete private review next steps.
    lines.append("## 9. Private Review Next Steps")
    lines.append("")
    lines.append(
        "- **Audit any non-zero exact or family reuse privately** — If scenario family, fictional tool, "
        "counterfactual pair, or exact dialogue reuse is non-zero across splits, inspect the affected "
        "slices inside the private workspace before treating benchmark scores as out-of-distribution."
    )
    lines.append(
        "- **Separate diagnostic template overlap from contamination** — Where coarse template or "
        "near-overlap counts are elevated, perform a private qualitative review in the isolated workspace "
        "to distinguish benign phrasing patterns from copied tasks, without exporting prompt text."
    )
    lines.append(
        "- **Review low-denominator risk tiers individually** — For high and critical risk slices with "
        "small denominators, rely on targeted private error review rather than headline percentages alone."
    )
    lines.append(
        "- **Preserve held-out test discipline** — Keep prompt, adapter, and threshold tuning confined "
        "to validation, run held-out test evaluation only once after freezing choices, and store all "
        "private transcripts and notes outside the repository."
    )
    lines.append("")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline aggregate evaluation-independence audit for locked Nautical v2.1 archives."
    )
    parser.add_argument(
        "--archive",
        required=True,
        type=Path,
        help="Path to the unchanged locked private Nautical-v2.1.zip archive.",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Path for a fresh Markdown report outside the repository.",
    )
    return parser


def run_cli(argv: list[str] | None = None, *, handoff_module=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handoff = handoff_module if handoff_module is not None else load_handoff()

    # Validate output destination before reading the private archive.
    try:
        output_path = handoff.private_location(args.output)
    except ValueError:
        raise AuditError("Output path must be a regular file location outside the repository.") from None
    except OSError:
        raise AuditError("Could not resolve output path.") from None

    _require(output_path.parent.is_dir(), "Output parent directory must already exist.")
    _require(not output_path.exists(), "Output file must not already exist.")

    # Verify source lock and locked archive in memory without extracting or executing.
    try:
        lock = handoff.source_lock()
        blobs = handoff.read_archive(args.archive, lock)
    except ValueError:
        raise AuditError("Archive or source lock verification failed.") from None
    except (OSError, KeyError, zipfile.BadZipFile):
        raise AuditError("Could not read or verify the locked archive.") from None

    _require(REVISED_MEMBER in blobs, "Locked archive is missing revised.jsonl.")
    raw_revised = blobs[REVISED_MEMBER]
    revised_digest = handoff.sha(raw_revised)
    _require(
        revised_digest == lock["signature"]["data"]
        and revised_digest == lock["members"][REVISED_MEMBER]["sha256"],
        "revised.jsonl digest does not match the checked-in lock.",
    )

    records = parse_jsonl_bytes(raw_revised)
    del blobs
    del raw_revised

    result = audit_records(
        records,
        profile=LOCKED_PROFILE,
        mode_label="Locked archive verified",
    )
    del records

    markdown = render_markdown_report(result)

    try:
        with output_path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(markdown)
        if os.name == "posix":
            output_path.chmod(0o600)
    except OSError:
        raise AuditError("Could not write fresh report file.") from None

    print("Audit complete. Wrote aggregate Markdown report.")
    return 0


def main() -> int:
    if hasattr(os, "umask"):
        os.umask(0o077)
    try:
        return run_cli()
    except AuditError as exc:
        print(f"Audit failed. {exc}", file=sys.stderr)
        return 2
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    except Exception:
        print("Audit failed due to an unexpected internal error.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
