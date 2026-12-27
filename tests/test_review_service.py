"""Tests for read-only dataset review service."""

import unittest

from copy import deepcopy
from unittest.mock import Mock, patch

from test_approval_validator import (
    mapping,
    make_spec,
)

from test_review_contract import dataset_fixture

from lakehouse.hashing import canonical_sha256
from lakehouse.review_contract import DatasetReviewRequest
from lakehouse import review_service as service


def review_fixture():

    request = dataset_fixture()

    spec = make_spec(
        mapping(decided_by="heuristic")
    ).model_dump(mode="json")

    mapping_hash = canonical_sha256(spec)

    receipt = {
        "source": request["source"],
        "batch_id": request["batch_id"],
        "batch_proposal_id": request["batch_proposal_id"],
        "dataset_id": request["dataset_id"],
        "run_id": request["proposal_run_id"],
        "mapping_sha256": mapping_hash,
        "original_mapping_sha256": "f" * 64,
    }

    entry = {
        "dataset_id": receipt["dataset_id"],
        "run_id": receipt["run_id"],
        "mapping_sha256": mapping_hash,
        "original_mapping_sha256": "f" * 64,
        "format": "csv",
        "total_rows": 100,
        "sample_rows": 10,
        "column_count": 1,
        "needs_review": 0,
        "conflicts": 0,
        "artifact": receipt,
    }

    index = {
        "source": request["source"],
        "batch_id": request["batch_id"],
        "batch_proposal_id": request["batch_proposal_id"],
        "manifest_sha256": "e" * 64,
        "dataset_count": 1,
        "datasets": [entry],
    }

    artifact = {
        "source": {
            "source": request["source"],
            "dataset_id": request["dataset_id"],
            "manifest_sha256": "e" * 64,
            "format": "csv",
            "total_rows": 100,
            "sample_rows": 10,
            "columns": ["patient_id"],
            "key": "internal/bronze.csv",
            "etag": '"internal-etag"',
        },
        "mapping_spec": spec,
        "mapping_sha256": mapping_hash,
        "profile": {
            "sample_values": ["SENSITIVE_TEST_VALUE"],
        },
        "privacy": {
            "profile_minimized": True,
        },
    }

    request["proposal_mapping_sha256"] = mapping_hash

    return index, entry, artifact, request


class ReviewServiceTests(unittest.TestCase):

    def setUp(self):

        self.s3 = Mock()

        (
            self.index,
            self.entry,
            self.artifact,
            self.request,
        ) = review_fixture()

        self.read_index = self.start_patch(
            service.publication,
            "read_published_index",
            side_effect=lambda *args: deepcopy(self.index),
        )

        self.read_artifact = self.start_patch(
            service.storage,
            "read_mapping_artifact",
            side_effect=lambda *args: deepcopy(self.artifact),
        )

    def start_patch(self, obj, name, **kwargs):

        patcher = patch.object(obj, name, **kwargs)
        result = patcher.start()
        self.addCleanup(patcher.stop)

        return result

    def get_review(self, dataset_id="file-0001"):

        return service.get_dataset_review(
            self.s3,
            self.index["source"],
            self.index["batch_id"],
            self.index["batch_proposal_id"],
            dataset_id,
        )

    def reject(self, expected):

        with self.assertRaisesRegex(
            (ValueError, RuntimeError),
            expected,
        ):
            self.get_review()

    def test_E01_valid_dataset(self):

        result = self.get_review()

        self.assertEqual(
            result["dataset_id"],
            "file-0001",
        )

        self.assertEqual(
            result["status"],
            "PENDING_REVIEW",
        )

        self.assertEqual(
            len(result["columns"]),
            1,
        )

        self.assertFalse(
            result["columns"][0]["confirmed"]
        )

    def test_E02_dataset_not_found(self):

        with self.assertRaises(
            service.ReviewDatasetNotFoundError
        ):
            self.get_review("file-9999")

        self.read_artifact.assert_not_called()

    def test_E03_unpublished_proposal(self):

        self.read_index.side_effect = RuntimeError(
            "Proposal not published"
        )

        self.reject("Proposal not published")

    def test_E04_duplicate_dataset(self):

        self.index["datasets"].append(
            deepcopy(self.entry)
        )

        self.index["dataset_count"] = 2

        self.reject("Duplicate dataset identity")

    def test_E05_dataset_count_mismatch(self):

        self.index["dataset_count"] = 2

        self.reject("Proposal dataset count")

    def test_E06_receipt_run_id_mismatch(self):

        self.entry["artifact"]["run_id"] = "a" * 32

        self.reject("Review receipt run_id")

        self.read_artifact.assert_not_called()

    def test_E07_receipt_hash_mismatch(self):

        self.entry["artifact"]["mapping_sha256"] = (
            "a" * 64
        )

        self.reject("Review receipt mapping_sha256")

    def test_E08_invalid_artifact(self):

        self.read_artifact.side_effect = RuntimeError(
            "Artifact identity mismatch"
        )

        self.reject("Artifact identity mismatch")

    def test_E09_manifest_hash_mismatch(self):

        self.artifact["source"]["manifest_sha256"] = (
            "a" * 64
        )

        self.reject("Review artifact manifest_sha256")

    def test_E10_column_count_mismatch(self):

        self.entry["column_count"] = 2

        self.reject("Review column count")

    def test_E11_duplicate_mapping_column(self):

        rows = self.artifact["mapping_spec"]["mappings"]

        rows.append(deepcopy(rows[0]))

        self.entry["column_count"] = 2

        self.reject("Duplicate mapping column")

    def test_E12_current_review(self):

        request = DatasetReviewRequest.model_validate(
            self.request
        )

        service.require_current_review(
            request,
            self.index,
            self.entry,
        )

    def test_E13_stale_review(self):

        request = DatasetReviewRequest.model_validate(
            self.request
        )

        request.proposal_run_id = "a" * 32

        with self.assertRaises(
            service.StaleReviewError
        ):
            service.require_current_review(
                request,
                self.index,
                self.entry,
            )

    def test_E14_privacy_projection(self):

        result = self.get_review()

        self.assertNotIn("profile", result)
        self.assertNotIn("artifact", result)
        self.assertNotIn("key", result)
        self.assertNotIn("etag", result)

        self.assertNotIn(
            "SENSITIVE_TEST_VALUE",
            str(result),
        )

        self.assertNotIn(
            "explanation",
            result["columns"][0],
        )

        self.assertIn(
            "gender_map",
            result["columns"][0],
        )

        self.assertIn(
            "proposal_mapping_sha256",
            result,
        )

    def test_E15_storage_access_count(self):

        self.get_review()

        self.read_index.assert_called_once()
        self.read_artifact.assert_called_once()

        self.s3.put_object.assert_not_called()
        self.s3.get_object.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
