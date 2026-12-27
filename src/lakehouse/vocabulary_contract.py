"""Verified execution contract for vocabulary processing."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

if __package__:
    from .vocabulary_schema import (
        SCHEMAS,
        schema_document,
    )
else:
    from vocabulary_schema import (
        SCHEMAS,
        schema_document,
    )


BUCKET = "reference"
PREFIX = "omop/vocabulary"
MAX_CONTRACT_BYTES = 1024 * 1024

SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
ATTEMPT_PATTERN = re.compile(r"[0-9a-f]{32}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical_bytes(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def digest(value):
    return hashlib.sha256(
        canonical_bytes(value)
    ).hexdigest()


def valid_sha256(value):
    return (
        isinstance(value, str)
        and SHA256_PATTERN.fullmatch(value) is not None
    )


def validate_receipt(receipt, expected_key):
    require(
        isinstance(receipt, dict),
        "Invalid receipt",
    )

    require(
        receipt.get("bucket") == BUCKET
        and receipt.get("key") == expected_key,
        "Invalid receipt location",
    )

    require(
        isinstance(receipt.get("version_id"), str)
        and receipt["version_id"] not in ("", "null"),
        "Invalid object Version ID",
    )

    require(
        isinstance(receipt.get("etag"), str)
        and bool(receipt["etag"]),
        "Invalid ETag",
    )

    require(
        valid_sha256(receipt.get("sha256")),
        "Invalid receipt SHA256",
    )

    require(
        type(receipt.get("size_bytes")) is int
        and receipt["size_bytes"] > 0,
        "Invalid receipt size",
    )


def build_contract(verified, attempt_id=None):
    require(
        verified.get("status") == "RAW_VERIFIED",
        "Raw vocabulary is not verified",
    )

    require(
        verified.get("publication_ready") is False,
        "Unexpected publication state",
    )

    version = verified["version_id"]

    require(
        valid_sha256(version),
        "Invalid vocabulary version",
    )

    if attempt_id is None:
        attempt_id = uuid.uuid4().hex

    raw_prefix = f"{PREFIX}/raw/version={version}"

    delta_prefix = (
        f"{PREFIX}/delta/version={version}"
        f"/attempt={attempt_id}"
    )

    artifacts = verified["manifest"]["artifacts"]

    tables = {}

    for table in sorted(SCHEMAS):
        receipt = artifacts[f"{table}.csv"]

        tables[table] = {
            "source_receipt": receipt,
            "source_path": (
                f"s3a://{BUCKET}/{raw_prefix}"
                f"/tables/{table}.csv"
            ),
            "target_path": (
                f"s3a://{BUCKET}/{delta_prefix}"
                f"/{table.lower()}"
            ),
        }

    contract = {
        "schema_version": 1,
        "execution_mode": "VOCABULARY_STAGING_ONLY",
        "version_id": version,
        "attempt_id": attempt_id,
        "schema_sha256": digest(schema_document()),
        "raw_manifest_receipt": (
            verified["manifest_receipt"]
        ),
        "raw_marker_receipt": (
            verified["marker_receipt"]
        ),
        "delta_prefix": (
            f"s3a://{BUCKET}/{delta_prefix}"
        ),
        "tables": tables,
        "publication_ready": False,
    }

    contract["contract_sha256"] = digest(contract)

    validate_contract(contract)

    return contract


def validate_contract(contract):
    require(
        isinstance(contract, dict),
        "Invalid execution contract",
    )

    require(
        type(contract.get("schema_version")) is int
        and contract["schema_version"] == 1,
        "Unsupported contract schema",
    )

    require(
        contract.get("execution_mode")
        == "VOCABULARY_STAGING_ONLY",
        "Invalid execution mode",
    )

    require(
        contract.get("publication_ready") is False,
        "Publication is not permitted",
    )

    version = contract.get("version_id")
    attempt = contract.get("attempt_id")

    require(
        valid_sha256(version),
        "Invalid vocabulary version",
    )

    require(
        isinstance(attempt, str)
        and ATTEMPT_PATTERN.fullmatch(attempt),
        "Invalid attempt ID",
    )

    content = dict(contract)
    expected = content.pop("contract_sha256", None)

    require(
        valid_sha256(expected)
        and digest(content) == expected,
        "Contract SHA256 mismatch",
    )

    require(
        contract.get("schema_sha256")
        == digest(schema_document()),
        "Vocabulary schema SHA256 mismatch",
    )

    raw_prefix = f"{PREFIX}/raw/version={version}"

    delta_prefix = (
        f"s3a://{BUCKET}/{PREFIX}/delta/"
        f"version={version}/attempt={attempt}"
    )

    require(
        contract.get("delta_prefix") == delta_prefix,
        "Invalid Delta prefix",
    )

    validate_receipt(
        contract.get("raw_manifest_receipt"),
        f"{raw_prefix}/manifest.json",
    )

    validate_receipt(
        contract.get("raw_marker_receipt"),
        f"{raw_prefix}/_SUCCESS",
    )

    tables = contract.get("tables")

    require(
        isinstance(tables, dict)
        and set(tables) == set(SCHEMAS),
        "Invalid vocabulary table set",
    )

    for table, entry in tables.items():
        require(
            isinstance(entry, dict),
            "Invalid table contract",
        )

        key = f"{raw_prefix}/tables/{table}.csv"

        validate_receipt(
            entry.get("source_receipt"),
            key,
        )

        require(
            entry.get("source_path")
            == f"s3a://{BUCKET}/{key}",
            "Invalid source path",
        )

        require(
            entry.get("target_path")
            == f"{delta_prefix}/{table.lower()}",
            "Invalid target path",
        )

    require(
        len(canonical_bytes(contract))
        <= MAX_CONTRACT_BYTES,
        "Contract exceeds size limit",
    )

    return contract


def load_contract(path):
    with Path(path).open("rb") as stream:
        payload = stream.read(MAX_CONTRACT_BYTES + 1)

    require(
        0 < len(payload) <= MAX_CONTRACT_BYTES,
        "Invalid contract size",
    )

    contract = json.loads(payload)

    require(
        canonical_bytes(contract) == payload,
        "Noncanonical execution contract",
    )

    return validate_contract(contract)
