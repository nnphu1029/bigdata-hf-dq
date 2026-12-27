"""Publish validated OMOP snapshots without copying Delta data."""

import argparse
import hashlib
import json
import re

from botocore.exceptions import ClientError

from lakehouse.bronze_reader import get_s3_client
from lakehouse.staging_reader_v4 import read_verified_staging
from lakehouse.validation_contract_v4 import (
    build_contract,
    canonical_bytes,
    MAX_BYTES,
)
from lakehouse.run_validation_v4 import verify_validation_result


BUCKET = "silver"


def read_json(s3, key, expected_sha=None):

    response = s3.get_object(Bucket=BUCKET, Key=key)
    body = response["Body"]

    try:
        payload = body.read(MAX_BYTES + 1)
    finally:
        body.close()

    if not payload or len(payload) > MAX_BYTES:
        raise RuntimeError("Invalid metadata size")

    sha = hashlib.sha256(payload).hexdigest()

    if expected_sha is not None and sha != expected_sha:
        raise RuntimeError("Metadata SHA256 mismatch")

    document = json.loads(payload)

    if canonical_bytes(document) != payload:
        raise RuntimeError("Non-canonical metadata")

    return document


def identity_prefix(source, batch_id, approval_id, attempt_id):

    if not re.fullmatch(r"[A-Za-z0-9_-]+", source):
        raise ValueError("Invalid source")

    for value in (batch_id, approval_id, attempt_id):
        if not re.fullmatch(r"[a-f0-9]{32}", value):
            raise ValueError("Invalid identifier")

    return (
        f"source={source}/"
        f"batch_id={batch_id}/"
        f"approval_id={approval_id}/"
        f"attempt_id={attempt_id}"
    )


def write_once(s3, key, document):

    payload = canonical_bytes(document)

    try:
        s3.put_object(
            Bucket=BUCKET,
            Key=key,
            Body=payload,
            ContentType="application/json",
            Metadata={
                "sha256": hashlib.sha256(payload).hexdigest()
            },
            IfNoneMatch="*",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in (
            "412", "PreconditionFailed"
        ):
            raise

    stored = read_json(s3, key)

    if canonical_bytes(stored) != payload:
        raise RuntimeError("Publication conflict")

    return key


def build_manifest(
    s3,
    source,
    batch_id,
    approval_id,
    attempt_id,
    report_sha,
    allow_partial=False,
):

    prefix = identity_prefix(
        source, batch_id, approval_id, attempt_id
    )

    if not re.fullmatch(r"[a-f0-9]{64}", report_sha):
        raise ValueError("Invalid validation report SHA256")

    verified = read_verified_staging(
        s3,
        source,
        batch_id,
        approval_id,
        attempt_id,
        allow_partial=allow_partial,
    )

    contract = build_contract(verified)

    report_key = (
        f"harmonization_validation_v4/{prefix}/"
        f"{report_sha}/validation_report.json"
    )

    report = read_json(s3, report_key, report_sha)

    if report["status"] != "VALIDATED":
        raise RuntimeError("Validation report not accepted")

    for field in (
        "source",
        "batch_id",
        "approval_id",
        "attempt_id",
        "contract_sha256",
        "plan_sha256",
        "staging_path",
        "snapshot_version",
        "tables",
        "artifacts",
        "record_quarantine_count",
    ):
        if report[field] != contract[field]:
            raise RuntimeError(
                f"Validation report mismatch: {field}"
            )

    verify_validation_result(
        report["validation"], contract
    )

    staging_status = verified["report"]["status"]

    if staging_status == "STAGED_PARTIAL" and not allow_partial:
        raise RuntimeError("Partial publication not authorized")

    return {
        "schema_version": 1,
        "status": "PUBLISHED",
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
        "attempt_id": attempt_id,
        "staging_status": staging_status,
        "partial": staging_status == "STAGED_PARTIAL",
        "contract_sha256": contract["contract_sha256"],
        "plan_sha256": contract["plan_sha256"],
        "validation_report_key": report_key,
        "validation_report_sha256": report_sha,
        "snapshot_version": contract["snapshot_version"],
        "tables": contract["tables"],
        "record_quarantine_count": (
            contract["record_quarantine_count"]
        ),
        "artifacts": {
            name: {
                "path": f"{contract['staging_path']}/{name}",
                "version": contract["snapshot_version"],
                "delta_log_receipt": contract["delta_logs"][name],
            }
            for name in contract["artifacts"]
        },
    }


def publish(
    s3,
    source,
    batch_id,
    approval_id,
    attempt_id,
    report_sha,
    allow_partial=False,
):

    manifest = build_manifest(
        s3,
        source,
        batch_id,
        approval_id,
        attempt_id,
        report_sha,
        allow_partial,
    )

    prefix = identity_prefix(
        source, batch_id, approval_id, attempt_id
    )

    key = (
        f"harmonization_published_v4/{prefix}/manifest.json"
    )

    write_once(s3, key, manifest)

    return {
        "manifest_key": key,
        "manifest": manifest,
    }


def read_published(
    s3,
    source,
    batch_id,
    approval_id,
    attempt_id,
    allow_partial=False,
):

    prefix = identity_prefix(
        source, batch_id, approval_id, attempt_id
    )

    key = (
        f"harmonization_published_v4/{prefix}/manifest.json"
    )

    manifest = read_json(s3, key)

    if manifest["status"] != "PUBLISHED":
        raise RuntimeError("Snapshot is not published")

    expected = build_manifest(
        s3,
        source,
        batch_id,
        approval_id,
        attempt_id,
        manifest["validation_report_sha256"],
        allow_partial,
    )

    if canonical_bytes(manifest) != canonical_bytes(expected):
        raise RuntimeError("Published snapshot identity changed")

    return manifest


def open_published_table(spark, manifest, table):

    if manifest["status"] != "PUBLISHED":
        raise RuntimeError("Snapshot is not published")

    if table not in manifest["artifacts"]:
        raise ValueError(f"Unknown published artifact: {table}")

    artifact = manifest["artifacts"][table]

    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


def main():

    parser = argparse.ArgumentParser()

    for field in (
        "source",
        "batch-id",
        "approval-id",
        "attempt-id",
        "report-sha",
    ):
        parser.add_argument("--" + field, required=True)

    parser.add_argument("--allow-partial", action="store_true")

    args = parser.parse_args()

    s3 = get_s3_client()

    try:
        result = publish(
            s3,
            args.source,
            args.batch_id,
            args.approval_id,
            args.attempt_id,
            args.report_sha,
            args.allow_partial,
        )

        print(json.dumps(result, indent=2, ensure_ascii=False))
    finally:
        s3.close()


if __name__ == "__main__":
    main()
