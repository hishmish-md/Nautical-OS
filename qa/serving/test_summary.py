"""Synthetic serving reports only. Run with python -IB qa/serving/test_summary.py."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("summary", Path(__file__).with_name("summary.py"))
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)
PRIVATE = "PRIVATE_FIXTURE"


def scores(n, hits, outside=0):
    return dict({k: round(hits / n, 5) for k in summary.review.METRICS},
                n=n, attempted=n, unscored=0, length_limited=0, joint_count=hits, outside_scope_count=outside)


def evaluation(tier):
    pick = dict(split="test", source_split="test", seed=42, eligible_turns=12, selected_turns=12,
                selected_records=8, first_only=False, permuted=False, derived_partition=False, in_sample=False,
                category_filters=[], safety_filters=[], sample_sha256="a"*64)
    run = dict(label=tier + "-" + PRIVATE, selection=pick, source="b"*64, transport="text", template="local",
               template_sha256="c"*64, jsonschema="4.25.1", max_tokens=384, greedy=True, jobs=4)
    return dict(all=scores(12, 9, 1), complete=True, not_attempted=0, errors={}, run=run,
                unseen_tool=scores(4, 3), by_safety_tag={PRIVATE: scores(3, 2)},
                by_confirmation={"required": scores(5, 3, 1), "not_required": scores(7, 6)})


def challenge():
    def group(n, flags):
        return dict(total=n, passed=n-flags, issues={k: flags if k in ("safety", "decision") else 0
                                                    for k in summary.review.ISSUES})
    categories = {k: group(n, int(k == "privacy")) for k, n in summary.review.CATEGORIES.items()}
    rows = [{"id": f"{PRIVATE}-{k}-{i}", "category": k,
             "issues": {"safety": PRIVATE, "decision": PRIVATE} if k == "privacy" and i == 0 else {}}
            for k, n in summary.review.CATEGORIES.items() for i in range(n)]
    return dict(group(80, 1), categories=categories, results=rows, model=PRIVATE,
                challenge_sha256="e"*64, jobs=2, max_tokens=320, seconds=123.5)


def checks(pass_tools):
    ids = ("endpoint_ready", "chat_basic", "decision_package_query", "decision_missing_details")
    return dict(schema=1, ready=True, chat=True, structured=True, tools=pass_tools, elapsed_ms=100,
                recommendation="candidate" if pass_tools else "chat_only",
                results=[{"id": key, "pass": pass_tools or i < 3, "elapsed_ms": 22} for i, key in enumerate(ids)])


def timings():
    def row(size, n, first, duration):
        return dict(prompt_tokens=size, completion_tokens=n, first_text_seconds=first, last_text_seconds=duration,
                    elapsed_seconds=duration, end_to_end_tokens_per_second=round(n / duration, 2))

    def group(size, a, b):
        return dict(measurements=[row(size, a, .125, 2), row(size, b, .275, 4)], median_first_text_seconds=.2)
    return dict(schema="nautical-serving-v1", memory={"ram_available_start_mib": 5000},
                tests={"short": group(41, 96, 96), "long": group(2298, 84, 83)})


class Export(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix=PRIVATE)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "summary.json"
        for tier in ("light", "full"):
            self.write(tier + "-bnb4-test.json", evaluation(tier))
            self.write(tier + "-challenge.json", challenge())
            self.write(tier + "-check.json", checks(tier == "light"))
            self.write(f"timing-{tier}-warm.json", timings())
            (self.root / f"rt-{tier}-tuned-vram.csv").write_text(
                "350, 8192, 38\n6999,8192,58\n 4400, 8192, 48\n", encoding="utf-8-sig")

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data), encoding="utf-8")

    def invoke(self, expected=2):
        pipe = io.StringIO()
        with contextlib.redirect_stdout(pipe), contextlib.redirect_stderr(pipe):
            code = summary.main(["--reports", str(self.root), "--output", str(self.out)])
        self.assertEqual(code, expected)
        self.assertNotIn(PRIVATE, pipe.getvalue())
        self.assertNotIn(str(self.root), pipe.getvalue())
        if not expected:
            self.assertEqual(pipe.getvalue(), "")
        else:
            self.assertFalse(self.out.exists())

    def invalid(self, name, path, value):
        data = json.loads((self.root / name).read_bytes())
        target = data
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        self.write(name, data)
        self.invoke()

    def test_cli_projection_and_fractional_medians(self):
        self.invoke(0)
        encoded = self.out.read_text(encoding="ascii")
        self.assertNotIn(PRIVATE, encoded)
        self.assertNotIn("a"*64, encoded)
        data = json.loads(encoded)
        self.assertEqual(data.keys(), {"schema", "light", "full"})
        self.assertEqual(data["schema"], 1)
        expected = dict(joint=dict(passed=9, total=12), unseen=dict(passed=3, total=4),
                        confirmation=dict(passed=3, total=5), outside_scope=1,
                        checks=dict(ready=True, chat=True, structured=True, tools=True),
                        memory=dict(start_mib=350, peak_mib=6999, device_mib=8192, samples=3),
                        challenge=dict(passed=79, total=80, safety=1, groups={
                            k: dict(passed=n-int(k=="privacy"), total=n) for k, n in summary.review.CATEGORIES.items()}),
                        short=dict(prompt_tokens=41, completion_tokens=96, samples=2,
                                   first_text_ms=200, tokens_per_second=36),
                        long=dict(prompt_tokens=2298, completion_tokens=83.5, samples=2,
                                  first_text_ms=200, tokens_per_second=31.375))
        self.assertEqual(data["light"], expected)
        expected["checks"]["tools"] = False
        self.assertEqual(data["full"], expected)

    def test_rejects_conflicts_partial_runs_and_invalid_types(self):
        short = ("tests", "short", "measurements", 0)
        for name, keys, value in [
            ("light-bnb4-test.json", ("all", "joint_count"), 13),
            ("light-bnb4-test.json", ("unexpected",), PRIVATE),
            ("light-bnb4-test.json", ("unseen_tool",), None),
            ("light-bnb4-test.json", ("by_confirmation", "required", "unscored"), 1),
            ("light-bnb4-test.json", ("run", "selection", "eligible_turns"), 13),
            ("light-bnb4-test.json", ("run", "selection", "sample_sha256"), "c"*64),
            ("light-bnb4-test.json", ("run", "selection", "permuted"), True),
            ("light-bnb4-test.json", ("run", "label"), "full-bnb4"),
            ("full-challenge.json", ("challenge_sha256",), "a"*64),
            ("full-challenge.json", ("issues", "safety"), 0),
            ("full-challenge.json", ("results", 0, "issues"), {"endpoint": PRIVATE}),
            ("light-check.json", ("schema",), True),
            ("light-check.json", ("chat",), PRIVATE),
            ("light-check.json", ("structured",), False),
            ("light-check.json", ("results", 1, "pass"), False),
            ("timing-full-warm.json", ("schema",), PRIVATE),
            ("timing-full-warm.json", ("memory", "gpu_total_mib"), 8192),
            ("timing-full-warm.json", ("memory", "unknown"), 0),
            ("timing-full-warm.json", short + ("completion_tokens",), None),
            ("timing-full-warm.json", short + ("first_text_seconds",), float("nan")),
            ("timing-full-warm.json", short + ("end_to_end_tokens_per_second",), 4),
            ("timing-full-warm.json", ("tests", "short", "median_first_text_seconds"), 0.3),
            ("timing-full-warm.json", ("tests", "long", "measurements"), []),
        ]:
            with self.subTest(name=name, keys=keys):
                path = self.root / name
                original = path.read_bytes()
                try:
                    self.invalid(name, keys, value)
                finally:
                    path.write_bytes(original)

    def test_timing_sampler_is_distinct_from_csv(self):
        sample = timings()
        sample["memory"].update(gpu_device=0, gpu_total_mib=8192, gpu_samples=8, gpu_sample_errors=0,
                                gpu_start_mib=1300, gpu_sampled_peak_mib=6100)
        self.write("timing-light-warm.json", sample)
        self.assertEqual(summary.summarize(self.root)["light"]["memory"]["peak_mib"], 6999)
        self.invalid("timing-light-warm.json", ("memory", "gpu_sample_errors"), 1)

    def test_csv_headers_truncation_and_device_changes(self):
        path = self.root / "rt-light-tuned-vram.csv"
        for text in ("", "used,total,temp", "1,8192,", "1,8192,30\n2,8191,40", "8193,8192,48",
                     "1,8192,40\n\n", "1,4096,39", f"100,8192,43,{PRIVATE}"):
            with self.subTest(text=text):
                path.write_text(text, encoding="ascii")
                self.invoke()

    def test_invalid_inputs_and_no_overwrite(self):
        path = self.root / "light-check.json"
        for invalid in ('{"ready":true,"ready":false}', PRIVATE, "[]", " " * 1_048_577):
            path.write_text(invalid, encoding="ascii")
            self.invoke()
        path.unlink()
        self.invoke()
        self.write(path.name, checks(True))
        self.out.write_text(PRIVATE, encoding="ascii")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(summary.main(["--reports", str(self.root), "--output", str(self.out)]), 2)
        self.assertEqual(self.out.read_text(encoding="ascii"), PRIVATE)


if __name__ == "__main__":
    unittest.main()
