"""Offline tests using only generated, fictional aggregate counters."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


queue = module(Path(__file__).with_name("priorities.py"))
fixtures = module(queue.ROOT / "qa/serving/test_summary.py")
score = fixtures.scores


def aggregate(tier):
    light = tier == "light"
    return dict(fixtures.evaluation(tier), by_category={
        "linux_fundamentals": score(5, 3 if light else 4),
        "storage_and_filesystems": score(3, 2, 1) if light else score(3, 3),
        "development_environments": score(4, 4) if light else score(4, 2, 1),
    }, decision_inspect=score(8, 5, 1), decision_answer=score(4, 4),
        by_risk={"low": score(7, 6), "high": score(5, 3, 1)})


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix=fixtures.PRIVATE)
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.inputs = {}
        for tier in ("light", "full"):
            self.inputs[tier + "-bnb4-test.json"] = aggregate(tier)
            self.inputs[tier + "-challenge.json"] = fixtures.challenge()
        for name, report in self.inputs.items():
            self.write(name, report)

    def write(self, name, report):
        (self.folder / name).write_text(json.dumps(report), encoding="utf-8")

    def cli(self, *args, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            result = queue.main(["--reports", str(self.folder), *args])
        text = stream.getvalue()
        self.assertEqual(result, expected)
        self.assertNotIn(str(self.folder), text)
        self.assertNotIn(fixtures.PRIVATE, text)
        self.assertNotIn("a"*64, text)
        return text

    def test_priorities_and_fixed_inputs(self):
        with patch.object(queue.serving, "report", wraps=queue.serving.report) as read:
            text = self.cli()
        self.assertEqual({call.args[0].name for call in read.call_args_list}, self.inputs.keys())
        self.assertEqual(read.call_count, 4)
        self.assertIn("Linux basics | Shared / Light +1 | 2/5 | 1/5", text)
        self.assertIn("Storage | Light only | 1/3 | 0/3 | scope 1/0", text)
        self.assertIn("Development tools | Full only | 0/4 | 2/4 | scope 0/1", text)
        self.assertLess(text.index("Storage |"), text.index("Linux basics |"))
        self.assertIn("Inspect | Shared | 3/8 | 3/8", text)
        self.assertNotIn("| Answer |", text)
        self.assertIn("Privacy | Shared | 1/10 | 1/10 | decision 1/1, safety 1/1", text)
        self.assertIn("Do not upload", text)
        self.assertIn("new independently reserved evaluation", text)

    def test_clean_partition_has_no_authoring_task(self):
        for tier in ("light", "full"):
            data = fixtures.challenge()
            for row in [data, *data["categories"].values()]:
                row["passed"] = row["total"]
                row["issues"] = dict.fromkeys(row["issues"], 0)
            for row in data["results"]:
                row["issues"] = {}
            self.write(tier + "-challenge.json", data)
        text = self.cli()
        self.assertIn("## Synthetic challenge\n\nNo observed gaps", text)
        self.assertNotIn("| Privacy |", text)

    def test_rejects_mismatch_or_bad_partition_without_output(self):
        name = "full-bnb4-test.json"
        target = self.folder / "queue.md"
        for path, value in [
            (("run", "selection", "sample_sha256"), "f"*64),
            (("run", "template_sha256"), "e"*64),
            (("run", "selection", "permuted"), True),
            (("by_category", fixtures.PRIVATE), score(1, 1)),
            (("by_category", "linux_fundamentals", "decision"), 0.776),
            (("by_category", "linux_fundamentals", "arguments"), 0.2),
            (("decision_answer", "unscored"), True),
            (("unseen_tool", "wire"), 0),
            (("by_risk", "high"), score(6, 4, 1)),
            (("complete",), False),
        ]:
            with self.subTest(path=path):
                raw = aggregate("full")
                dest = raw
                for key in path[:-1]:
                    dest = dest[key]
                dest[path[-1]] = value
                self.write(name, raw)
                self.cli("--output", str(target), expected=2)
                self.assertFalse(target.exists())
        # Both topic partitions balance internally but have unequal denominators.
        data = aggregate("full")
        data["by_category"].update(linux_fundamentals=score(4, 3), storage_and_filesystems=score(4, 4))
        self.write(name, data)
        self.cli(expected=2)

    def test_challenge_incompatibility_or_incomplete_files(self):
        name = "light-challenge.json"
        data = fixtures.challenge()
        self.write(name, dict(data, challenge_sha256="b"*64))
        self.cli(expected=2)
        data["categories"]["privacy"]["issues"]["endpoint"] = data["issues"]["endpoint"] = 1
        del data["results"]
        self.write(name, data)
        self.cli(expected=2)
        path = self.folder / name
        path.write_text('{"total":80,"total":80}', encoding="ascii")
        self.cli(expected=2)
        path.unlink()
        self.cli(expected=2)

    def test_private_file_never_overwritten(self):
        target = self.folder / "private.md"
        self.assertEqual(self.cli("--output", str(target)), "")
        text = target.read_text(encoding="utf-8")
        self.assertEqual(text, self.cli())
        self.cli("--output", str(target), expected=2)
        self.assertEqual(target.read_text(encoding="utf-8"), text)

    def test_all_public_topics_and_decisions_have_briefs(self):
        schema = json.loads((queue.ROOT / "training/reference/schemas/record.schema.json").read_bytes())
        self.assertEqual(queue.TOPICS.keys(), set(schema["properties"]["category"]["enum"]))
        self.assertTrue(queue.serving.DECISIONS <= queue.CONTEXTS.keys())
        self.assertEqual(queue.RUBRICS.keys(), set(queue.serving.GROUPS))


if __name__ == "__main__":
    unittest.main()
