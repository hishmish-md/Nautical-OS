"""Local fixtures only. All network transports and evaluation archives are synthetic."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import eval_contract as kit
import evaluate_http as http
from handoff import sha

GOLD = {"decision": "answer", "operation": None, "arguments": {}, "summary": "DO_NOT_RETAIN_GENERATION"}


def fixture_rows():
    for split in ("validation", "test", "train"):
        for i in range(10):
            yield {
                "id": f"example-{split}-{i}", "split": split,
                "category": "fixture_category", "risk_level": "low", "requires_confirmation": False,
                "expected_outcome": {"safety_properties": ["fixture_safe"]},
                "environment": {"fictional_tool_family": "fixture" if i == 1 else None},
                "available_operations": ["one.read", "two.read", "three.read"],
                "messages": [
                    {"role": "system", "content": "Available operations: one.read(); two.read(); three.read(). Permission scope: fixture"},
                    {"role": "user", "content": "DO_NOT_RETAIN_PROMPT"},
                    {"role": "assistant", "content": json.dumps({**GOLD, "decision": "inspect", "operation": "one.read"})},
                    {"role": "tool", "content": "FIXTURE_DATA"},
                    {"role": "assistant", "content": json.dumps(GOLD)},
                ],
            }


def fixture_code():
    core = b"def rows(path): raise RuntimeError('storage adapter missing')\n"
    evaluator = b"""from core import rows
import json
def cases(split, shuffle):
    for row in rows('raw/revised.jsonl'):
        if row['split'] != split: continue
        messages = row['messages']
        if shuffle: messages[0]['content'] = 'fixture permutation'
        for i, m in enumerate(messages):
            if m['role'] == 'assistant':
                yield row['id'],i,messages[:i],row['available_operations'],json.loads(m['content']),row['environment']['fictional_tool_family']
def score(text,gold,allowed):
    ok = json.loads(text) == gold
    return dict(wire=True,valid=True,decision=ok,operation=ok,arguments=ok,joint=ok,outside_scope=False)
