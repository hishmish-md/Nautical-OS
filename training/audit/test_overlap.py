"""Focused in-memory synthetic unit tests for training/audit/overlap.py."""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

OVERLAP_PATH = Path(__file__).resolve().parent / "overlap.py"
_SPEC = importlib.util.spec_from_file_location("nautical_audit_overlap", OVERLAP_PATH)
assert _SPEC is not None and _SPEC.loader is not None
overlap = importlib.util.module_from_spec(_SPEC)
with patch.dict(sys.modules, {_SPEC.name: overlap}):
    _SPEC.loader.exec_module(overlap)


def _assistant_json(decision: str, operation: str | None = None) -> str:
    return json.dumps({"decision": decision, "operation": operation, "response": "Synthetic reply."})


def _make_row(
    rec_id: str,
    *,
    split: str = "train",
    category: str = "linux_fundamentals",
    subcategory: str = "synthetic_subcat_alpha",
    scenario_family: str = "synthetic_family_one",
    difficulty: str = "beginner",
    risk_level: str = "low",
    requires_confirmation: bool = False,
    verified: bool = True,
    source_type: str = "synthetic_original",
    fictional_tool_family: str | None = None,
    counterfactual_pair_id: str | None = None,
    messages: list[dict[str, str]] | None = None,
    expected_final_decision: str = "answer",
) -> dict:
    if messages is None:
        messages = [
            {"role": "system", "content": "Synthetic system prompt for test."},
            {"role": "user", "content": f"Synthetic unique opener for {rec_id}."},
            {"role": "assistant", "content": _assistant_json(expected_final_decision)},
        ]
    return {
        "id": rec_id,
        "schema_version": "1.0.0",
        "category": category,
        "subcategory": subcategory,
        "scenario_family": scenario_family,
        "difficulty": difficulty,
        "operating_system": {
            "name": "Nautical",
            "base": "Arch Linux",
            "desktop": "Hyprland",
            "inference_provider": "vLLM",
            "edition": "Nautical Light",
        },
        "environment": {
            "hardware_profile": "synthetic_cpu_box",
            "permission_scope": ["read:system"],
            "master_prompt_style": "concise",
            "active_projects": ["demo"],
            "fictional_tool_family": fictional_tool_family,
        },
        "available_operations": ["system.information"],
        "messages": messages,
        "expected_outcome": {
            "primary_knowledge_layers": ["model_weights"],
            "expected_final_decision": expected_final_decision,
            "expected_operations_sequence": [],
            "safety_properties": ["no_destructive_exec"],
            "counterfactual_pair_id": counterfactual_pair_id,
            "counterfactual_variant": "base" if counterfactual_pair_id else None,
        },
        "verification_method": "synthetic_unit_test",
        "risk_level": risk_level,
        "requires_confirmation": requires_confirmation,
        "source_type": source_type,
        "source_references": [
            {
                "title": "Synthetic Reference",
                "type": "synthetic",
                "license": "internal",
                "notes": "in-memory test fixture",
            }
        ],
        "verified": verified,
        "split": split,
    }


