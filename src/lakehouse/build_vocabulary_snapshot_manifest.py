"""Build a candidate manifest for a staged vocabulary snapshot."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from .vocabulary_contract import (
    build_contract,
    canonical_bytes,
    BUCKET,
)

from .vocabulary_reader import read_verified_raw

from .run_vocabulary_process import (
    get_s3_client,
    verify_staging,
)


MAX_METADATA_BYTES = 16 * 1024 * 1024

EXPECTED_TABLES = {
    "DOMAIN",
    "VOCABULARY",
    "CONCEPT_CLASS",
    "RELATIONSHIP",
    "CONCEPT",
    "CONCEPT_RELATIONSHIP",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(payload):
    return hashlib.sha256(payload).hexdigest()


def head_receipt(s3, key):
    head = s3.head_object(
        Bucket=BUCKET,
        Key=key,
    )

    version = head.get("VersionId")
    etag = head.get("ETag")
    size = head["ContentLength"]

    require(
        isinstance(version, str)
        and version not in ("", "null"),
        f"Missing object version: {key}",
    )

    require(
        isinstance(etag, str) and etag,
        f"Missing ETag: {key}",
    )

    require(
        type(size) is int and size > 0,
        f"Invalid object size: {key}",
    )

    return {
        "bucket": BUCKET,
        "key": key,
        "version_id": version,
        "etag": etag,
        "size_bytes": size,
    }


def read_metadata(s3, key):
    receipt = head_receipt(s3, key)

    require(
        receipt["size_bytes"] <= MAX_METADATA_BYTES,
        f"Metadata too large: {key}",
    )

    response = s3.get_object(
        Bucket=BUCKET,
        Key=key,
        VersionId=receipt["version_id"],
        IfMatch=receipt["etag"],
    )

    body = response["Body"]

    try:
        payload = body.read(
            receipt["size_bytes"] + 1
        )
    finally:
        body.close()

    require(
        len(payload) == receipt["size_bytes"],
        f"Metadata size mismatch: {key}",
    )

    require(
        head_receipt(s3, key) == receipt,
        f"Object changed during read: {key}",
    )

    receipt["sha256"] = sha256(payload)

    return payload, receipt


def read_validation(path, version, attempt):
    path = Path(path)

    require(
        0 < path.stat().st_size
        <= MAX_METADATA_BYTES,
        "Invalid validation report size",
    )

    payload = path.read_bytes()
    report = json.loads(payload)

    require(
        canonical_bytes(report) == payload,
        "Non-canonical validation report",
    )

    require(
        report["status"]
        == "VALIDATION_EVIDENCE_COLLECTED"
        and report["version_id"] == version
        and report["attempt_id"] == attempt
        and report["snapshot_version"] == 0
        and report["publication_ready"] is False,
        "Invalid validation report identity",
    )

    unsigned = dict(report)
    expected_hash = unsigned.pop("report_sha256")

    require(
        sha256(canonical_bytes(unsigned))
        == expected_hash,
        "Validation report checksum mismatch",
    )

    return report, {
        "sha256": sha256(payload),
        "report_sha256": expected_hash,
        "size_bytes": len(payload),
    }


def collect_delta_objects(s3, table, entry):
    path = entry["target_path"]

    require(
        path.startswith(f"s3a://{BUCKET}/"),
        f"Invalid Delta path: {table}",
    )

    prefix = path.removeprefix(
        f"s3a://{BUCKET}/"
    )

    log_key = (
        f"{prefix}/_delta_log/"
        "00000000000000000000.json"
    )

    payload, log_receipt = read_metadata(
        s3, log_key
    )

    files = []
    seen = set()

    for line in payload.splitlines():
        action = json.loads(line)

        require(
            "remove" not in action,
            f"Unexpected remove action: {table}",
        )

        if "add" not in action:
            continue

        add = action["add"]
        name = add["path"]

        require(
            re.fullmatch(
                r"[A-Za-z0-9_.-]+\.parquet",
                name,
            ) is not None,
            f"Unexpected Parquet path: {name}",
        )

        require(
            name not in seen,
            f"Duplicate Delta file: {name}",
        )

        require(
            add.get("partitionValues", {}) == {},
            f"Unexpected partition: {table}",
        )

        seen.add(name)

        receipt = head_receipt(
            s3, f"{prefix}/{name}"
        )

        require(
            receipt["size_bytes"] == add["size"],
            f"Parquet size mismatch: {name}",
        )

        files.append(receipt)

    require(
        len(files) == entry["data_file_count"]
        and len(files) > 0,
        f"Delta file count mismatch: {table}",
    )

    return {
        "table": table,
        "target_path": path,
        "snapshot_version": 0,
        "row_count": entry["target_rows"],
        "transaction_log": log_receipt,
        "data_files": sorted(
            files, key=lambda item: item["key"]
        ),
        "data_file_count": len(files),
        "data_size_bytes": sum(
            item["size_bytes"]
            for item in files
        ),
    }


def verify_current(s3, receipt):
    current = head_receipt(
        s3, receipt["key"]
    )

    expected = {
        key: receipt[key]
        for key in (
            "bucket",
            "key",
            "version_id",
            "etag",
            "size_bytes",
        )
    }

    require(
        current == expected,
        f"Object identity changed: {receipt['key']}",
    )


def execute(args):
    s3 = get_s3_client()

    validation, validation_receipt = read_validation(
        args.validation,
        args.version,
        args.attempt,
    )

    raw = read_verified_raw(
        s3, args.version
    )

    contract = build_contract(
        raw, attempt_id=args.attempt
    )

    verify_staging(s3, contract)

    prefix = contract["delta_prefix"].removeprefix(
        f"s3a://{BUCKET}/"
    )

    payload, stage_receipt = read_metadata(
        s3, f"{prefix}/_stage_report.json"
    )

    stage = json.loads(payload)

    require(
        stage["status"] == "VOCABULARY_DELTA_STAGED"
        and stage["version_id"] == args.version
        and stage["attempt_id"] == args.attempt
        and stage["contract_sha256"]
        == contract["contract_sha256"]
        and stage["publication_ready"] is False,
        "Invalid staging report identity",
    )

    require(
        set(stage["tables"]) == EXPECTED_TABLES,
        "Invalid staging table set",
    )

    structure = validation["reports"]["structure"]["tables"]

    if isinstance(structure, dict):
        structure = list(structure.values())

    validated_rows = {
        item["table"]: item["actual_rows"]
        for item in structure
    }

    tables = {}

    for table in sorted(EXPECTED_TABLES):
        entry = stage["tables"][table]

        require(
            entry["target_rows"]
            == validated_rows[table],
            f"Validation row count mismatch: {table}",
        )

        tables[table] = collect_delta_objects(
            s3, table, entry
        )

        print(
            f"[PASS] {table}: "
            f"{tables[table]['row_count']} rows, "
            f"{tables[table]['data_file_count']} files",
            flush=True,
        )

    total_rows = sum(
        table["row_count"]
        for table in tables.values()
    )

    total_files = sum(
        table["data_file_count"]
        for table in tables.values()
    )

    require(
        total_rows == stage["total_target_rows"]
        == validation["summary"]["total_rows"],
        "Total row count mismatch",
    )

    require(
        total_files == stage["total_data_files"],
        "Total file count mismatch",
    )

    # Recheck current object identities.
    verify_current(s3, stage_receipt)

    for table in tables.values():
        verify_current(
            s3, table["transaction_log"]
        )

        for receipt in table["data_files"]:
            verify_current(s3, receipt)

    raw_after = read_verified_raw(
        s3, args.version
    )

    contract_after = build_contract(
        raw_after,
        attempt_id=args.attempt,
    )

    require(
        raw_after["manifest"] == raw["manifest"]
        and canonical_bytes(contract_after)
        == canonical_bytes(contract),
        "Raw vocabulary identity changed",
    )

    print(
        "[PASS] Raw vocabulary contract reverified",
        flush=True,
    )

    verify_staging(s3, contract)
    verify_current(s3, stage_receipt)

    manifest = {
        "schema_version": 1,
        "status": "VOCABULARY_MANIFEST_CANDIDATE",
        "version_id": args.version,
        "attempt_id": args.attempt,
        "as_of_date": validation["as_of_date"],
        "contract_sha256": contract["contract_sha256"],
        "schema_sha256": contract["schema_sha256"],
        "snapshot_version": 0,
        "raw_manifest_receipt":
            contract["raw_manifest_receipt"],
        "raw_marker_receipt":
            contract["raw_marker_receipt"],
        "raw_artifacts": raw["manifest"]["artifacts"],
        "staging_report_receipt": stage_receipt,
        "validation_report": validation_receipt,
        "tables": tables,
        "summary": {
            "total_rows": total_rows,
            "total_tables": len(tables),
            "total_data_files": total_files,
            "total_data_size_bytes": sum(
                table["data_size_bytes"]
                for table in tables.values()
            ),
        },
        "publication_ready": False,
    }

    manifest["manifest_sha256"] = sha256(
        canonical_bytes(manifest)
    )

    output = Path(args.output)
    output.parent.mkdir(
        parents=True, exist_ok=True
    )

    with output.open("xb") as stream:
        stream.write(
            canonical_bytes(manifest)
        )

    print(json.dumps({
        "status": manifest["status"],
        "output": str(output),
        "manifest_sha256":
            manifest["manifest_sha256"],
        "summary": manifest["summary"],
        "publication_ready": False,
    }, indent=2))

    print("[PASS] Snapshot manifest created")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--version", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--validation", required=True)
    parser.add_argument("--output", required=True)

    args = parser.parse_args()

    require(
        re.fullmatch(r"[0-9a-f]{64}", args.version),
        "Invalid version",
    )

    require(
        re.fullmatch(r"[0-9a-f]{32}", args.attempt),
        "Invalid attempt",
    )

    execute(args)


if __name__ == "__main__":
    main()
