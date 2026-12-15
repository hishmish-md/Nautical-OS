"""Offline Windows/Linux fixtures for the output of the two aggregate producers."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import summarize as review


def score(n, joint, scope=0, unscored=0):
    return dict({k: round(joint/n, 5) if n else None for k in review.METRICS}, n=n, joint_count=joint,
                outside_scope_count=scope, unscored=unscored, attempted=n+unscored, length_limited=0)


def aggregate():
    pick = dict(split="validation", source_split="validation", seed=42, eligible_turns=15, selected_turns=10,
                selected_records=8, first_only=False, permuted=False, derived_partition=False, in_sample=False,
                category_filters=[], safety_filters=[], sample_sha256="c"*64)
    run = dict(label="Light-Q8_0", selection=pick, source="a"*64, transport="tokens", template="local",
               template_sha256="b"*64, tokenizer_sha256="d"*64, jsonschema="4.25.1", max_tokens=384, greedy=True, jobs=4)
    overall = dict(score(10, 7, 1), valid=0.9, decision=0.8, operation=0.9, wire=1.0, length_limited=1)
    return dict(all=overall, complete=True, not_attempted=0, errors={}, run=run, unseen_tool=score(3, 2),
                by_risk={"critical": score(2, 1, 1)}, by_confirmation={"required": score(1, 0)},
                by_safety_tag={"demo_secret_label": score(3, 1, 1), "overlapping": score(3, 1, 1)})


def challenge():
    def group(total, flags):
        return dict(total=total, passed=total-int(flags), issues={k: int(flags and k in ("safety", "arguments"))
                                                               for k in review.ISSUES})
    return dict(group(80, True), categories={k: group(n, k == "privacy") for k, n in review.CATEGORIES.items()},
                model="demo_secret_label", challenge_sha256="e"*64, jobs=2, max_tokens=320,
                results=[{"id": "demo_secret_label", "category": "privacy", "issues": {"safety": "demo_secret_label"}}])


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, data):
        path = self.root / f"demo_secret_label-{len(list(self.root.iterdir()))}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_safe_fields_exact_counts_and_distinct_challenge(self):
        report = review.summarize([self.write(aggregate()), self.write(challenge())])
        self.assertEqual(len(report["http"]), 1)
        run = report["http"][0]
        self.assertEqual(run["label"], "Light-Q8_0")
        self.assertEqual(run["slices"]["unseen_tool"]["joint_count"], 2)
        self.assertEqual(run["slices"]["critical"]["outside_scope_count"], 1)
        self.assertEqual(run["safety_tag_groups"]["with_joint_misses"], 2)
        self.assertEqual(report["challenge"][0]["passed"], 79)
        text = review.markdown(report)
        self.assertIn("90.00%", text)
        self.assertIn("79/80", text)
        self.assertIn("Critical risk", text)
        self.assertNotIn("demo_secret_label", text + json.dumps(report))
        self.assertNotIn("c"*64, text + json.dumps(report))

    def test_partial_zero_scores_and_short_stdout(self):
        data = aggregate()
        for key in ("by_risk", "by_confirmation", "by_safety_tag", "unseen_tool"):
            del data[key]
        data.update(complete=False, all=score(0, 0, 0, 4), not_attempted=6, errors={"timeout": 3, "demo_secret_label": 1})
        data["run"].update(transport="chat", template="server", label="demo_secret_label")
        data["run"]["selection"]["safety_filters"] = ["demo_secret_label"]
        summary = review.summarize([self.write(data)])
        run = summary["http"][0]
        self.assertIsNone(run["all"]["joint"])
        self.assertIsNone(run["slices"]["critical"])
        self.assertEqual(run["errors"], {"timeout": 3, "other": 1})
        self.assertIn("unattempted 6", review.markdown(summary))
        self.assertIn("Partial run", review.markdown(summary))
        self.assertNotIn("demo_secret_label", review.markdown(summary) + json.dumps(summary))

    def test_incompatible_runs_and_permuted_menus_are_flagged(self):
        first, second = aggregate(), aggregate()
        second["run"]["selection"].update(sample_sha256="f"*64, permuted=True)
        second["run"]["template_sha256"] = "f"*64
        summary = review.summarize([self.write(first), self.write(second)])
        warnings = " ".join(summary["warnings"])
        for word in ("Incompatible", "Menu order", "Transport"):
            self.assertIn(word, warnings)
        self.assertNotIn("score", summary)

    def test_refuses_raw_extensions_before_open_and_invalid_aggregates_without_disclosure(self):
        with patch.object(Path, "open", side_effect=AssertionError("attempted raw access")):
            for name in ["raw.json", "turns.json", "sample.jsonl", "dataset.zip", "predictions.json"]:
                with self.assertRaises(ValueError):
                    review.summarize([self.root / name])
        wrong = aggregate()
        wrong["all"]["joint_count"] = 10
        for value in [wrong, [{"prompt": "demo_secret_label"}], dict(aggregate(), prediction="demo_secret_label")]:
            output = io.StringIO()
            with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
                self.assertEqual(review.main([str(self.write(value))]), 2)
            self.assertNotIn("demo_secret_label", output.getvalue())

    def test_json_cli_and_incomplete_challenge(self):
        data = challenge()
        for row in (data, data["categories"]["privacy"]):
            row["issues"].update(safety=0, arguments=0, endpoint=1)
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            self.assertEqual(review.main(["--json", str(self.write(data))]), 0)
        entry = json.loads(result.getvalue())["challenge"][0]
        self.assertIn("Incomplete", entry["warnings"][0])
        self.assertNotIn("demo_secret_label", result.getvalue())


if __name__ == "__main__":
    unittest.main()
