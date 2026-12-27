"""Unit tests for Approved Mapping V3 contracts."""

import unittest

from copy import deepcopy

from pydantic import ValidationError

from agent.harmonizer.models import MappingSpec

from lakehouse.approval_contract import (
    DatasetApproval,
    ApprovalIndex,
    dataset_key,
)

from lakehouse.hashing import canonical_sha256


def identity():
    return {
        "schema_version": 3,
        "status": "APPROVED",
        "source": "hospital_a",
        "batch_id": "a" * 32,
        "batch_proposal_id": "b" * 32,
        "approval_id": "c" * 32,
        "manifest_sha256": "d" * 64,
    }


def dataset_fixture():

    spec = MappingSpec.model_validate({
        "source_name": "hospital_a",
        "mappings": [{
            "source_column": "patient_code",
            "semantic_slot": "person_source_value",
            "target_table": "cdm.person",
            "confidence": 0.99,
            "margin": 0.8,
            "decided_by": "human",
            "needs_review": False,
            "conflict": False,
        }],
        "metrics": {
            "mode": "heuristic",
            "system1_backend": "heuristic",
            "system2_backend": "disabled",
            "total_columns": 1,
            "system1_resolved": 1,
            "escalated_to_llm": 0,
            "escalation_rate": 0.0,
            "latency_ms": 1.0,
        },
    }).model_dump(mode="json")

    return {
        **identity(),
        "dataset_id": "file-0001",
        "proposal_run_id": "e" * 32,
        "bronze": {
            "bucket": "bronze",
            "key": "raw/patients.csv",
            "etag": '"example-etag"',
            "version_id": None,
            "sha256": "f" * 64,
            "total_rows": 100,
            "columns": ["patient_code"],
        },
        "original_mapping_sha256": "1" * 64,
        "proposal_mapping_sha256": "2" * 64,
        "approved_mapping_sha256": canonical_sha256(spec),
        "mapping_spec": spec,
    }


def index_fixture():

    dataset = dataset_fixture()

    return {
        **identity(),
        "reviewer": "reviewer_01",
        "reviewed_at": "2026-12-27T07:00:00+00:00",
        "dataset_count": 1,
        "datasets": [{
            "dataset_id": dataset["dataset_id"],
            "proposal_run_id": dataset["proposal_run_id"],
            "proposal_mapping_sha256":
                dataset["proposal_mapping_sha256"],
            "approved_mapping_sha256":
                dataset["approved_mapping_sha256"],
            "artifact": {
                "bucket": "silver",
                "key": dataset_key(
                    dataset["source"],
                    dataset["batch_id"],
                    dataset["approval_id"],
                    dataset["dataset_id"],
                ),
                "etag": '"approval-etag"',
                "version_id": None,
                "sha256": "3" * 64,
                "size_bytes": 1024,
            },
        }],
    }


class ApprovalContractTests(unittest.TestCase):

    def test_01_valid_dataset(self):
        DatasetApproval.model_validate(dataset_fixture())

    def test_02_valid_index(self):
        ApprovalIndex.model_validate(index_fixture())

    def test_03_invalid_hash(self):
        data = dataset_fixture()
        data["approved_mapping_sha256"] = "0" * 64

        with self.assertRaises(ValidationError):
            DatasetApproval.model_validate(data)

    def test_04_pending_review(self):
        data = dataset_fixture()
        data["mapping_spec"]["mappings"][0]["needs_review"] = True

        data["approved_mapping_sha256"] = canonical_sha256(
            data["mapping_spec"]
        )

        with self.assertRaises(ValidationError):
            DatasetApproval.model_validate(data)

    def test_05_unresolved_conflict(self):
        data = dataset_fixture()
        data["mapping_spec"]["mappings"][0]["conflict"] = True

        data["approved_mapping_sha256"] = canonical_sha256(
            data["mapping_spec"]
        )

        with self.assertRaises(ValidationError):
            DatasetApproval.model_validate(data)

    def test_06_duplicate_columns(self):
        data = dataset_fixture()
        data["bronze"]["columns"].append("patient_code")

        with self.assertRaises(ValidationError):
            DatasetApproval.model_validate(data)

    def test_07_duplicate_dataset(self):
        data = index_fixture()
        data["datasets"].append(deepcopy(data["datasets"][0]))
        data["dataset_count"] = 2

        with self.assertRaises(ValidationError):
            ApprovalIndex.model_validate(data)

    def test_08_count_mismatch(self):
        data = index_fixture()
        data["dataset_count"] = 2

        with self.assertRaises(ValidationError):
            ApprovalIndex.model_validate(data)

    def test_09_invalid_artifact_key(self):
        data = index_fixture()
        data["datasets"][0]["artifact"]["key"] = "invalid.json"

        with self.assertRaises(ValidationError):
            ApprovalIndex.model_validate(data)

    def test_10_empty_reviewer(self):
        data = index_fixture()
        data["reviewer"] = " "

        with self.assertRaises(ValidationError):
            ApprovalIndex.model_validate(data)

    def test_11_missing_timezone(self):
        data = index_fixture()
        data["reviewed_at"] = "2026-12-27T07:00:00"

        with self.assertRaises(ValidationError):
            ApprovalIndex.model_validate(data)

    def test_12_invalid_version(self):
        data = dataset_fixture()
        data["schema_version"] = 1

        with self.assertRaises(ValidationError):
            DatasetApproval.model_validate(data)

    def test_13_invalid_status(self):
        data = dataset_fixture()
        data["status"] = "PENDING_REVIEW"

        with self.assertRaises(ValidationError):
            DatasetApproval.model_validate(data)

    def test_14_extra_field(self):
        data = dataset_fixture()
        data["unexpected_field"] = True

        with self.assertRaises(ValidationError):
            DatasetApproval.model_validate(data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