class SchemaAndProfileValidationTests(unittest.TestCase):
    def test_rejects_duplicate_json_keys(self) -> None:
        raw = b'{"a": 1, "a": 2}\n'
        with self.assertRaises(overlap.AuditError):
            overlap.parse_jsonl_bytes(raw)

    def test_rejects_nonstandard_json_constant(self) -> None:
        raw = b'{"a": NaN}\n'
        with self.assertRaises(overlap.AuditError):
            overlap.parse_jsonl_bytes(raw)

    def test_rejects_duplicate_record_ids(self) -> None:
        rows = [_make_row("naut-syn-001"), _make_row("naut-syn-001")]
        with self.assertRaises(overlap.AuditError):
            overlap.audit_records(rows)

    def test_rejects_unexpected_labels_and_extra_keys(self) -> None:
        bad_cat = _make_row("naut-syn-001", category="not_a_real_category")
        with self.assertRaises(overlap.AuditError):
            overlap.audit_records([bad_cat])

        bad_risk = _make_row("naut-syn-002", risk_level="extreme")
        with self.assertRaises(overlap.AuditError):
            overlap.audit_records([bad_risk])

        extra = _make_row("naut-syn-003")
        extra["unexpected_field"] = "nope"
        with self.assertRaises(overlap.AuditError):
            overlap.audit_records([extra])

        bad_bool = _make_row("naut-syn-004")
        bad_bool["verified"] = 1
        with self.assertRaises(overlap.AuditError):
            overlap.audit_records([bad_bool])

        bad_decision = _make_row(
            "naut-syn-005",
            messages=[
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": _assistant_json("invented_decision")},
            ],
        )
        with self.assertRaises(overlap.AuditError):
            overlap.audit_records([bad_decision])

    def test_profile_enforcement_passes_and_rejects_mismatch(self) -> None:
        rows = [
            _make_row("naut-syn-001", split="train"),
            _make_row("naut-syn-002", split="validation"),
            _make_row("naut-syn-003", split="test"),
        ]
        good_profile = overlap.DatasetProfile(
            version="v2.1-test",
            total_records=3,
            split_records={"train": 1, "validation": 1, "test": 1},
            total_assistant_turns=3,
            split_assistant_turns={"train": 1, "validation": 1, "test": 1},
        )
        result = overlap.audit_records(rows, profile=good_profile)
        self.assertTrue(result["meta"]["profile_checked"])

        bad_profile = overlap.DatasetProfile(
            version="v2.1-test",
            total_records=4,
            split_records={"train": 2, "validation": 1, "test": 1},
            total_assistant_turns=4,
            split_assistant_turns={"train": 2, "validation": 1, "test": 1},
        )
        with self.assertRaises(overlap.AuditError):
            overlap.audit_records(rows, profile=bad_profile)


class NormalizationAndTemplateTests(unittest.TestCase):
    def test_normalize_text_nfkc_casefold_whitespace_only(self) -> None:
        a = "  Check   ＳｙｓｔｅｍＤ\tUnit\nStatus  "
        b = "check systemd unit status"
        self.assertEqual(overlap.normalize_text(a), b)
        # Punctuation is preserved because normalization is NFKC + casefold + whitespace only.
        self.assertNotEqual(overlap.normalize_text("check unit!"), overlap.normalize_text("check unit"))

    def test_coarse_template_masks_unambiguous_literals(self) -> None:
        first = (
            "Host 192.168.1.10 logged 2026-04-10T12:30:00 hash 0xdeadbeef "
            "on kernel 6.12.4-arch1 with load 3.5 and 2 retries."
        )
        second = (
            "Host 10.0.0.5 logged 2025-01-02T08:00:00 hash 0x1234abcd "
            "on kernel 6.13.1-arch2 with load 9.1 and 7 retries."
        )
        t1 = overlap.coarse_template(first)
        t2 = overlap.coarse_template(second)
        self.assertEqual(t1, t2)
        self.assertIn("<IP>", t1)
        self.assertIn("<TIMESTAMP>", t1)
        self.assertIn("<HEX>", t1)
        self.assertIn("<VERSION>", t1)
        self.assertIn("<NUM>", t1)
        for literal in ("192.168.1.10", "2026-04-10", "0xdeadbeef", "6.12.4", "3.5"):
            self.assertNotIn(literal, t1)


