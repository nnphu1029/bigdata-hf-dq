"""Metric corruption tests and real-client token accounting, no external APIs."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch
import httpx

from agent.correction.llm import CorrectionLLM
from agent.correction.models import FixOp, Proposal
from benchmark.correction.fixtures import oracle_case, score_proposals, table_counts


class CorrectionOracleTests(unittest.TestCase):
    def setUp(self):
        self.truth = {"cdm_counts": table_counts(1000), "expected_operations": 2}
        self.seed, self.period = 42, 20
        self.rid = next(i for i in range(1, 251) if
                        (c := oracle_case("measurement", i, 42, 20)) and c.rule == "MEASUREMENT_RANGE_ORDER")

    def score(self, ops):
        return score_proposals([Proposal("g", "MEASUREMENT_RANGE_ORDER", "measurement", "test", ops=ops)],
                               self.truth, self.seed, self.period)

    def test_partial_swap_has_half_recall(self):
        score = self.score([FixOp("update", "measurement", self.rid, "range_low", "80", "20")])
        self.assertEqual(score["operation_precision"], 1)
        self.assertEqual(score["operation_recall"], 0.5)
        self.assertEqual(score["missed_operations"], 1)

    def test_wrong_old_new_duplicate_and_clean_target_are_not_correct(self):
        correct = FixOp("update", "measurement", self.rid, "range_low", "80", "20")
        clean_id = next(i for i in range(1, 251) if oracle_case("measurement", i, 42, 20) is None)
        score = self.score([correct, correct,
                            FixOp("update", "measurement", self.rid, "range_high", "20", "90"),
                            FixOp("update", "measurement", clean_id, "range_low", "20", "0")])
        self.assertEqual(score["correct_operations"], 1)
        self.assertEqual(score["incorrect_operations"], 3)
        self.assertEqual(score["clean_target_operations"], 1)

    def test_manual_targets_must_abstain(self):
        rid = next(i for i in range(1, 251) if
                   (c := oracle_case("measurement", i, 42, 20)) and not c.expected)
        score = self.score([FixOp("update", "measurement", rid, "value_as_number", None, "42")])
        self.assertEqual(score["manual_target_operations"], 1)
        self.assertEqual(score["correct_operations"], 0)

    def test_counts_preserve_total_for_uneven_sizes(self):
        self.assertEqual(sum(table_counts(1003).values()), 1003)
        self.assertGreaterEqual(table_counts(1003)["person"], table_counts(1003)["drug_exposure"])


class CorrectionUsageTests(unittest.TestCase):
    def test_gemini_retry_and_provider_token_accounting(self):
        request = httpx.Request("POST", "https://example.test")
        responses = [httpx.Response(429, request=request), httpx.Response(200, request=request, json={
            "candidates": [{"content": {"parts": [{"text": '{"explanation":"ok","ops":[]}'}]}}],
            "usageMetadata": {"promptTokenCount": 17, "candidatesTokenCount": 8, "totalTokenCount": 29}})]
        context = MagicMock()
        context.__enter__.return_value.post.side_effect = responses
        client = CorrectionLLM("google_ai_studio", "fixture-model", "not-a-real-key")
        with patch("agent.correction.llm.httpx.Client", return_value=context), patch("agent.correction.llm.time.sleep"):
            advice = client.advise(rule_id="R", table="measurement", description="test", samples=[], draft={}, columns=[])
        self.assertEqual(advice.explanation, "ok")
        self.assertEqual([r["status_code"] for r in client.request_metrics], [429, 200])
        self.assertIsNone(client.request_metrics[0]["input_tokens"])
        self.assertEqual(client.request_metrics[1]["input_tokens"], 17)
        self.assertEqual(client.request_metrics[1]["output_tokens"], 8)
        # Total can include thinking tokens; do not fabricate it as input+output.
        self.assertEqual(client.request_metrics[1]["total_tokens"], 29)
        self.assertNotIn("not-a-real-key", str(client.request_metrics))

    def test_network_failure_records_all_attempts_without_credentials(self):
        context = MagicMock()
        context.__enter__.return_value.post.side_effect = httpx.ConnectError("opaque failure")
        client = CorrectionLLM("google_ai_studio", "fixture-model", "not-a-real-key")
        with patch("agent.correction.llm.httpx.Client", return_value=context), patch("agent.correction.llm.time.sleep"):
            with self.assertRaises(httpx.ConnectError):
                client._complete("private prompt")
        self.assertEqual(len(client.request_metrics), 3)
        self.assertTrue(all(c["error_type"] == "ConnectError" for c in client.request_metrics))
        self.assertNotIn("private prompt", str(client.request_metrics))


if __name__ == "__main__":
    unittest.main()
