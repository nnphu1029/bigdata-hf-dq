"""Read and verify committed harmonization staging attempts."""

import argparse
import hashlib
import hmac
import json
import re

from lakehouse.bronze_reader import get_s3_client
from lakehouse.compile_mapping_plan_v3 import compile_batch
from lakehouse.mapping_storage import (
    encode_json,
    validate_source,
    validate_id,
    MAX_ARTIFACT_BYTES,
)


BUCKET = "silver"
PREFIX = "harmonization_staging_v4"
MAX_MARKER_BYTES = 64 * 1024

EVENT_TABLES = {
    "condition_occurrence",
    "measurement",
    "drug_exposure",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def staging_prefix(source, batch_id, approval_id, attempt_id):

    validate_source(source)
    validate_id(batch_id, "batch ID")
    validate_id(approval_id, "approval ID")
    validate_id(attempt_id, "attempt ID")

    return (
        f"{PREFIX}/source={source}/"
        f"batch_id={batch_id}/"
        f"approval_id={approval_id}/"
        f"attempt_id={attempt_id}/"
    )


def read_json(s3, key, max_bytes, expected_sha256=None):

    response = s3.get_object(
        Bucket=BUCKET,
        Key=key,
    )

    body = response["Body"]

    try:
        size = response["ContentLength"]

        require(
            type(size) is int and 0 < size <= max_bytes,
            "Invalid artifact size",
        )

        payload = body.read(size + 1)

    finally:
        body.close()

    require(
        len(payload) == size,
        "Artifact size mismatch",
    )

    digest = hashlib.sha256(payload).hexdigest()

    if expected_sha256 is not None:
        require(
            hmac.compare_digest(digest, expected_sha256),
            "Artifact SHA256 mismatch",
        )

    value = json.loads(payload)

    require(
        isinstance(value, dict),
        "Invalid JSON artifact",
    )

    require(
        encode_json(value) == payload,
        "Non-canonical JSON artifact",
    )

    receipt = {
        "bucket": BUCKET,
        "key": key,
        "etag": response["ETag"],
        "version_id": response.get("VersionId"),
        "sha256": digest,
        "size_bytes": size,
    }

    return value, receipt


def count(value, name):

    require(
        type(value) is int and value >= 0,
        f"Invalid count: {name}",
    )

    return value


def verify_report(report, plan, prefix):

    tables = report["tables"]
    details = report["details"]

    require(
        isinstance(tables, dict)
        and isinstance(details, dict),
        "Invalid table statistics",
    )

    expected = set(plan["tables"])

    require(
        "person" in expected
        and expected <= EVENT_TABLES | {"person"},
        "Invalid executable tables",
    )

    require(
        set(tables) == set(details) == expected,
        "Staged table mismatch",
    )

    artifacts = expected | {
        "_person_key_map",
        "_person_lineage",
        "_quarantine",
    }

    artifacts |= {
        f"_{table}_lineage"
        for table in expected - {"person"}
    }

    require(
        report["artifacts"] == sorted(artifacts),
        "Staging artifact mismatch",
    )

    require(
        report["staging_path"] ==
        f"s3a://{BUCKET}/{prefix.rstrip('/')}",
        "Staging path mismatch",
    )

    require(
        report["schema_issues"] == plan["issues"],
        "Schema issue mismatch",
    )

    quarantine_by_table = {}

    for table in sorted(expected):

        rows = count(tables[table], table)
        detail = details[table]

        if table == "person":

            source = count(
                detail["source_observations"],
                "person source",
            )

            accepted = count(
                detail["accepted_observations"],
                "person accepted",
            )

            rejected = count(
                detail["quarantined_observations"],
                "person quarantined",
            )

            unique = count(
                detail["unique_persons"],
                "unique persons",
            )

            expected_source = sum(
                dataset["source"]["total_rows"]
                for dataset in plan["datasets"]
                if "person" in dataset["tables"]
            )

            require(
                source == expected_source,
                "Person source count mismatch",
            )

            require(
                source == accepted + rejected,
                "Person reconciliation failed",
            )

            require(
                0 < rows == unique <= accepted,
                "Person count mismatch",
            )

        else:

            candidates = count(
                detail["candidates"],
                f"{table} candidates",
            )

            accepted = count(
                detail["accepted"],
                f"{table} accepted",
            )

            rejected = count(
                detail["quarantined"],
                f"{table} quarantined",
            )

            require(
                candidates == accepted + rejected,
                f"{table} reconciliation failed",
            )

            require(
                rows == accepted,
                f"{table} accepted count mismatch",
            )

        quarantine_by_table[table] = rejected

    summary = report["record_quarantine_summary"]

    require(
        isinstance(summary, list),
        "Invalid quarantine summary",
    )

    observed = dict.fromkeys(expected, 0)
    seen = set()

    for item in summary:

        table = item["target_table"]
        reason = item["reason_code"]

        require(
            table in expected,
            "Unknown quarantine table",
        )

        require(
            isinstance(reason, str)
            and re.fullmatch(r"[A-Z][A-Z0-9_]*", reason),
            "Invalid quarantine reason",
        )

        key = (table, reason)

        require(
            key not in seen,
            "Duplicate quarantine summary",
        )

        seen.add(key)

        amount = count(
            item["count"],
            "quarantine summary",
        )

        require(
            amount > 0,
            "Empty quarantine summary entry",
        )

        observed[table] += amount

    require(
        observed == quarantine_by_table,
        "Quarantine table count mismatch",
    )

    total = count(
        report["record_quarantine_count"],
        "total quarantine",
    )

    require(
        total == sum(observed.values()),
        "Quarantine total mismatch",
    )

    expected_status = (
        "STAGED_PARTIAL"
        if plan["issues"] or total
        else "STAGED_COMPLETE"
    )

    require(
        report["status"] == expected_status,
        "Invalid staging status",
    )

    return artifacts


def read_verified_staging(
    s3,
    source,
    batch_id,
    approval_id,
    attempt_id,
    *,
    allow_partial=False,
):

    prefix = staging_prefix(
        source, batch_id, approval_id, attempt_id
    )

    identity = {
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
        "attempt_id": attempt_id,
    }

    marker, marker_receipt = read_json(
        s3,
        prefix + "_STAGED",
        MAX_MARKER_BYTES,
    )

    require(
        type(marker["schema_version"]) is int
        and marker["schema_version"] == 1,
        "Unsupported marker version",
    )

    for field, expected in identity.items():
        require(
            marker[field] == expected,
            f"Marker identity mismatch: {field}",
        )

    report_key = prefix + "_stage_report.json"

    require(
        marker["report_key"] == report_key,
        "Invalid stage report key",
    )

    digest = marker["report_sha256"]

    require(
        isinstance(digest, str)
        and re.fullmatch(r"[a-f0-9]{64}", digest),
        "Invalid report SHA256",
    )

    report, report_receipt = read_json(
        s3,
        report_key,
        MAX_ARTIFACT_BYTES,
        expected_sha256=digest,
    )

    require(
        type(report["schema_version"]) is int
        and report["schema_version"] == 1,
        "Unsupported report version",
    )

    for field in (
        *identity,
        "plan_sha256",
        "plan_status",
        "status",
    ):
        require(
            report[field] == marker[field],
            f"Marker/report mismatch: {field}",
        )

    plan = compile_batch(
        s3, source, batch_id, approval_id
    )

    require(
        plan["format_version"] == 4
        and plan["execution_mode"] == "STAGING_ONLY",
        "Unsupported execution plan",
    )

    allowed = {"READY"}

    if allow_partial is True:
        allowed.add("PARTIAL_READY")

    require(
        plan["status"] in allowed,
        "Execution plan not permitted",
    )

    require(
        plan["plan_sha256"] == marker["plan_sha256"]
        and plan["status"] == marker["plan_status"],
        "Authoritative plan mismatch",
    )

    artifacts = verify_report(
        report, plan, prefix
    )

    delta_logs = {}

    for name in sorted(artifacts):

        key = (
            prefix + name
            + "/_delta_log/00000000000000000000.json"
        )

        response = s3.head_object(
            Bucket=BUCKET,
            Key=key,
        )

        require(
            response["ContentLength"] > 0,
            "Empty Delta transaction log",
        )

        delta_logs[name] = {
            "key": key,
            "etag": response["ETag"],
            "version_id": response.get("VersionId"),
            "size_bytes": response["ContentLength"],
        }

    # Confirm the metadata did not change during verification.
    for receipt in (marker_receipt, report_receipt):

        response = s3.head_object(
            Bucket=BUCKET,
            Key=receipt["key"],
            IfMatch=receipt["etag"],
        )

        require(
            response["ETag"] == receipt["etag"]
            and response["ContentLength"] == receipt["size_bytes"]
            and response.get("VersionId") == receipt["version_id"],
            "Staging metadata changed during verification",
        )

    return {
        "status": "STAGING_METADATA_VERIFIED",
        "publication_ready": False,
        "marker": marker,
        "marker_receipt": marker_receipt,
        "report": report,
        "report_receipt": report_receipt,
        "plan": plan,
        "delta_logs": delta_logs,
    }


def main():

    parser = argparse.ArgumentParser()

    for field in (
        "source",
        "batch-id",
        "approval-id",
        "attempt-id",
    ):
        parser.add_argument("--" + field, required=True)

    parser.add_argument(
        "--allow-partial",
        action="store_true",
    )

    args = parser.parse_args()

    s3 = get_s3_client()

    try:
        result = read_verified_staging(
            s3,
            args.source,
            args.batch_id,
            args.approval_id,
            args.attempt_id,
            allow_partial=args.allow_partial,
        )

        report = result["report"]

        print(json.dumps({
            "status": result["status"],
            "publication_ready": result["publication_ready"],
            "attempt_id": args.attempt_id,
            "staging_status": report["status"],
            "tables": report["tables"],
            "artifacts_verified": len(result["delta_logs"]),
            "record_quarantine_count":
                report["record_quarantine_count"],
            "schema_issues": len(report["schema_issues"]),
        }, indent=2))

        print(
            "===== STAGING METADATA VERIFICATION PASSED ====="
        )

    finally:
        s3.close()


if __name__ == "__main__":
    main()
