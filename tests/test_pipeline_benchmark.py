"""SRS threshold boundaries and honest partial-coverage reporting."""
import unittest

from benchmark.pipeline.requirements import assess_performance, baseline_checks


class SrsThresholdTests(unittest.TestCase):
    def test_strict_time_boundaries_and_inclusive_throughput(self):
        rows = assess_performance(100000, {"bronze_rows_per_s": 5000, "sql_rules_s": 30,
            "anomaly_with_preparation_s": 60, "machine_to_proposals_s": 300})
        self.assertEqual([r["status"] for r in rows], ["PASS", "FAIL", "FAIL", "FAIL"])

    def test_no_invented_thresholds_for_larger_scales(self):
        for n in (1000000, 10000000):
            rows = assess_performance(n, {"bronze_rows_per_s": 1, "sql_rules_s": 99999,
                "anomaly_with_preparation_s": 99999, "machine_to_proposals_s": 99999})
            self.assertTrue(all(r["status"] == "REPORT_ONLY" for r in rows))

    def test_incomplete_run_does_not_pass_missing_metrics(self):
        self.assertTrue(all(r["status"] == "NOT_MEASURED" for r in assess_performance(100000, {})))

    def test_untested_accuracy_and_ui_not_reported_as_pass(self):
        checks = baseline_checks()
        for key in ("AI-CORRECTION-ACCURACY", "AI-REGRESSION", "FR-REG-01", "FR-UI-01", "NFR-SAF-05"):
            self.assertEqual(checks[key]["status"], "NOT_TESTED")


if __name__ == '__main__':
    unittest.main()