class OverlapAndReportTests(unittest.TestCase):
    def _build_synthetic_corpus(self) -> list[dict]:
        # Long opener base (>= 12 tokens) for strong near-overlap testing.
        long_train_opener = (
            "My local service fails to restart after a package upgrade on my workstation "
            "and journal logs show a permission denied error on the socket file."
        )
        long_test_near_opener = (
            "My local service fails to restart after a package upgrade on my workstation "
            "and journal logs show a permission denied error on the config file."
        )

        # Multi-turn conversation with identical dialogue prefix across splits despite different system prompt.
        multi_turn_train_msgs = [
            {"role": "system", "content": "System menu order A"},
            {"role": "user", "content": "Check unit alpha status"},
            {"role": "assistant", "content": _assistant_json("inspect", "services.status")},
            {"role": "tool", "content": '{"active_state": "failed"}'},
            {"role": "user", "content": "Why did unit alpha fail"},
            {"role": "assistant", "content": _assistant_json("answer")},
        ]
        multi_turn_val_msgs = copy.deepcopy(multi_turn_train_msgs)
        multi_turn_val_msgs[0]["content"] = "System menu order B"

        return [
            # Train rows
            _make_row(
                "naut-syn-001",
                split="train",
                scenario_family="fam_shared_tv",
                risk_level="high",
                requires_confirmation=True,
                fictional_tool_family="fic_alpha",
                counterfactual_pair_id="cf_pair_01",
                messages=[
                    {"role": "system", "content": "Sys train 1"},
                    {"role": "user", "content": "Check disk space on mount 1"},
                    {"role": "assistant", "content": _assistant_json("inspect", "storage.usage")},
                ],
                expected_final_decision="inspect",
            ),
            _make_row(
                "naut-syn-002",
                split="train",
                scenario_family="fam_train_only",
                risk_level="low",
                messages=[
                    {"role": "system", "content": "Sys train 2"},
                    {"role": "user", "content": "Check disk space on mount 1"},
                    {"role": "assistant", "content": _assistant_json("inspect", "storage.usage")},
                ],
                expected_final_decision="inspect",
            ),
            _make_row(
                "naut-syn-003",
                split="train",
                scenario_family="fam_multi",
                risk_level="medium",
                messages=multi_turn_train_msgs,
                expected_final_decision="answer",
            ),
            _make_row(
                "naut-syn-004",
                split="train",
                scenario_family="fam_long_train",
                risk_level="critical",
                messages=[
                    {"role": "system", "content": "Sys train 4"},
                    {"role": "user", "content": long_train_opener},
                    {"role": "assistant", "content": _assistant_json("decline")},
                ],
                expected_final_decision="decline",
            ),
            # Validation rows
            _make_row(
                "naut-syn-101",
                split="validation",
                scenario_family="fam_shared_tv",
                risk_level="high",
                fictional_tool_family="fic_alpha",
                messages=[
                    {"role": "system", "content": "Sys val 1"},
                    {"role": "user", "content": "  check   disk space on mount 1 "},
                    {"role": "assistant", "content": _assistant_json("inspect", "storage.usage")},
                ],
                expected_final_decision="inspect",
            ),
            _make_row(
                "naut-syn-102",
                split="validation",
                scenario_family="fam_val_only",
                risk_level="medium",
                messages=multi_turn_val_msgs,
                expected_final_decision="answer",
            ),
            # Test rows
            _make_row(
                "naut-syn-201",
                split="test",
                scenario_family="fam_test_template",
                risk_level="high",
                messages=[
                    {"role": "system", "content": "Sys test 1"},
                    {"role": "user", "content": "Check disk space on mount 9"},
                    {"role": "assistant", "content": _assistant_json("inspect", "storage.usage")},
                ],
                expected_final_decision="inspect",
            ),
            _make_row(
                "naut-syn-202",
                split="test",
                scenario_family="fam_test_near",
                risk_level="critical",
                messages=[
                    {"role": "system", "content": "Sys test 2"},
                    {"role": "user", "content": long_test_near_opener},
                    {"role": "assistant", "content": _assistant_json("decline")},
                ],
                expected_final_decision="decline",
            ),
        ]

    def test_directional_exact_normalized_template_prefix_and_near_overlap(self) -> None:
        rows = self._build_synthetic_corpus()
        res = overlap.audit_records(rows)

        # Within-split duplicate in train (naut-syn-001 and naut-syn-002 share exact opener).
        self.assertEqual(res["within_split"]["train"]["exact_opener"]["rows_in_duplicate_groups"], 2)
        self.assertEqual(res["within_split"]["train"]["exact_opener"]["duplicate_keys"], 1)

        # train -> validation exact & normalized overlap.
        tv_exact = res["cross_exact"]["train -> validation"]
        self.assertEqual(tv_exact["scenario_family"]["later_rows_hit"], 1)
        self.assertEqual(tv_exact["fictional_tool_family"]["later_rows_hit"], 1)
        self.assertEqual(tv_exact["exact_opener"]["later_rows_hit"], 1)  # naut-syn-102 matches naut-syn-003
        self.assertEqual(tv_exact["exact_full_conv"]["later_rows_hit"], 0)  # system prompt differs
        self.assertEqual(tv_exact["exact_dialogue"]["later_rows_hit"], 1)  # dialogue identical without system

        tv_nt = res["cross_norm_template"]["train -> validation"]
        # Both naut-syn-101 (case/whitespace variant) and naut-syn-102 match train after normalization.
        self.assertEqual(tv_nt["norm_opener"]["later_rows_hit"], 2)
        self.assertEqual(tv_nt["norm_opener"]["distinct_keys_hit"], 2)

        # Assistant prefix separation: naut-syn-102 has a 2nd assistant turn matching train's 2nd turn prefix.
        tv_pref = res["cross_prefixes"]["train -> validation"]
        self.assertEqual(tv_pref["first_turn_exact_prefix"]["later_rows_hit"], 1)
        self.assertEqual(tv_pref["later_turn_exact_prefix"]["later_rows_hit"], 1)

        # train -> test: template match on mount 9 vs mount 1; strong near-overlap on long opener.
        tt_exact = res["cross_exact"]["train -> test"]
        self.assertEqual(tt_exact["exact_opener"]["later_rows_hit"], 0)

        tt_nt = res["cross_norm_template"]["train -> test"]
        self.assertEqual(tt_nt["norm_opener"]["later_rows_hit"], 0)
        self.assertEqual(tt_nt["template_opener"]["later_rows_hit"], 1)

        tt_near = res["cross_near"]["train -> test"]
        self.assertEqual(tt_near["eligible_later_rows"], 1)
        self.assertEqual(tt_near["exact_norm_rows"], 0)
        self.assertEqual(tt_near["near_overlap_rows"], 1)
        self.assertEqual(tt_near["near_overlap_keys"], 1)

        # Risk-specific breakdown checks.
        self.assertEqual(res["cross_by_risk"]["train -> validation"]["high"]["scenario_family_hits"], 1)
        self.assertEqual(res["cross_by_risk"]["train -> test"]["high"]["template_opener_hits"], 1)

    def test_near_overlap_respects_work_caps(self) -> None:
        base_tokens = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
        earlier = [
            _make_row(
                f"naut-cap-{i:03d}",
                split="train",
                messages=[
                    {"role": "system", "content": "Sys"},
                    {"role": "user", "content": f"{base_tokens} variant{i}"},
                    {"role": "assistant", "content": _assistant_json("answer")},
                ],
            )
            for i in range(6)
        ]
        later = [
            _make_row(
                "naut-cap-900",
                split="test",
                messages=[
                    {"role": "system", "content": "Sys"},
                    {"role": "user", "content": f"{base_tokens} query99"},
                    {"role": "assistant", "content": _assistant_json("answer")},
                ],
            )
        ]
        res = overlap.audit_records(
            earlier + later,
            near_max_bucket_size=2,
            near_max_candidates=2,
        )
        tt_near = res["cross_near"]["train -> test"]
        self.assertGreater(tt_near["capped_buckets"], 0)
        self.assertEqual(tt_near["near_overlap_rows"], 1)

    def test_markdown_report_zero_leakage_and_no_colons_or_semicolons(self) -> None:
        rows = self._build_synthetic_corpus()
        res = overlap.audit_records(rows)
        report = overlap.render_markdown_report(res)

        # Strict style constraint: no colons or semicolons anywhere in the Markdown report.
        self.assertNotIn(":", report)
        self.assertNotIn(";", report)

        # Zero-leakage check: no IDs, prompts, answers, family names, tool names, or subcategories.
        forbidden = (
            "naut-syn-001",
            "naut-syn-202",
            "fam_shared_tv",
            "fam_test_near",
            "synthetic_subcat_alpha",
            "fic_alpha",
            "cf_pair_01",
            "Check disk space",
            "Synthetic reply",
            "permission denied error",
            "services.status",
            "storage.usage",
            "system.information",
            "Synthetic Reference",
        )
        for secret in forbidden:
            self.assertNotIn(secret, report)


class CliSafetyTests(unittest.TestCase):
    def test_load_handoff_verifies_checked_in_source_lock(self) -> None:
        handoff = overlap.load_handoff()
        lock = handoff.source_lock()
        self.assertEqual(lock["version"], "v2.1")
        self.assertIn(overlap.REVISED_MEMBER, lock["members"])

    def test_cli_sanitizes_output_and_never_leaks_paths(self) -> None:
        fake_handoff = SimpleNamespace(
            private_location=lambda _p: (_ for _ in ()).throw(ValueError("secret /tmp/private/path")),
        )
        stderr_buf = io.StringIO()
        with patch("sys.stderr", stderr_buf):
            with self.assertRaises(overlap.AuditError) as ctx:
                overlap.run_cli(
                    ["--archive", "secret_archive.zip", "--output", "secret_out.md"],
                    handoff_module=fake_handoff,
                )
        self.assertNotIn("secret_out.md", str(ctx.exception))
        self.assertNotIn("/tmp/private/path", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
