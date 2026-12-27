"""Tests for strict client review contracts."""

import unittest
from copy import deepcopy

from pydantic import ValidationError

from lakehouse.review_contract import (
    ColumnReview,
    DatasetReviewRequest,
    BatchReviewRequest,
)


def column_fixture(**overrides):

    return {
        "source_column": "patient_id",
        "semantic_slot": "person_source_value",
        "unit": None,
        "date_format": None,
        "gender_map": None,
        "confirmed": False,
        **overrides,
    }


def dataset_fixture(**overrides):

    return {
        "source": "hospital_a",
        "batch_id": "a" * 32,
        "batch_proposal_id": "b" * 32,
        "dataset_id": "file-0001",
        "proposal_run_id": "c" * 32,
        "proposal_mapping_sha256": "d" * 64,
        "columns": [column_fixture()],
        **overrides,
    }


def batch_fixture(**overrides):

    return {
        "source": "hospital_a",
        "batch_id": "a" * 32,
        "batch_proposal_id": "b" * 32,
        "manifest_sha256": "e" * 64,
        "datasets": [dataset_fixture()],
        **overrides,
    }


class ReviewContractTests(unittest.TestCase):

    def reject(self, model, payload):

        with self.assertRaises(ValidationError):
            model.model_validate(payload)

    def test_D01_valid_column(self):

        result = ColumnReview.model_validate(
            column_fixture()
        )

        self.assertEqual(
            result.semantic_slot,
            "person_source_value",
        )

        self.assertFalse(result.confirmed)

    def test_D02_invalid_slot(self):

        self.reject(
            ColumnReview,
            column_fixture(
                semantic_slot="invalid_slot"
            ),
        )

    def test_D03_empty_source_column(self):

        for value in ("", "   "):

            with self.subTest(value=value):

                self.reject(
                    ColumnReview,
                    column_fixture(
                        source_column=value
                    ),
                )

    def test_D04_invalid_confirmed(self):

        for value in ("true", 1, None):

            with self.subTest(value=value):

                self.reject(
                    ColumnReview,
                    column_fixture(confirmed=value),
                )

    def test_D05_client_confidence(self):

        self.reject(
            ColumnReview,
            column_fixture(confidence=1.0),
        )

    def test_D06_client_target_table(self):

        self.reject(
            ColumnReview,
            column_fixture(
                target_table="cdm.person"
            ),
        )

    def test_D07_missing_unit(self):

        payload = column_fixture()
        del payload["unit"]

        self.reject(ColumnReview, payload)

    def test_D08_valid_dataset(self):

        result = DatasetReviewRequest.model_validate(
            dataset_fixture()
        )

        self.assertEqual(
            result.dataset_id,
            "file-0001",
        )

        self.assertEqual(len(result.columns), 1)

    def test_D09_invalid_dataset_id(self):

        for value in (
            "../secret",
            "file-abc",
            "file-1",
        ):

            with self.subTest(value=value):

                self.reject(
                    DatasetReviewRequest,
                    dataset_fixture(
                        dataset_id=value
                    ),
                )

    def test_D10_invalid_proposal_hash(self):

        for value in (
            "invalid",
            "a" * 63,
            "z" * 64,
        ):

            with self.subTest(value=value):

                self.reject(
                    DatasetReviewRequest,
                    dataset_fixture(
                        proposal_mapping_sha256=value
                    ),
                )

    def test_D11_duplicate_column(self):

        self.reject(
            DatasetReviewRequest,
            dataset_fixture(
                columns=[
                    column_fixture(),
                    column_fixture(),
                ]
            ),
        )

    def test_D12_valid_batch(self):

        result = BatchReviewRequest.model_validate(
            batch_fixture(
                datasets=[
                    dataset_fixture(),
                    dataset_fixture(
                        dataset_id="file-0002"
                    ),
                ]
            )
        )

        self.assertEqual(len(result.datasets), 2)

    def test_D13_duplicate_dataset(self):

        dataset = dataset_fixture()

        self.reject(
            BatchReviewRequest,
            batch_fixture(
                datasets=[
                    dataset,
                    deepcopy(dataset),
                ]
            ),
        )

    def test_D14_different_batch(self):

        self.reject(
            BatchReviewRequest,
            batch_fixture(
                datasets=[
                    dataset_fixture(
                        batch_id="f" * 32
                    )
                ]
            ),
        )

    def test_D15_different_proposal(self):

        self.reject(
            BatchReviewRequest,
            batch_fixture(
                datasets=[
                    dataset_fixture(
                        batch_proposal_id="f" * 32
                    )
                ]
            ),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
