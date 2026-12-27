"""Integrated tests for optimized approval construction."""

import unittest

from copy import deepcopy
from unittest.mock import patch

import test_approval_builder as fixtures

from lakehouse import approval_builder as builder
from lakehouse import approval_verification as verification


class ApprovalIntegrationTests(unittest.TestCase):

    def setUp(self):

        # Reuse existing fixtures without inheriting Group G tests.
        self.fixture = fixtures.ApprovalBuilderTests()

        self.addCleanup(self.fixture.doCleanups)

        self.fixture.setUp()

        # Restore actual verification logic.
        self.fixture.verify_dataset.side_effect = (
            verification._verify_loaded_dataset_approval
        )

        # Mock only the Bronze storage boundary.
        self.verify_bronze = self.fixture.start_patch(
            verification.bronze_reader,
            "verify_dataset",
        )

    def build(self):

        return self.fixture.build()

    def reject(self, expected):

        with self.assertRaisesRegex(
            (ValueError, RuntimeError),
            expected,
        ):
            self.build()

        self.fixture.s3.put_object.assert_not_called()

    def test_H01_single_dataset(self):

        result = self.build()

        self.assertEqual(result["status"], "VERIFIED")

        self.assertEqual(
            result["verification"]["verified_datasets"],
            1,
        )

        self.verify_bronze.assert_called_once()

    def test_H02_multiple_datasets(self):

        self.fixture.add_dataset("file-0002")
        self.fixture.refresh_manifest()

        result = self.build()

        self.assertEqual(result["dataset_count"], 2)

        self.assertEqual(
            result["verification"]["total_rows"],
            200,
        )

        self.assertEqual(
            self.verify_bronze.call_count,
            2,
        )

    def test_H03_edit_and_verify(self):

        self.fixture.payload["datasets"][0][
            "columns"
        ][0].update(
            semantic_slot="source_record_id",
            confirmed=True,
        )

        result = self.build()

        mapping = result["approvals"][0].mapping_spec.mappings[0]

        self.assertEqual(
            mapping.semantic_slot,
            "source_record_id",
        )

        self.assertEqual(mapping.decided_by, "human")

        self.verify_bronze.assert_called_once()

    def test_H04_bronze_identity_mismatch(self):

        self.fixture.artifacts["file-0001"][
            "source"
        ]["etag"] = '"invalid-etag"'

        self.reject("Proposal Bronze etag")

        self.verify_bronze.assert_not_called()

    def test_H05_receipt_mismatch(self):

        self.fixture.index["datasets"][0][
            "artifact"
        ]["run_id"] = "a" * 32

        self.reject("Proposal receipt run_id")

        self.verify_bronze.assert_not_called()

    def test_H06_mapping_hash_mismatch(self):

        self.fixture.artifacts["file-0001"][
            "mapping_spec"
        ]["mappings"][0]["confidence"] = 0.1

        self.reject("Original mapping hash mismatch")

        self.verify_bronze.assert_not_called()

    def test_H07_bronze_object_changed(self):

        self.verify_bronze.side_effect = ValueError(
            "Bronze object identity mismatch"
        )

        self.reject("Bronze object identity mismatch")

    def test_H08_manifest_changed_during_processing(self):

        changed = deepcopy(self.fixture.manifest)

        changed["datasets"][0]["etag"] = (
            '"changed-during-processing"'
        )

        self.fixture.read_manifest.side_effect = [
            deepcopy(self.fixture.manifest),
            changed,
        ]

        self.reject("Final Bronze manifest hash")

        self.verify_bronze.assert_called_once()

    def test_H09_manifest_version_mismatch(self):

        self.fixture.index["manifest_version"] = 2

        self.reject("Manifest version")

        self.fixture.read_artifact.assert_not_called()

        self.verify_bronze.assert_not_called()

    def test_H10_optimized_storage_access(self):

        count = 10

        for number in range(2, count + 1):

            self.fixture.add_dataset(
                f"file-{number:04d}"
            )

        self.fixture.refresh_manifest()

        # Independent verification must not be invoked
        # again by the optimized candidate builder.
        with patch.object(
            verification,
            "verify_batch_approvals",
            side_effect=AssertionError(
                "Unexpected repeated batch verification"
            ),
        ) as repeated_verification:

            result = self.build()

            repeated_verification.assert_not_called()

        self.assertEqual(
            result["dataset_count"],
            count,
        )

        self.fixture.read_index.assert_called_once()

        self.assertEqual(
            self.fixture.read_manifest.call_count,
            2,
        )

        self.assertEqual(
            self.fixture.read_artifact.call_count,
            count,
        )

        self.assertEqual(
            self.verify_bronze.call_count,
            count,
        )

        total_calls = (
            self.fixture.read_index.call_count
            + self.fixture.read_manifest.call_count
            + self.fixture.read_artifact.call_count
            + self.verify_bronze.call_count
        )

        self.assertEqual(total_calls, 23)

        self.fixture.s3.put_object.assert_not_called()
        self.fixture.s3.get_object.assert_not_called()
        self.fixture.s3.delete_object.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
