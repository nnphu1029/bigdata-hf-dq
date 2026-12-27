"""Tests for immutable proposal provenance."""

import unittest

from test_approval_validator import (
    mapping,
    make_spec,
)

from lakehouse.approval_validator import (
    validate_proposal_consistency,
)


def original_spec():

    return make_spec(
        mapping(
            decided_by="heuristic",
            explanation="Original proposal",
        )
    )


def confirm(row):

    row.decided_by = "human"
    row.needs_review = False
    row.conflict = False
    row.explanation = "Human mapping review"


class ProposalConsistencyTests(unittest.TestCase):

    def setUp(self):

        self.original = original_spec()

        self.approved = self.original.model_copy(
            deep=True
        )

        self.columns = ["patient_id"]

    def errors(self):

        return validate_proposal_consistency(
            self.original,
            self.approved,
            self.columns,
        )

    def check_valid(self):

        self.assertEqual(self.errors(), [])

    def check_invalid(self, expected):

        errors = self.errors()

        self.assertTrue(
            any(expected in e for e in errors),
            errors,
        )

    def change_slot(self):

        row = self.approved.mappings[0]

        row.semantic_slot = "source_record_id"
        row.target_table = "cdm.condition_occurrence"

        return row

    def prepare_measurement(self):

        self.original = make_spec(
            mapping(
                "meas_creatinine",
                "cre",
                unit="mg/dL",
                decided_by="heuristic",
            )
        )

        self.approved = self.original.model_copy(
            deep=True
        )

        self.columns = ["cre"]

    def test_B01_unchanged(self):

        self.check_valid()

    def test_B02_confirmed_slot_change(self):

        confirm(self.change_slot())

        self.check_valid()

    def test_B03_unconfirmed_slot_change(self):

        self.change_slot()

        self.check_invalid(
            "Human confirmation required"
        )

    def test_B04_confirmed_unit_change(self):

        self.prepare_measurement()

        row = self.approved.mappings[0]
        row.unit = "umol/L"

        confirm(row)

        self.check_valid()

    def test_B05_unconfirmed_unit_change(self):

        self.prepare_measurement()

        self.approved.mappings[0].unit = "umol/L"

        self.check_invalid(
            "Human confirmation required"
        )

    def test_B06_resolve_review(self):

        self.original.mappings[0].needs_review = True

        confirm(self.approved.mappings[0])

        self.check_valid()

    def test_B07_resolve_conflict(self):

        row = self.original.mappings[0]

        row.needs_review = True
        row.conflict = True

        confirm(self.approved.mappings[0])

        self.check_valid()

    def test_B08_clear_review_without_confirmation(self):

        self.original.mappings[0].needs_review = True

        self.check_invalid(
            "Human confirmation required"
        )

    def test_B09_confidence_changed(self):

        self.approved.mappings[0].confidence = 0.5

        self.check_invalid(
            "Immutable mapping metadata changed"
        )

    def test_B10_margin_changed(self):

        self.approved.mappings[0].margin = 0.2

        self.check_invalid(
            "Immutable mapping metadata changed"
        )

    def test_B11_candidates_changed(self):

        candidate_spec = make_spec(
            mapping(top_candidates=[{
                "slot": "person_source_value",
                "prob": 0.9,
            }])
        )

        self.approved.mappings[0].top_candidates = (
            candidate_spec.mappings[0].top_candidates
        )

        self.check_invalid(
            "Immutable mapping metadata changed"
        )

    def test_B12_source_name_changed(self):

        self.approved.source_name = "hospital_b"

        self.check_invalid(
            "Original proposal metadata changed"
        )

    def test_B13_source_table_changed(self):

        self.approved.source_table = "other.table"

        self.check_invalid(
            "Original proposal metadata changed"
        )

    def test_B14_metrics_changed(self):

        self.approved.metrics.latency_ms = 999.0

        self.check_invalid(
            "Original proposal metadata changed"
        )

    def test_B15_column_removed(self):

        self.approved.mappings.clear()

        self.check_invalid("Missing mapping")

    def test_B16_column_added(self):

        extra = make_spec(
            mapping("unmapped_ignore", "extra")
        )

        self.approved.mappings.append(
            extra.mappings[0]
        )

        self.check_invalid("Unknown source column")

    def test_B17_mapping_order_changed(self):

        self.original = make_spec(
            mapping(),
            mapping("unmapped_ignore", "note"),
        )

        self.approved = self.original.model_copy(
            deep=True
        )

        self.columns = ["patient_id", "note"]

        self.approved.mappings.reverse()

        self.check_valid()

    def test_B18_nonhuman_review_status(self):

        self.approved.mappings[0].decided_by = "system2"

        self.check_invalid(
            "Human confirmation required"
        )

    def test_B19_invalid_review_explanation(self):

        row = self.change_slot()

        confirm(row)

        row.explanation = "Unverified review"

        self.check_invalid(
            "Invalid review explanation"
        )

    def test_B20_invalid_original_proposal(self):

        self.original.mappings[0].target_table = (
            "cdm.measurement"
        )

        self.check_invalid("Invalid target table")


if __name__ == "__main__":
    unittest.main(verbosity=2)
