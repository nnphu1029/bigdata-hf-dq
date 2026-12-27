"""Semantic and transformation tests for mapping approvals."""

import unittest

from agent.harmonizer.catalog import SLOT_BY_NAME
from agent.harmonizer.models import MappingSpec

from lakehouse.approval_validator import (
    validate_approved_mapping,
)


def mapping(slot="person_source_value",
            column="patient_id", **overrides):

    return {
        "source_column": column,
        "semantic_slot": slot,
        "target_table": SLOT_BY_NAME[slot].target_table,
        "confidence": 0.95,
        "margin": 0.8,
        "decided_by": "human",
        "needs_review": False,
        "conflict": False,
        **overrides,
    }


def make_spec(*mappings):

    return MappingSpec.model_validate({
        "source_name": "hospital_a",
        "mappings": list(mappings),
        "metrics": {
            "mode": "heuristic",
            "system1_backend": "heuristic",
            "system2_backend": "disabled",
            "total_columns": len(mappings),
            "system1_resolved": len(mappings),
            "escalated_to_llm": 0,
            "escalation_rate": 0.0,
            "latency_ms": 1.0,
        },
    })


class ApprovalValidatorTests(unittest.TestCase):

    def check_valid(self, *rows):

        spec = make_spec(*rows)

        errors = validate_approved_mapping(
            spec,
            [row["source_column"] for row in rows],
        )

        self.assertEqual(errors, [])

    def check_invalid(self, expected, *rows):

        spec = make_spec(*rows)

        errors = validate_approved_mapping(
            spec,
            [row["source_column"] for row in rows],
        )

        self.assertTrue(
            any(expected in error for error in errors),
            errors,
        )

    def test_A01_partial_dataset(self):
        self.check_valid(mapping())

    def test_A02_invalid_slot(self):
        row = mapping()
        row["semantic_slot"] = "invalid_slot"
        self.check_invalid("Invalid semantic slot", row)

    def test_A03_invalid_table(self):
        self.check_invalid(
            "Invalid target table",
            mapping(target_table="cdm.measurement"),
        )

    def test_A04_missing_column(self):

        errors = validate_approved_mapping(
            make_spec(mapping()),
            ["patient_id", "extra_column"],
        )

        self.assertTrue(
            any("Missing mapping" in e for e in errors)
        )

    def test_A05_duplicate_unique_slot(self):
        self.check_invalid(
            "Duplicate unique slot",
            mapping(column="patient_id"),
            mapping(column="other_id"),
        )

    def test_A06_multiple_ignored_columns(self):
        self.check_valid(
            mapping("unmapped_ignore", "note"),
            mapping("unmapped_ignore", "department"),
        )

    def test_A07_creatinine_mgdl(self):
        self.check_valid(
            mapping("meas_creatinine", "cre", unit="mg/dL")
        )

    def test_A08_creatinine_umol(self):
        self.check_valid(
            mapping("meas_creatinine", "cre", unit="umol/L")
        )

    def test_A09_missing_unit(self):
        self.check_invalid(
            "Missing measurement unit",
            mapping("meas_creatinine", "cre"),
        )

    def test_A10_wrong_unit(self):
        self.check_invalid(
            "Unsupported unit",
            mapping("meas_creatinine", "cre", unit="mmHg"),
        )

    def test_A11_normalized_unit(self):
        self.check_valid(
            mapping("meas_creatinine", "cre", unit="µmol/L")
        )

    def test_A12_unexpected_unit(self):
        self.check_invalid(
            "Unexpected unit",
            mapping(unit="mg/dL"),
        )

    def test_A13_birth_date(self):
        self.check_valid(
            mapping(
                "birth_date", "dob",
                date_format="DD/MM/YYYY",
            )
        )

    def test_A14_invalid_date_format(self):
        self.check_invalid(
            "Invalid date format",
            mapping(
                "event_date", "admission",
                date_format="YYYY/DD/MM",
            ),
        )

    def test_A15_missing_date_format(self):
        self.check_invalid(
            "Invalid date format",
            mapping("event_date", "admission"),
        )

    def test_A16_valid_gender(self):
        self.check_valid(
            mapping("gender", "sex", gender_map="M_F")
        )

    def test_A17_invalid_gender(self):
        self.check_invalid(
            "Invalid gender map",
            mapping("gender", "sex", gender_map="UNKNOWN"),
        )

    def test_A18_pending_review(self):
        self.check_invalid(
            "Unresolved review",
            mapping(needs_review=True),
        )

    def test_A19_conflict(self):
        self.check_invalid(
            "Unresolved review",
            mapping(conflict=True),
        )

    def test_A20_invalid_confidence(self):
        self.check_invalid(
            "Invalid confidence",
            mapping(confidence=1.1),
        )

    def test_A21_infinite_margin(self):
        spec = make_spec(mapping())
        spec.mappings[0].margin = float("inf")

        errors = validate_approved_mapping(
            spec, ["patient_id"]
        )

        self.assertTrue(
            any("Invalid margin" in e for e in errors)
        )

    def test_A22_invalid_candidate_probability(self):
        self.check_invalid(
            "Invalid candidate probability",
            mapping(top_candidates=[{
                "slot": "person_source_value",
                "prob": 1.5,
            }]),
        )

    def test_A23_invalid_candidate_slot(self):
        self.check_invalid(
            "Invalid candidate slot",
            mapping(top_candidates=[{
                "slot": "unknown_slot",
                "prob": 0.5,
            }]),
        )

    def test_A24_unexpected_date_format(self):
        self.check_invalid(
            "Unexpected date format",
            mapping(date_format="YYYY-MM-DD"),
        )

    def test_A25_unexpected_gender_map(self):
        self.check_invalid(
            "Unexpected gender map",
            mapping(gender_map="AUTO"),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
