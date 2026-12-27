"""Tests for multi-dataset approval candidate construction."""

import unittest

from copy import deepcopy
from unittest.mock import Mock, patch

from test_review_service import review_fixture
from test_review_contract import batch_fixture

from lakehouse.hashing import canonical_sha256
from lakehouse.review_contract import BatchReviewRequest
from lakehouse import approval_builder as builder


class ApprovalBuilderTests(unittest.TestCase):

    def setUp(self):

        self.s3 = Mock()

        (
            self.index,
            self.entry,
            self.artifact,
            self.request,
        ) = review_fixture()

        self.manifest = {
            "schema_version": 3,
            "source": self.index["source"],
            "batch_id": self.index["batch_id"],
            "dataset_count": 1,
            "total_records": 100,
            "datasets": [],
        }

        self.index["manifest_version"] = 3

        self.artifacts = {}
        self.reviews = []

        self.add_dataset("file-0001")
        self.refresh_manifest()

        self.read_index = self.start_patch(
            builder,
            "load_review_index",
            side_effect=lambda *args: (
                self.index,
                {
                    row["dataset_id"]: row
                    for row in self.index["datasets"]
                },
            ),
        )

        self.read_manifest = self.start_patch(
            builder.bronze_reader,
            "load_batch",
            side_effect=lambda *args: deepcopy(
                self.manifest
            ),
        )

        self.read_artifact = self.start_patch(
            builder,
            "load_review_artifact",
            side_effect=lambda s3, index, entry:
                deepcopy(
                    self.artifacts[entry["dataset_id"]]
                ),
        )

        self.verify_dataset = self.start_patch(
            builder,
            "_verify_loaded_dataset_approval",
        )

    def start_patch(self, obj, name, **kwargs):

        patcher = patch.object(obj, name, **kwargs)
        result = patcher.start()
        self.addCleanup(patcher.stop)

        return result

    def add_dataset(self, dataset_id):

        entry = deepcopy(self.entry)
        artifact = deepcopy(self.artifact)
        request = deepcopy(self.request)

        entry["dataset_id"] = dataset_id
        entry["artifact"]["dataset_id"] = dataset_id

        request["dataset_id"] = dataset_id

        key = (
            f"raw/source={self.index['source']}/"
            f"batch_id={self.index['batch_id']}/"
            f"{dataset_id}.csv"
        )

        dataset = {
            "dataset_id": dataset_id,
            "key": key,
            "source_key": key,
            "format": "csv",
            "etag": '"example-etag"',
            "version_id": None,
            "sha256": "f" * 64,
            "size_bytes": 1024,
            "records": 100,
            "columns": ["patient_id"],
        }

        artifact["source"].update({
            "dataset_id": dataset_id,
            "bucket": "bronze",
            "key": key,
            "etag": dataset["etag"],
            "version_id": None,
            "sha256": dataset["sha256"],
        })

        if not self.reviews:
            self.index["datasets"] = []

        self.index["datasets"].append(entry)
        self.artifacts[dataset_id] = artifact
        self.reviews.append(request)
        self.manifest["datasets"].append(dataset)

    def refresh_manifest(self):

        count = len(self.manifest["datasets"])

        self.manifest["dataset_count"] = count
        self.manifest["total_records"] = count * 100

        self.index["dataset_count"] = len(
            self.index["datasets"]
        )

        digest = canonical_sha256(self.manifest)

        self.index["manifest_sha256"] = digest

        for artifact in self.artifacts.values():

            artifact["source"][
                "manifest_sha256"
            ] = digest

        self.payload = batch_fixture(
            manifest_sha256=digest,
            datasets=deepcopy(self.reviews),
        )

    def build(self):

        request = BatchReviewRequest.model_validate(
            self.payload
        )

        return builder.build_batch_candidate(
            self.s3,
            request,
        )

    def reject(self, expected):

        with self.assertRaisesRegex(
            (ValueError, RuntimeError),
            expected,
        ):
            self.build()

        self.s3.put_object.assert_not_called()

    def test_G01_single_dataset(self):

        result = self.build()

        self.assertEqual(result["status"], "VERIFIED")
        self.assertEqual(result["dataset_count"], 1)
        self.assertEqual(len(result["approvals"]), 1)

        self.verify_dataset.assert_called_once()

    def test_G02_multiple_datasets(self):

        self.add_dataset("file-0002")
        self.refresh_manifest()

        result = self.build()

        self.assertEqual(result["dataset_count"], 2)

        self.assertEqual(
            {
                item.dataset_id
                for item in result["approvals"]
            },
            {"file-0001", "file-0002"},
        )

    def test_G03_shared_approval_identity(self):

        self.add_dataset("file-0002")
        self.refresh_manifest()

        result = self.build()

        self.assertEqual(
            {
                item.approval_id
                for item in result["approvals"]
            },
            {result["approval_id"]},
        )

        self.assertRegex(
            result["approval_id"],
            r"^[a-f0-9]{32}$",
        )

    def test_G04_missing_dataset_review(self):

        self.add_dataset("file-0002")
        self.refresh_manifest()

        self.payload["datasets"].pop()

        self.reject("Reviewed dataset set")

        self.read_artifact.assert_not_called()

    def test_G05_extra_dataset_review(self):

        extra = deepcopy(self.payload["datasets"][0])
        extra["dataset_id"] = "file-9999"

        self.payload["datasets"].append(extra)

        self.reject("Reviewed dataset set")

    def test_G06_duplicate_dataset_review(self):

        self.payload["datasets"].append(
            deepcopy(self.payload["datasets"][0])
        )

        self.reject("Duplicate dataset review")

    def test_G07_stale_manifest_hash(self):

        self.payload["manifest_sha256"] = "a" * 64

        self.reject("Review manifest hash changed")

        self.read_manifest.assert_not_called()

    def test_G08_bronze_manifest_changed(self):

        self.manifest["datasets"][0]["etag"] = (
            '"changed-etag"'
        )

        self.reject("Current manifest hash")

    def test_G09_bronze_dataset_set_mismatch(self):

        dataset = self.manifest["datasets"][0]

        dataset["dataset_id"] = "file-9999"

        key = (
            f"raw/source={self.index['source']}/"
            f"batch_id={self.index['batch_id']}/"
            "file-9999.csv"
        )

        dataset["key"] = key
        dataset["source_key"] = key

        self.refresh_manifest()

        self.reject("Bronze dataset set")

    def test_G10_stale_run_id(self):

        self.payload["datasets"][0][
            "proposal_run_id"
        ] = "a" * 32

        self.reject("Review proposal identity changed")

        self.read_artifact.assert_not_called()

    def test_G11_stale_mapping_hash(self):

        self.payload["datasets"][0][
            "proposal_mapping_sha256"
        ] = "a" * 64

        self.reject("Review proposal identity changed")

        self.read_artifact.assert_not_called()

    def test_G12_unconfirmed_edit(self):

        self.payload["datasets"][0]["columns"][0][
            "semantic_slot"
        ] = "source_record_id"

        self.reject("Confirmation required")

        self.verify_dataset.assert_not_called()

    def test_G13_batch_verification_failed(self):

        self.verify_dataset.side_effect = RuntimeError(
            "Bronze identity mismatch"
        )

        self.reject("Bronze identity mismatch")

    def test_G14_original_proposal_immutable(self):

        before_index = deepcopy(self.index)
        before_artifacts = deepcopy(self.artifacts)

        self.payload["datasets"][0]["columns"][0].update(
            semantic_slot="source_record_id",
            confirmed=True,
        )

        result = self.build()

        approved = result["approvals"][0]

        self.assertEqual(
            approved.mapping_spec.mappings[0].semantic_slot,
            "source_record_id",
        )

        self.assertEqual(self.index, before_index)
        self.assertEqual(self.artifacts, before_artifacts)

        self.assertEqual(
            approved.approved_mapping_sha256,
            canonical_sha256(
                approved.mapping_spec.model_dump(
                    mode="json"
                )
            ),
        )

    def test_G15_storage_interface_count(self):

        self.add_dataset("file-0002")
        self.refresh_manifest()

        self.build()

        self.read_index.assert_called_once()
        self.assertEqual(
            self.read_manifest.call_count,
            2,
        )

        self.assertEqual(
            self.verify_dataset.call_count,
            2,
        )

        self.assertEqual(
            self.read_artifact.call_count,
            2,
        )

        self.s3.put_object.assert_not_called()
        self.s3.get_object.assert_not_called()
        self.s3.delete_object.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
