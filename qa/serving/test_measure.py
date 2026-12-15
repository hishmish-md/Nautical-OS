import io
import json
import unittest
from unittest.mock import patch

import measure


def event(value):
    return b"data: " + json.dumps(value).encode() + b"\n\n"


class Replies(unittest.TestCase):
    def test_usage_and_latency(self):
        buf = io.BytesIO(event({"choices": [{"delta": {"role": "assistant"}}]}) +
                         event({"choices": [{"delta": {"content": "private-text"}}]}) +
                         event({"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2}}) +
                         b"data: [DONE]\n")
        with patch.object(measure, "CLOCK", side_effect=[1, 1, 2, 2, 3, 3, 4]):
            result = measure.consume(buf, 0, 5)
        self.assertEqual(result["first_text_seconds"], 2)
        self.assertEqual(result["end_to_end_tokens_per_second"], 0.5)
        self.assertNotIn("private-text", json.dumps(result))

    def test_missing_counts(self):
        buf = io.BytesIO(event({"choices": [{"delta": {"content": "ok"}}]}) + b"data: [DONE]\n")
        result = measure.consume(buf, measure.CLOCK(), 2)
        self.assertIsNone(result["completion_tokens"])
        self.assertIsNone(result["end_to_end_tokens_per_second"])

    def test_incomplete_or_oversized(self):
        for value in (b"data: [DONE]\n", b"junk", event({"error": "x"}), b"X" * 66000):
            with self.assertRaises(ValueError):
                measure.consume(io.BytesIO(value), measure.CLOCK(), 2)

    def test_no_redirect(self):
        with patch("http.client.HTTPConnection") as http:
            response = http.return_value.getresponse.return_value.__enter__.return_value
            response.status = 302
            with self.assertRaises(ValueError):
                measure.run(8787, 10, False, 0)
            http.assert_called_once_with("127.0.0.1", 8787, timeout=10)


if __name__ == "__main__":
    unittest.main()
