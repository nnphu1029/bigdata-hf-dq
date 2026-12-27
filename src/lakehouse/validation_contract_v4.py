"""Shared contract for verified staging validation."""

import hashlib
import hmac
import json
import re

from pathlib import Path
from collections import Counter


MAX_BYTES = 16 * 1024 * 1024

SCHEMA = json.loads(
    Path(__file__).with_name(
        "omop_schema.json"
    ).read_text()
)

TYPE_MAP = {
    "integer": "int",
    "character varying": "string",
    "double precision": "double",
    "date": "date",
    "timestamp without time zone": "timestamp",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical_bytes(value):

    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    require(
        len(payload) <= MAX_BYTES,
        "Validation contract exceeds size limit",
    )

    return payload


def digest(value):
    return hashlib.sha256(
        canonical_bytes(value)
    ).hexdigest()


def expected_artifacts(tables):

    return sorted(
        set(tables)
        | {
            "_person_key_map",
            "_person_lineage",
            "_quarantine",
        }
        | {
            f"_{table}_lineage"
            for table in tables
            if table != "person"
        }
    )


def build_contract(verified):

    require(
        verified["status"] == "STAGING_METADATA_VERIFIED",
        "Staging metadata not verified",
    )

    report = verified["report"]

    contract = {
        "schema_version": 1,
        "mode": "VALIDATION_ONLY",
        "source": report["source"],
        "batch_id": report["batch_id"],
        "approval_id": report["approval_id"],
        "attempt_id": report["attempt_id"],
        "plan_sha256": report["plan_sha256"],
        "report_sha256": (
            verified["report_receipt"]["sha256"]
        ),
        "marker_sha256": (
            verified["marker_receipt"]["sha256"]
        ),
        "schema_sha256": digest(SCHEMA),
        "staging_path": report["staging_path"],
        "snapshot_version": 0,
        "tables": report["tables"],
        "details": report["details"],
        "artifacts": report["artifacts"],
        "delta_logs": verified["delta_logs"],
        "record_quarantine_count": (
            report["record_quarantine_count"]
        ),
        "record_quarantine_summary": (
            report["record_quarantine_summary"]
        ),
    }

    contract["contract_sha256"] = digest(contract)

    validate_contract(contract)

    return contract


def validate_contract(contract):

    require(
        isinstance(contract, dict),
        "Invalid validation contract",
    )

    require(
        type(contract["schema_version"]) is int
        and contract["schema_version"] == 1,
        "Unsupported validation contract version",
    )

    require(
        contract["mode"] == "VALIDATION_ONLY",
        "Invalid validation mode",
    )

    require(
        type(contract["snapshot_version"]) is int
        and contract["snapshot_version"] == 0,
        "Invalid snapshot version",
    )

    require(
        re.fullmatch(
            r"[A-Za-z0-9_-]+",
            contract["source"],
        ),
        "Invalid source",
    )

    for field in (
        "batch_id",
        "approval_id",
        "attempt_id",
    ):
        require(
            re.fullmatch(
                r"[a-f0-9]{32}",
                contract[field],
            ),
            f"Invalid {field}",
        )

    for field in (
        "plan_sha256",
        "report_sha256",
        "marker_sha256",
        "schema_sha256",
        "contract_sha256",
    ):
        require(
            re.fullmatch(
                r"[a-f0-9]{64}",
                contract[field],
            ),
            f"Invalid {field}",
        )

    payload = dict(contract)
    expected_hash = payload.pop("contract_sha256")

    require(
        hmac.compare_digest(
            digest(payload),
            expected_hash,
        ),
        "Validation contract SHA256 mismatch",
    )

    require(
        contract["schema_sha256"] == digest(SCHEMA),
        "OMOP schema changed",
    )

    prefix = (
        "harmonization_staging_v4/"
        f"source={contract['source']}/"
        f"batch_id={contract['batch_id']}/"
        f"approval_id={contract['approval_id']}/"
        f"attempt_id={contract['attempt_id']}"
    )

    require(
        contract["staging_path"] ==
        "s3a://silver/" + prefix,
        "Invalid staging path",
    )

    tables = contract["tables"]

    require(
        isinstance(tables, dict)
        and "person" in tables
        and set(tables) <= set(SCHEMA),
        "Invalid OMOP tables",
    )

    for table, rows in tables.items():

        require(
            type(rows) is int and rows >= 0,
            f"Invalid table count: {table}",
        )

    require(
        tables["person"] > 0,
        "No staged persons",
    )

    artifacts = expected_artifacts(tables)

    require(
        contract["artifacts"] == artifacts,
        "Invalid artifact list",
    )

    require(
        set(contract["delta_logs"]) == set(artifacts),
        "Invalid Delta log receipts",
    )

    for name in artifacts:

        receipt = contract["delta_logs"][name]

        require(
            receipt["key"] ==
            prefix + "/" + name
            + "/_delta_log/00000000000000000000.json",
            "Invalid Delta log key",
        )

        require(
            type(receipt["size_bytes"]) is int
            and receipt["size_bytes"] > 0,
            "Invalid Delta log size",
        )

    return contract


def load_contract(path):

    with open(path, "rb") as stream:
        payload = stream.read(MAX_BYTES + 1)

    require(
        0 < len(payload) <= MAX_BYTES,
        "Invalid validation contract size",
    )

    contract = json.loads(payload)

    require(
        canonical_bytes(contract) == payload,
        "Non-canonical validation contract",
    )

    return validate_contract(contract)


def compare_schema(fields, expected):

    names = [
        name for name, _ in fields
    ]

    duplicates = sorted(
        name
        for name, count in Counter(names).items()
        if count > 1
    )

    actual = dict(fields)

    missing = sorted(
        set(expected) - set(actual)
    )

    extra = sorted(
        set(actual) - set(expected)
    )

    mismatches = sorted(
        name
        for name in set(expected) & set(actual)
        if expected[name] != actual[name]
    )

    return {
        "missing_columns": missing,
        "extra_columns": extra,
        "duplicate_columns": duplicates,
        "type_mismatches": mismatches,
    }


def expected_schema(table):

    return {
        name: TYPE_MAP[spec[0]]
        for name, spec in SCHEMA[table]["columns"].items()
    }
