"""Tests for validation contracts and OMOP schemas."""

from copy import deepcopy

import pytest

from lakehouse import validation_contract_v4 as vc


@pytest.fixture
def contract():

    prefix = (
        "harmonization_staging_v4/"
        "source=test_hospital/"
        f"batch_id={'a' * 32}/"
        f"approval_id={'b' * 32}/"
        f"attempt_id={'c' * 32}"
    )

    tables = {"person": 3}
    artifacts = vc.expected_artifacts(tables)

    verified = {
        "status": "STAGING_METADATA_VERIFIED",
        "report_receipt": {"sha256": "d" * 64},
        "marker_receipt": {"sha256": "e" * 64},
        "report": {
            "source": "test_hospital",
            "batch_id": "a" * 32,
            "approval_id": "b" * 32,
            "attempt_id": "c" * 32,
            "plan_sha256": "f" * 64,
            "staging_path": "s3a://silver/" + prefix,
            "tables": tables,
            "details": {
                "person": {
                    "source_observations": 3,
                    "accepted_observations": 3,
                    "quarantined_observations": 0,
                    "unique_persons": 3,
                },
            },
            "artifacts": artifacts,
            "record_quarantine_count": 0,
            "record_quarantine_summary": [],
        },
        "delta_logs": {
            name: {
                "key": (
                    prefix + "/" + name
                    + "/_delta_log/"
                    + "00000000000000000000.json"
                ),
                "etag": '"test-etag"',
                "version_id": None,
                "size_bytes": 100,
            }
            for name in artifacts
        },
    }

    return vc.build_contract(verified)


def rehash(contract):

    contract.pop("contract_sha256", None)

    contract["contract_sha256"] = vc.digest(contract)

    return contract


def test_valid_contract(contract):

    assert vc.validate_contract(contract) == contract

    assert contract["snapshot_version"] == 0
    assert len(contract["artifacts"]) == 4


def test_contract_roundtrip(contract, tmp_path):

    path = tmp_path / "contract.json"

    path.write_bytes(vc.canonical_bytes(contract))

    assert vc.load_contract(path) == contract


def test_modified_contract(contract):

    contract["tables"]["person"] = 4

    with pytest.raises(ValueError, match="SHA256"):
        vc.validate_contract(contract)


@pytest.mark.parametrize(
    "field,value,message",
    [
        ("schema_version", 2, "contract version"),
        ("schema_version", True, "contract version"),
        ("mode", "PUBLISH", "validation mode"),
        ("snapshot_version", 1, "snapshot version"),
        ("snapshot_version", False, "snapshot version"),
        ("source", "../invalid", "Invalid source"),
        ("batch_id", "invalid", "batch_id"),
        ("approval_id", "invalid", "approval_id"),
        ("attempt_id", "invalid", "attempt_id"),
        ("plan_sha256", "invalid", "plan_sha256"),
        ("schema_sha256", "0" * 64, "schema changed"),
        ("staging_path", "s3a://silver/other", "staging path"),
        ("tables", {}, "Invalid OMOP tables"),
        ("tables", {"person": -1}, "Invalid table count"),
        ("tables", {"person": True}, "Invalid table count"),
        ("tables", {"person": 0}, "No staged persons"),
        ("tables", {"person": 3, "unknown": 1}, "Invalid OMOP tables"),
        ("artifacts", ["person"], "artifact list"),
        ("delta_logs", {}, "Delta log receipts"),
    ],
)
def test_invalid_rehashed_contract(
    contract, field, value, message
):

    modified = deepcopy(contract)

    modified[field] = value

    rehash(modified)

    with pytest.raises(ValueError, match=message):
        vc.validate_contract(modified)


def test_invalid_delta_log_key(contract):

    contract["delta_logs"]["person"]["key"] = "other"

    rehash(contract)

    with pytest.raises(ValueError, match="Delta log key"):
        vc.validate_contract(contract)


def test_invalid_delta_log_size(contract):

    contract["delta_logs"]["person"]["size_bytes"] = 0

    rehash(contract)

    with pytest.raises(ValueError, match="Delta log size"):
        vc.validate_contract(contract)


def test_noncanonical_contract(contract, tmp_path):

    path = tmp_path / "contract.json"

    path.write_bytes(
        vc.canonical_bytes(contract) + b"\n"
    )

    with pytest.raises(ValueError, match="Non-canonical"):
        vc.load_contract(path)


def test_oversized_contract(tmp_path):

    path = tmp_path / "contract.json"

    path.write_bytes(
        b"x" * (vc.MAX_BYTES + 1)
    )

    with pytest.raises(ValueError, match="contract size"):
        vc.load_contract(path)


@pytest.mark.parametrize(
    "table,columns",
    [
        ("person", 18),
        ("condition_occurrence", 16),
        ("measurement", 23),
        ("drug_exposure", 23),
    ],
)
def test_valid_schema(table, columns):

    expected = vc.expected_schema(table)

    assert len(expected) == columns

    result = vc.compare_schema(
        list(expected.items()),
        expected,
    )

    assert not any(result.values())


@pytest.mark.parametrize(
    "scenario,issue,column",
    [
        ("missing", "missing_columns", "person_id"),
        ("extra", "extra_columns", "unknown"),
        ("duplicate", "duplicate_columns", "person_id"),
        ("wrong_type", "type_mismatches", "person_id"),
    ],
)
def test_invalid_schema(scenario, issue, column):

    expected = vc.expected_schema("person")
    fields = list(expected.items())

    if scenario == "missing":

        fields = [
            field for field in fields
            if field[0] != "person_id"
        ]

    elif scenario == "extra":

        fields.append(("unknown", "string"))

    elif scenario == "duplicate":

        fields.append(("person_id", "int"))

    elif scenario == "wrong_type":

        fields = [
            (name, "string" if name == "person_id" else dtype)
            for name, dtype in fields
        ]

    result = vc.compare_schema(fields, expected)

    assert column in result[issue]


def test_schema_column_order_independent():

    expected = vc.expected_schema("person")

    fields = list(reversed(list(expected.items())))

    assert not any(
        vc.compare_schema(fields, expected).values()
    )
