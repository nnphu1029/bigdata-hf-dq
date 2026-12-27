"""Batch approval verification tests with mocked storage."""

import unittest

from copy import deepcopy
from unittest.mock import Mock, patch

from test_approval_validator import mapping, make_spec

from lakehouse.approval_contract import DatasetApproval
from lakehouse.hashing import canonical_sha256
from lakehouse import approval_verification as verification


class ApprovalVerificationTests(unittest.TestCase):

    def setUp(self):

        self.s3 = Mock()

        self.source = "hospital_a"
        self.batch_id = "a" * 32
        self.proposal_id = "b" * 32
        self.approval_id = "c" * 32

        self.manifest = {
            "schema_version": 3,
            "source": self.source,
            "batch_id": self.batch_id,
            "dataset_count": 2,
            "total_records": 200,
            "datasets": [],
        }

        for i in (1, 2):

            key = (
                f"raw/source={self.source}/"
                f"batch_id={self.batch_id}/"
                f"file-{i:04d}.csv"
            )

            self.manifest["datasets"].append({
                "dataset_id": f"file-{i:04d}",
                "key": key,
                "source_key": key,
                "format": "csv",
                "etag": f'"etag-{i}"',
                "version_id": f"version-{i}",
                "sha256": str(i) * 64,
                "size_bytes": 1024,
                "records": 100,
                "columns": ["patient_id"],
            })

        self.artifacts = {}
        self.approvals = []

        self.index = {
            "source": self.source,
            "batch_id": self.batch_id,
            "batch_proposal_id": self.proposal_id,
            "manifest_version": 3,
            "status": "PENDING_REVIEW",
            "datasets": [],
        }

        self.build_fixtures()

        self.load_manifest = self.start_patch(
            verification.bronze_reader,
            "load_batch",
            side_effect=lambda *args: deepcopy(self.manifest),
        )

        self.read_index = self.start_patch(
            verification.mapping_publication,
            "read_published_index",
            side_effect=lambda *args: deepcopy(self.index),
        )

        self.read_artifact = self.start_patch(
            verification.mapping_storage,
            "read_mapping_artifact",
            side_effect=lambda s3, receipt: deepcopy(
                self.artifacts[receipt["dataset_id"]]
            ),
        )

        self.verify_object = self.start_patch(
            verification.bronze_reader,
            "verify_dataset",
        )

    def start_patch(self, obj, name, **kwargs):

        patcher = patch.object(obj, name, **kwargs)

        result = patcher.start()

        self.addCleanup(patcher.stop)

        return result

    def build_fixtures(self):

        self.manifest_hash = canonical_sha256(
            self.manifest
        )

        self.approvals.clear()
        self.artifacts.clear()
        self.index["datasets"].clear()

        self.index["manifest_sha256"] = (
            self.manifest_hash
        )

        self.index["dataset_count"] = len(
            self.manifest["datasets"]
        )

        for dataset in self.manifest["datasets"]:

            dataset_id = dataset["dataset_id"]

            spec = make_spec(
                mapping(decided_by="heuristic")
            ).model_dump(mode="json")

            mapping_hash = canonical_sha256(spec)

            bronze = verification.bronze_identity(
                dataset
            ).model_dump(mode="json")

            receipt = {
                "source": self.source,
                "batch_id": self.batch_id,
                "batch_proposal_id": self.proposal_id,
                "dataset_id": dataset_id,
                "run_id": "d" * 32,
                "mapping_sha256": mapping_hash,
                "original_mapping_sha256": "e" * 64,
            }

            self.index["datasets"].append({
                "dataset_id": dataset_id,
                "run_id": receipt["run_id"],
                "mapping_sha256": mapping_hash,
                "original_mapping_sha256": "e" * 64,
                "artifact": receipt,
            })

            self.artifacts[dataset_id] = {
                "source": {
                    **bronze,
                    "source": self.source,
                    "dataset_id": dataset_id,
                    "manifest_sha256": self.manifest_hash,
                },
                "mapping_spec": deepcopy(spec),
            }

            self.approvals.append(
                DatasetApproval.model_validate({
                    "source": self.source,
                    "batch_id": self.batch_id,
                    "batch_proposal_id": self.proposal_id,
                    "approval_id": self.approval_id,
                    "manifest_sha256": self.manifest_hash,
                    "dataset_id": dataset_id,
                    "proposal_run_id": receipt["run_id"],
                    "bronze": bronze,
                    "original_mapping_sha256": "e" * 64,
                    "proposal_mapping_sha256": mapping_hash,
                    "approved_mapping_sha256": mapping_hash,
                    "mapping_spec": deepcopy(spec),
                })
            )

    def verify(self):

        return verification.verify_batch_approvals(
            self.s3,
            self.approvals,
        )

    def reject(self, expected):

        with self.assertRaisesRegex(
            (ValueError, RuntimeError),
            expected,
        ):
            self.verify()

    def test_C01_single_dataset(self):

        self.manifest["datasets"].pop()
        self.manifest["dataset_count"] = 1
        self.manifest["total_records"] = 100

        self.build_fixtures()

        result = self.verify()

        self.assertEqual(result["verified_datasets"], 1)
        self.assertEqual(result["total_rows"], 100)

    def test_C02_multiple_datasets(self):

        result = self.verify()

        self.assertEqual(result["status"], "VERIFIED")
        self.assertEqual(result["verified_datasets"], 2)
        self.assertEqual(result["total_rows"], 200)

    def test_C03_empty_approval(self):

        self.approvals.clear()

        self.reject("Empty batch approval")

    def test_C04_duplicate_dataset(self):

        self.approvals.append(
            self.approvals[0].model_copy(deep=True)
        )

        self.reject("Duplicate dataset approval")

    def test_C05_missing_dataset(self):

        self.approvals.pop()

        self.reject("Approved dataset set")

    def test_C06_extra_dataset(self):

        extra = self.approvals[0].model_copy(deep=True)
        extra.dataset_id = "file-9999"

        self.approvals.append(extra)

        self.reject("Approved dataset set")

    def test_C07_different_batch(self):

        self.approvals[1].batch_id = "f" * 32

        self.reject("Batch approval batch_id")

    def test_C08_different_proposal(self):

        self.approvals[1].batch_proposal_id = "f" * 32

        self.reject("Batch approval batch_proposal_id")

    def test_C09_different_manifest(self):

        self.approvals[1].manifest_sha256 = "f" * 64

        self.reject("Batch approval manifest_sha256")

    def test_C10_index_manifest_mismatch(self):

        self.index["manifest_sha256"] = "f" * 64

        self.reject("Proposal manifest hash")

    def test_C11_manifest_version_mismatch(self):

        self.index["manifest_version"] = 2

        self.reject("Manifest version")

    def test_C12_unpublished_proposal(self):

        self.read_index.side_effect = RuntimeError(
            "Proposal not published"
        )

        self.reject("Proposal not published")

    def test_C13_corrupted_artifact(self):

        self.read_artifact.side_effect = RuntimeError(
            "Artifact identity mismatch"
        )

        self.reject("Artifact identity mismatch")

    def test_C14_run_id_mismatch(self):

        self.approvals[0].proposal_run_id = "f" * 32

        self.reject("Proposal receipt run_id")

    def test_C15_mapping_hash_mismatch(self):

        self.approvals[0].proposal_mapping_sha256 = (
            "f" * 64
        )

        self.reject("Proposal receipt mapping_sha256")

    def test_C16_bronze_key_mismatch(self):

        self.approvals[0].bronze.key = "invalid.csv"

        self.reject("Approved Bronze identity")

    def test_C17_bronze_etag_mismatch(self):

        self.approvals[0].bronze.etag = '"invalid"'

        self.reject("Approved Bronze identity")

    def test_C18_bronze_version_mismatch(self):

        self.approvals[0].bronze.version_id = "invalid"

        self.reject("Approved Bronze identity")

    def test_C19_bronze_sha256_mismatch(self):

        self.approvals[0].bronze.sha256 = "f" * 64

        self.reject("Approved Bronze identity")

    def test_C20_row_count_mismatch(self):

        self.approvals[0].bronze.total_rows = 999

        self.reject("Approved Bronze identity")

    def test_C21_source_schema_mismatch(self):

        self.approvals[0].bronze.columns = ["wrong_id"]

        self.reject("Approved Bronze identity")

    def test_C22_bronze_object_changed(self):

        self.verify_object.side_effect = RuntimeError(
            "Bronze ETag changed"
        )

        self.reject("Bronze ETag changed")

    def test_C23_manifest_changed_during_verification(self):

        changed = deepcopy(self.manifest)
        changed["datasets"][0]["etag"] = '"changed"'

        self.load_manifest.side_effect = [
            deepcopy(self.manifest),
            changed,
        ]

        self.reject("Final Bronze manifest hash")

    def test_C24_mapping_mutated_after_validation(self):

        self.approvals[0].mapping_spec.mappings[
            0
        ].confidence = 0.1

        self.reject("Approved mapping hash mismatch")

    def test_C25_metadata_access_count(self):

        self.verify()

        self.assertEqual(self.read_index.call_count, 1)
        self.assertEqual(self.load_manifest.call_count, 2)
        self.assertEqual(self.read_artifact.call_count, 2)
        self.assertEqual(self.verify_object.call_count, 2)

        self.s3.get_object.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
