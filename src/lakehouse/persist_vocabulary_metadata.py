"""Persist verified vocabulary candidate metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from botocore.exceptions import ClientError

from .build_vocabulary_snapshot_manifest import (
    get_s3_client,
    head_receipt,
    read_metadata,
    read_validation,
    verify_current,
    canonical_bytes,
    require,
    BUCKET,
    MAX_METADATA_BYTES,
)


def sha256(payload):
    return hashlib.sha256(payload).hexdigest()


def read_manifest(path, version, attempt):
    path = Path(path)

    require(
        0 < path.stat().st_size <= MAX_METADATA_BYTES,
        "Invalid manifest size",
    )

    payload = path.read_bytes()
    manifest = json.loads(payload)

    require(
        canonical_bytes(manifest) == payload,
        "Non-canonical manifest",
    )

    require(
        manifest["status"]
        == "VOCABULARY_MANIFEST_CANDIDATE"
        and manifest["version_id"] == version
        and manifest["attempt_id"] == attempt
        and manifest["snapshot_version"] == 0
        and manifest["publication_ready"] is False,
        "Invalid manifest identity",
    )

    unsigned = dict(manifest)
    expected = unsigned.pop("manifest_sha256")

    require(
        sha256(canonical_bytes(unsigned)) == expected,
        "Manifest checksum mismatch",
    )

    return manifest, payload


def collect_receipts(manifest):
    receipts = [
        manifest["raw_manifest_receipt"],
        manifest["raw_marker_receipt"],
        manifest["staging_report_receipt"],
    ]

    receipts.extend(
        manifest["raw_artifacts"].values()
    )

    for table in manifest["tables"].values():
        receipts.append(table["transaction_log"])
        receipts.extend(table["data_files"])

    return receipts


def verify_snapshot(s3, manifest):
    receipts = collect_receipts(manifest)

    for receipt in receipts:
        require(
            receipt["bucket"] == BUCKET,
            "Unexpected object bucket",
        )

        verify_current(s3, receipt)

    print(
        f"[PASS] {len(receipts)} snapshot object identities",
        flush=True,
    )


def put_immutable(s3, key, payload):
    require(
        0 < len(payload) <= MAX_METADATA_BYTES,
        "Invalid metadata payload size",
    )

    created = False

    try:
        response = s3.put_object(
            Bucket=BUCKET,
            Key=key,
            Body=payload,
            ContentType="application/json",
            IfNoneMatch="*",
        )

        created = True

    except ClientError as exc:
        status = exc.response.get(
            "ResponseMetadata", {}
        ).get("HTTPStatusCode")

        if status != 412:
            raise

    remote, receipt = read_metadata(s3, key)

    require(
        remote == payload,
        f"Existing metadata differs: {key}",
    )

    require(
        receipt["sha256"] == sha256(payload),
        f"Metadata checksum mismatch: {key}",
    )

    if created:
        require(
            response.get("VersionId")
            == receipt["version_id"],
            f"Object version changed: {key}",
        )

    print(
        f"[PASS] {'CREATED' if created else 'REUSED'}: {key}",
        flush=True,
    )

    return receipt


def execute(args):
    s3 = get_s3_client()

    validation, validation_identity = read_validation(
        args.validation,
        args.version,
        args.attempt,
    )

    manifest, manifest_payload = read_manifest(
        args.manifest,
        args.version,
        args.attempt,
    )

    require(
        manifest["validation_report"]
        == validation_identity,
        "Validation report does not match manifest",
    )

    require(
        manifest["as_of_date"]
        == validation["as_of_date"],
        "Validation reference date mismatch",
    )

    require(
        manifest["summary"]["total_rows"]
        == validation["summary"]["total_rows"],
        "Validation row count mismatch",
    )

    verify_snapshot(s3, manifest)

    prefix = (
        "omop/vocabulary/metadata/candidates/"
        f"version={args.version}/"
        f"attempt={args.attempt}"
    )

    validation_receipt = put_immutable(
        s3,
        f"{prefix}/validation_report.json",
        canonical_bytes(validation),
    )

    manifest_receipt = put_immutable(
        s3,
        f"{prefix}/manifest.json",
        manifest_payload,
    )

    verify_snapshot(s3, manifest)

    verify_current(s3, validation_receipt)
    verify_current(s3, manifest_receipt)

    marker = {
        "schema_version": 1,
        "status": "VOCABULARY_CANDIDATE_PERSISTED",
        "version_id": args.version,
        "attempt_id": args.attempt,
        "snapshot_version": 0,
        "as_of_date": manifest["as_of_date"],
        "manifest_receipt": manifest_receipt,
        "validation_report_receipt": validation_receipt,
        "publication_ready": False,
    }

    marker_receipt = put_immutable(
        s3,
        f"{prefix}/_CANDIDATE_SUCCESS",
        canonical_bytes(marker),
    )

    verify_current(s3, marker_receipt)
    verify_current(s3, manifest_receipt)
    verify_current(s3, validation_receipt)

    verify_snapshot(s3, manifest)

    print(json.dumps({
        "status": marker["status"],
        "bucket": BUCKET,
        "prefix": prefix,
        "metadata_objects": 3,
        "manifest_receipt": manifest_receipt,
        "validation_report_receipt": validation_receipt,
        "marker_receipt": marker_receipt,
        "publication_ready": False,
    }, indent=2))

    print("[PASS] Vocabulary candidate metadata persisted")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--version", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--validation", required=True)
    parser.add_argument("--manifest", required=True)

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
