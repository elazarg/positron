"""The optional API worker emits only the usage receipt and the decision."""

import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from bench.operator import decision


class Receipts(unittest.TestCase):
    def invoke(self, response, **kwargs):
        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "test-placeholder"}),
            patch.object(
                decision.urllib.request,
                "urlopen",
                return_value=io.BytesIO(json.dumps(response).encode()),
            ),
        ):
            return decision.decide(
                {"draft": "private input"},
                "alias",
                "private instructions",
                {},
                **kwargs,
            )

    def test_usage_is_separate_from_the_action_and_safe_to_record(self):
        response = {
            "status": "completed",
            "model": "example-2026-12-20",
            "usage": {
                "input_tokens": 10,
                "output_tokens": 6,
                "total_tokens": 16,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens_details": {
                    "reasoning_tokens": 4,
                    "extra": "private output",
                },
            },
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": '{"op":"WAIT"}'}],
                }
            ],
        }
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertEqual(self.invoke(response), {"op": "WAIT"})
        record = json.loads(log.getvalue())["model_receipt"]
        self.assertEqual(
            record,
            {
                "status": "completed",
                "requested_model": "alias",
                "resolved_model": "example-2026-12-20",
                "effort": "low",
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 6,
                    "total_tokens": 16,
                    "cached_tokens": 0,
                    "reasoning_tokens": 4,
                },
            },
        )
        for text in ("private", "test-placeholder", "WAIT"):
            self.assertNotIn(text, log.getvalue())

    def test_incomplete_reply_still_records_usage_with_unknown_counts(self):
        receipts = []
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.invoke(
                {
                    "status": "incomplete",
                    "usage": {
                        "input_tokens": 2,
                        "output_tokens": -1,
                        "total_tokens": True,
                        "input_tokens_details": [],
                    },
                },
                report=receipts.append,
            )
        self.assertIsNone(receipts[0]["resolved_model"])
        self.assertEqual(
            receipts[0]["usage"],
            {
                "input_tokens": 2,
                "output_tokens": None,
                "total_tokens": None,
                "cached_tokens": None,
                "reasoning_tokens": None,
            },
        )

    def test_no_implied_usage_when_model_omits_details(self):
        receipts = []
        with self.assertRaisesRegex(ValueError, "no unique"):
            self.invoke({"status": "completed", "output": []}, report=receipts.append)
        self.assertTrue(all(value is None for value in receipts[0]["usage"].values()))