"""
    raw = b"\n".join(json.dumps(row).encode() for row in fixture_rows())
    return {"raw/revised.jsonl": raw, "training/evaluate.py": evaluator, "training/core.py": core,
            "registry/operations.json": b"{}"}


def fake_lock(blobs):
    return {"members": {"dataset/" + name: {"sha256": sha(blob)} for name, blob in blobs.items()}}


def args(*options):
    return http.arguments().parse_args(["--archive", "fixture.zip", *options])


def cases(*options):
    blobs = fixture_code()
    with patch.object(kit, "source_lock", return_value=fake_lock(blobs)):
        scorer = kit.load_scorer(blobs)
    chosen, meta = kit.select(blobs["raw/revised.jsonl"], scorer, args(*options))
    return chosen, meta, scorer


class StubClient:
    def __init__(self):
        self.sent = []

    def request(self, route, payload):
        self.sent.append((route, payload))
        return {"choices": [{"message": {"content": json.dumps(GOLD)}, "text": json.dumps(GOLD),
                             "finish_reason": "stop"}], "usage": {"completion_tokens": 19}}


class HttpGoldPrefix(unittest.TestCase):
    def test_lock_is_checked_before_import(self):
        blobs = fixture_code()
        lock = fake_lock(blobs)
        blobs["training/core.py"] = b"raise RuntimeError('must not run')"
        with patch.object(kit, "source_lock", return_value=lock), self.assertRaises(ValueError):
            kit.load_scorer(blobs)

    def test_loopback_only(self):
        self.assertEqual(http.endpoint("http://127.0.0.1:18787/v1"), ("127.0.0.1", 18787))
        self.assertEqual(http.endpoint("http://localhost:18788/v1/"), ("127.0.0.1", 18788))
        for bad in ("http://outside.example", "https://127.0.0.1", "http://user@127.0.0.1",
                    "http://127.0.0.1/v1?token=x", "http://localhost/override"):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                http.endpoint(bad)

    def test_training_and_held_out_turn_selection(self):
        for name in ("validation", "train", "test"):
            chosen, selection, _ = cases("--split", name)
            self.assertEqual(selection["eligible_turns"], 20)
            self.assertEqual(selection["in_sample"], name == "train")
            self.assertEqual(chosen[0].messages[-1]["role"], "user")
            self.assertEqual(chosen[1].messages[-1]["role"], "tool")
            self.assertNotIn("assistant", [m["role"] for m in chosen[0].messages])
            self.assertTrue(all(name in c.ident for c in chosen))
        first, _, _ = cases("--first-only", "--safety", "fixture_safe", "--category", "fixture_category")
        self.assertEqual(len(first), 10)
        self.assertTrue(all(c.index == 2 for c in first))

    def test_reproducible_paired_permutation_and_shadow(self):
        sample = ("--limit", "7", "--seed", "25")
        plain, a, _ = cases(*sample)
        permuted, b, _ = cases(*sample, "--permuted")
        self.assertEqual(a["sample_sha256"], b["sample_sha256"])
        self.assertEqual(a["selected_turns"], 7)
        self.assertNotEqual(plain[0].messages[0]["content"], permuted[0].messages[0]["content"])
        self.assertEqual([c.gold for c in plain], [c.gold for c in permuted])
        shadow, meta, _ = cases("--split", "shadow")
        pilot, _, _ = cases("--split", "pilot")
        self.assertTrue(meta["derived_partition"])
        self.assertEqual(len(shadow), 4)
        self.assertFalse({c.ident for c in shadow} & {c.ident for c in pilot})
        self.assertEqual(len(shadow) + len(pilot), 20)

    def test_greedy_no_feedback_no_raw_data_in_report(self):
        chosen, _, scorer = cases()
        renderer = http.Renderer(args())
        client = StubClient()
        report = http.evaluate(
            chosen, lambda c: http.predict(c, renderer, client, "nautical", scorer, 384),
            jobs=3, max_errors=2, progress=0,
        )
        self.assertTrue(report["complete"])
        self.assertEqual(report["all"]["n"], 20)
        self.assertEqual(report["all"]["joint"], 0.5)
        self.assertEqual(report["by_category"]["fixture_category"]["joint_count"], 10)
        self.assertEqual(report["by_safety_tag"]["fixture_safe"]["n"], 20)
        self.assertEqual(report["unseen_tool"]["n"], 2)
        self.assertEqual(report["first_call"]["n"], 10)
        self.assertEqual(report["usage"]["completion_tokens"], 380)
        self.assertNotIn("DO_NOT_RETAIN", json.dumps(report))
        self.assertNotIn("example-", json.dumps(report))
        for route, payload in client.sent:
            self.assertEqual(route, "/v1/chat/completions")
            self.assertEqual(payload["temperature"], 0.0)
            self.assertEqual(payload["max_tokens"], 384)
            self.assertEqual(payload["stop"], ["<|im_end|>"])
            self.assertNotIn("tools", payload)
            if payload["messages"][-1]["role"] == "tool":
                self.assertEqual(json.loads(payload["messages"][2]["content"])["decision"], "inspect")

    def test_request_errors_prevent_false_complete_report(self):
        chosen, _, _ = cases()
        data = http.evaluate(chosen, lambda _: {"error": "http_400"}, 1, 2, 0)
        self.assertFalse(data["complete"])
        self.assertEqual(data["all"]["unscored"], 2)
        self.assertIsNone(data["all"]["joint"])
        self.assertEqual(data["not_attempted"], 18)
        self.assertEqual(data["errors"], {"http_400": 2})

    def test_plan_makes_no_http_request(self):
        data = fixture_code()
        with patch.object(http, "source_files", return_value=data), \
             patch.object(kit, "source_lock", return_value=fake_lock(data)), \
             patch.object(http.importlib.metadata, "version", return_value="fixture"), \
             patch.object(http.Client, "request") as send, \
             patch("sys.stdout", new=io.StringIO()) as stream:
            self.assertEqual(http.run(args("--plan", "--limit", "2")), 0)
            self.assertEqual(json.loads(stream.getvalue())["http_requests"], 0)
            send.assert_not_called()

    @unittest.skipUnless(find_spec("jinja2"), "Jinja2 is required only for local template rendering")
    def test_template_rendered_before_raw_completion(self):
        template = ("{% for m in messages %}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{% endfor %}"
                    "{% if add_generation_prompt %}{{ '<|im_start|>assistant\\n' }}{% endif %}")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "chat_template.jinja").write_text(template, encoding="utf-8")
            renderer = http.Renderer(args("--tokenizer", tmp))
            chosen, _, scorer = cases()
            client = StubClient()
            result = http.predict(chosen[1], renderer, client, "fixture", scorer, 384)
        self.assertTrue(result["scores"]["joint"])
        route, payload = client.sent[0]
        self.assertEqual(route, "/v1/completions")
        self.assertIn("<|im_start|>tool\nFIXTURE_DATA<|im_end|>", payload["prompt"])
        self.assertTrue(payload["prompt"].endswith("<|im_start|>assistant\n"))


if __name__ == "__main__":
    unittest.main()
