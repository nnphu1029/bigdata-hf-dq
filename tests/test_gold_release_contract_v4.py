import unittest

from lakehouse.validation_contract_v4 import digest
from lakehouse.gold_release_contract_v4 import (
    build_release_plan,
)


class TestGoldRelease(unittest.TestCase):

    def setUp(self):

        self.a = {
            "status": "ASSESSED",
            "passed": True,
            "release_ready": True,
            "release_blockers": [],
            "review_status": "OPEN",
            "pending_edits": 0,
            "cdm_mutations": 0,
            "total_people": 100,
            "eligible_people": 95,
            "excluded_people": 5,
            "population_errors": 0,
            "threshold": 90,
            "partial": False,
            "allow_partial": False,
            "source": "vn_hospital",
            "batch_id": "a" * 32,
            "approval_id": "b" * 32,
            "attempt_id": "c" * 32,
            "correction_run_id": "d" * 32,
            "dq_run_id": "e" * 32,
            "assessment_id": "f" * 32,
        }

        self.a["review_snapshot_key"] = (
            "gold_preparation_v4/"
            f"batch_id={self.a['batch_id']}/"
            f"assessment_id={self.a['assessment_id']}/"
            "review/manifest.json"
        )

        for name in (
            "dq_manifest_sha256",
            "silver_publication_sha256",
            "contract_sha256",
            "review_snapshot_sha256",
            "review_sha256",
        ):
            self.a[name] = "a" * 64

    def approve(self, **changes):

        args = {
            "assessment_sha256": digest(self.a),
            "release_id": "1" * 32,
            "reviewer": "reviewer",
            "reason": "Verified release summary",
            "confirmed": True,
            "expected_count": 95,
            "expected_threshold": 90,
        }

        args.update(changes)

        return build_release_plan(self.a, **args)

    def test_valid(self):
        self.assertEqual(
            self.approve()["status"], "APPROVED",
        )

    def test_stale(self):
        with self.assertRaises(ValueError):
            self.approve(assessment_sha256="0" * 64)

    def test_unconfirmed(self):
        with self.assertRaises(ValueError):
            self.approve(confirmed=False)

    def test_changed_count(self):
        with self.assertRaises(ValueError):
            self.approve(expected_count=94)

    def test_changed_threshold(self):
        with self.assertRaises(ValueError):
            self.approve(expected_threshold=80)

    def test_blocked(self):
        self.a["release_ready"] = False
        with self.assertRaises(ValueError):
            self.approve()

    def test_partial(self):
        self.a["partial"] = True
        self.a["allow_partial"] = True

        with self.assertRaises(ValueError):
            self.approve()

        self.assertEqual(
            self.approve(accept_partial=True)["status"],
            "APPROVED",
        )

    def test_population_error(self):
        self.a["population_errors"] = 1
        with self.assertRaises(ValueError):
            self.approve()


if __name__ == "__main__":
    unittest.main()
