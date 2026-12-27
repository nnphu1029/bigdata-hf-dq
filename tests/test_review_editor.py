"""Tests for immutable mapping review editing."""

import unittest

from copy import deepcopy
from unittest.mock import patch

from agent.harmonizer.catalog import SLOT_BY_NAME

from test_approval_validator import (
    mapping,
    make_spec,
)

from test_review_contract import column_fixture
from test_review_service import review_fixture

from lakehouse.hashing import canonical_sha256
from lakehouse.review_contract import DatasetReviewRequest

from lakehouse.review_editor import (
    apply_review,
    ReviewEditError,
)

from lakehouse.review_service import StaleReviewError


class ReviewEditorTests(unittest.TestCase):

    def setUp(self):

        (
            self.index,
            self.entry,
            self.artifact,
            self.request,
        ) = review_fixture()

    def set_original(self, *rows):

        spec = make_spec(
            *rows
        ).model_dump(mode="json")

        digest = canonical_sha256(spec)

        self.artifact["mapping_spec"] = spec
        self.artifact["mapping_sha256"] = digest

        self.artifact["source"]["columns"] = [
            row["source_column"]
            for row in spec["mappings"]
        ]

        self.entry["mapping_sha256"] = digest
        self.entry["artifact"]["mapping_sha256"] = digest
        self.entry["column_count"] = len(rows)

        self.entry["needs_review"] = sum(
            row["needs_review"]
            for row in spec["mappings"]
        )

        self.entry["conflicts"] = sum(
            row["conflict"]
            for row in spec["mappings"]
        )

        self.request["proposal_mapping_sha256"] = digest

        self.request["columns"] = [
            column_fixture(
                source_column=row["source_column"],
                semantic_slot=row["semantic_slot"],
                unit=row.get("unit"),
                date_format=row.get("date_format"),
                gender_map=row.get("gender_map"),
            )
            for row in spec["mappings"]
        ]

    def edit(self):

        request = DatasetReviewRequest.model_validate(
            self.request
        )

        return apply_review(
            self.index,
            self.entry,
            self.artifact,
            request,
        )

    def reject(self, expected):

        with self.assertRaisesRegex(
            ValueError,
            expected,
        ):
            self.edit()

    def test_F01_unchanged_mapping(self):

        result = self.edit()

        self.assertEqual(
            result.model_dump(mode="json"),
            self.artifact["mapping_spec"],
        )

    def test_F02_confirm_unchanged(self):

        self.request["columns"][0]["confirmed"] = True

        result = self.edit()

        self.assertEqual(
            result.mappings[0].decided_by,
            "human",
        )

        self.assertEqual(
            result.mappings[0].explanation,
            "Human mapping review",
        )

    def test_F03_confirm_slot_change(self):

        self.request["columns"][0].update(
            semantic_slot="source_record_id",
            confirmed=True,
        )

        result = self.edit()

        self.assertEqual(
            result.mappings[0].semantic_slot,
            "source_record_id",
        )

    def test_F04_unconfirmed_slot_change(self):

        self.request["columns"][0][
            "semantic_slot"
        ] = "source_record_id"

        self.reject("Confirmation required")

    def test_F05_resolve_review(self):

        self.set_original(
            mapping(
                decided_by="heuristic",
                needs_review=True,
            )
        )

        self.request["columns"][0]["confirmed"] = True

        result = self.edit()

        self.assertFalse(
            result.mappings[0].needs_review
        )

        self.assertEqual(
            result.mappings[0].decided_by,
            "human",
        )

    def test_F06_unconfirmed_review(self):

        self.set_original(
            mapping(
                decided_by="heuristic",
                needs_review=True,
            )
        )

        self.reject("Confirmation required")

    def test_F07_resolve_conflict(self):

        self.set_original(
            mapping(
                decided_by="heuristic",
                needs_review=True,
                conflict=True,
            )
        )

        self.request["columns"][0]["confirmed"] = True

        result = self.edit()

        self.assertFalse(result.mappings[0].conflict)
        self.assertFalse(result.mappings[0].needs_review)

    def test_F08_unconfirmed_conflict(self):

        self.set_original(
            mapping(
                decided_by="heuristic",
                needs_review=True,
                conflict=True,
            )
        )

        self.reject("Confirmation required")

    def test_F09_normalize_measurement_unit(self):

        self.set_original(
            mapping(
                "meas_creatinine",
                "creatinine",
                unit="mg/dL",
                decided_by="heuristic",
            )
        )

        self.request["columns"][0].update(
            unit="\u00b5mol/L",
            confirmed=True,
        )

        result = self.edit()

        self.assertEqual(
            result.mappings[0].unit,
            "umol/L",
        )

    def test_F10_invalid_measurement_unit(self):

        self.set_original(
            mapping(
                "meas_creatinine",
                "creatinine",
                unit="mg/dL",
            )
        )

        self.request["columns"][0].update(
            unit="kg",
            confirmed=True,
        )

        self.reject("Unsupported unit")

    def test_F11_missing_column(self):

        self.set_original(
            mapping(),
            mapping(
                "unmapped_ignore",
                "extra_column",
            ),
        )

        self.request["columns"].pop()

        self.reject("Review must cover every source column")

    def test_F12_extra_column(self):

        self.request["columns"].append(
            column_fixture(
                source_column="unexpected_column",
                semantic_slot="unmapped_ignore",
            )
        )

        self.reject("Review must cover every source column")

    def test_F13_duplicate_column(self):

        self.request["columns"].append(
            deepcopy(self.request["columns"][0])
        )

        self.reject("Duplicate review column")

    def test_F14_stale_proposal_hash(self):

        self.request[
            "proposal_mapping_sha256"
        ] = "a" * 64

        with self.assertRaises(StaleReviewError):
            self.edit()

    def test_F15_modified_artifact(self):

        self.artifact["mapping_spec"]["mappings"][0][
            "confidence"
        ] = 0.1

        with self.assertRaisesRegex(
            ReviewEditError,
            "Original mapping hash mismatch",
        ):
            self.edit()

    def test_F16_original_immutable(self):

        before = deepcopy(self.artifact)

        self.request["columns"][0].update(
            semantic_slot="source_record_id",
            confirmed=True,
        )

        self.edit()

        self.assertEqual(
            self.artifact,
            before,
        )

    def test_F17_preserve_ai_metadata(self):

        self.set_original(
            mapping(
                decided_by="heuristic",
                top_candidates=[
                    {
                        "slot": "person_source_value",
                        "prob": 0.95,
                    }
                ],
            )
        )

        before = deepcopy(
            self.artifact["mapping_spec"]
        )

        self.request["columns"][0].update(
            semantic_slot="source_record_id",
            confirmed=True,
        )

        result = self.edit().model_dump(mode="json")

        for field in (
            "confidence",
            "margin",
            "top_candidates",
        ):

            self.assertEqual(
                result["mappings"][0][field],
                before["mappings"][0][field],
            )

        self.assertEqual(
            result["metrics"],
            before["metrics"],
        )

    def test_F18_derive_target_table(self):

        self.request["columns"][0].update(
            semantic_slot="source_record_id",
            confirmed=True,
        )

        result = self.edit()

        self.assertEqual(
            result.mappings[0].target_table,
            SLOT_BY_NAME[
                "source_record_id"
            ].target_table,
        )

    def test_F19_preserve_column_order(self):

        self.set_original(
            mapping(),
            mapping(
                "unmapped_ignore",
                "extra_column",
            ),
        )

        self.request["columns"].reverse()

        result = self.edit()

        self.assertEqual(
            [
                row.source_column
                for row in result.mappings
            ],
            [
                "patient_id",
                "extra_column",
            ],
        )

    def test_F20_no_storage_io(self):

        with (
            patch(
                "lakehouse.mapping_publication."
                "read_published_index"
            ) as read_index,
            patch(
                "lakehouse.mapping_storage."
                "read_mapping_artifact"
            ) as read_artifact,
            patch(
                "lakehouse.bronze_reader."
                "get_s3_client"
            ) as get_client,
        ):

            self.edit()

            read_index.assert_not_called()
            read_artifact.assert_not_called()
            get_client.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
