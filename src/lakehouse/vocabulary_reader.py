"""Read and verify committed raw vocabulary imports."""

from __future__ import annotations

import argparse
import hashlib
import json
import re

from .bronze_reader import get_s3_client

from .vocabulary_manifest import (
    BUCKET,
    PREFIX,
    TABLE_SCHEMAS,
    canonical_bytes,
)

from .vocabulary_storage import (
    require,
    verify_remote,
)

MAX_METADATA_BYTES = 1024 * 1024


def validate_version(version):
    require(
        isinstance(version, str)
        and re.fullmatch(r"[0-9a-f]{64}", version),
        "Invalid vocabulary version",
    )


def validate_receipt(receipt, expected_key):
    require(
        isinstance(receipt, dict),
        "Invalid receipt",
    )

    require(
        receipt.get("bucket") == BUCKET
        and receipt.get("key") == expected_key,
        "Receipt location mismatch",
    )

    require(
        isinstance(receipt.get("version_id"), str)
        and receipt["version_id"] not in ("", "null"),
        "Invalid receipt Version ID",
    )

    require(
        isinstance(receipt.get("etag"), str)
        and bool(receipt["etag"]),
        "Invalid receipt ETag",
    )

    validate_version(receipt.get("sha256"))

    require(
        type(receipt.get("size_bytes")) is int
        and receipt["size_bytes"] > 0,
        "Invalid receipt size",
    )


def verify_current(s3, receipt):
    head = s3.head_object(
        Bucket=BUCKET,
        Key=receipt["key"],
    )

    require(
        head.get("VersionId") == receipt["version_id"]
        and head.get("ETag") == receipt["etag"]
        and head["ContentLength"] == receipt["size_bytes"],
        f"Artifact identity mismatch: {receipt['key']}",
    )


def read_metadata(s3, key, expected=None):
    args = {
        "Bucket": BUCKET,
        "Key": key,
    }

    if expected is not None:
        validate_receipt(expected, key)

        args["VersionId"] = expected["version_id"]
        args["IfMatch"] = expected["etag"]

    response = s3.get_object(**args)

    try:
        size = response["ContentLength"]

        require(
            0 < size <= MAX_METADATA_BYTES,
            "Invalid metadata size",
        )

        payload = response["Body"].read(size + 1)

    finally:
        response["Body"].close()

    require(
        len(payload) == size,
        "Incomplete metadata",
    )

    receipt = {
        "bucket": BUCKET,
        "key": key,
        "version_id": response.get("VersionId"),
        "etag": response.get("ETag"),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": size,
    }

    validate_receipt(receipt, key)

    if expected is not None:
        require(
            receipt == expected,
            "Metadata receipt mismatch",
        )

    value = json.loads(payload)

    require(
        isinstance(value, dict)
        and canonical_bytes(value) == payload,
        "Noncanonical metadata",
    )

    verify_current(s3, receipt)

    return value, receipt


def verify_source_manifest(source, version, prefix):
    require(
        isinstance(source, dict),
        "Invalid source manifest",
    )

    require(
        source.get("schema_version") == 1
        and source.get("status") == "SOURCE_INSPECTED"
        and source.get("bucket") == BUCKET
        and source.get("version_id") == version
        and source.get("publication_ready") is False,
        "Invalid source manifest identity",
    )

    content = dict(source)
    digest = content.pop("manifest_sha256", None)

    require(
        hashlib.sha256(
            canonical_bytes(content)
        ).hexdigest() == digest,
        "Source manifest SHA256 mismatch",
    )

    original = source["source"]

    require(
        original["sha256"] == version
        and original["crc_verified"] is True
        and original["object_key"] == (
            f"{prefix}/vocabulary.zip"
        ),
        "Invalid source archive identity",
    )

    files = source["files"]

    selected = {
        name for name, entry in files.items()
        if entry["selected"] is True
    }

    require(
        selected == {
            f"{table}.csv"
            for table in TABLE_SCHEMAS
        },
        "Invalid selected table set",
    )

    for table, columns in TABLE_SCHEMAS.items():
        name = f"{table}.csv"
        entry = files[name]

        require(
            entry["columns"] == list(columns)
            and entry["object_key"] == (
                f"{prefix}/tables/{name}"
            ),
            f"Invalid source table: {name}",
        )


def read_verified_raw(s3, version, *, full_scan=False):
    validate_version(version)

    prefix = f"{PREFIX}/raw/version={version}"

    marker, marker_receipt = read_metadata(
        s3,
        f"{prefix}/_SUCCESS",
    )

    require(
        marker.get("schema_version") == 1
        and marker.get("status") == "RAW_IMPORTED"
        and marker.get("version_id") == version
        and marker.get("artifact_count") == 7
        and marker.get("publication_ready") is False,
        "Invalid raw success marker",
    )

    manifest, manifest_receipt = read_metadata(
        s3,
        f"{prefix}/manifest.json",
        marker["manifest_receipt"],
    )

    require(
        manifest.get("schema_version") == 1
        and manifest.get("status") == "RAW_IMPORTED"
        and manifest.get("version_id") == version
        and manifest.get("publication_ready") is False,
        "Invalid raw manifest identity",
    )

    source = manifest["source_manifest"]

    verify_source_manifest(
        source,
        version,
        prefix,
    )

    artifacts = manifest["artifacts"]

    expected_names = {
        "vocabulary.zip",
        *(
            f"{table}.csv"
            for table in TABLE_SCHEMAS
        ),
    }

    require(
        set(artifacts) == expected_names,
        "Incomplete raw artifact set",
    )

    for name, receipt in sorted(artifacts.items()):
        if name == "vocabulary.zip":
            entry = source["source"]
        else:
            entry = source["files"][name]

        validate_receipt(
            receipt,
            entry["object_key"],
        )

        require(
            receipt["size_bytes"] == entry["size_bytes"],
            f"Artifact size mismatch: {name}",
        )

        if name == "vocabulary.zip":
            require(
                receipt["sha256"] == version,
                "Archive SHA256 mismatch",
            )

        if full_scan:
            verified = verify_remote(
                s3,
                receipt["key"],
                receipt["sha256"],
                receipt["size_bytes"],
                version_id=receipt["version_id"],
            )

            require(
                verified == receipt,
                f"Artifact receipt mismatch: {name}",
            )
        else:
            verify_current(s3, receipt)

        print(f"[PASS] {name}", flush=True)

    total = sum(
        item["size_bytes"]
        for item in artifacts.values()
    )

    require(
        manifest["summary"] == {
            "artifact_count": 7,
            "table_count": 6,
            "total_stored_bytes": total,
        },
        "Raw summary mismatch",
    )

    for receipt in (
        *artifacts.values(),
        manifest_receipt,
        marker_receipt,
    ):
        verify_current(s3, receipt)

    return {
        "status": "RAW_VERIFIED",
        "version_id": version,
        "artifact_count": len(artifacts),
        "table_count": len(TABLE_SCHEMAS),
        "total_stored_bytes": total,
        "full_scan_completed": full_scan,
        "publication_ready": False,
        "manifest": manifest,
        "manifest_receipt": manifest_receipt,
        "marker_receipt": marker_receipt,
    }


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--version", required=True)
    parser.add_argument("--full-scan", action="store_true")

    args = parser.parse_args()

    s3 = get_s3_client()

    try:
        result = read_verified_raw(
            s3,
            args.version,
            full_scan=args.full_scan,
        )

        summary = {
            key: value
            for key, value in result.items()
            if key != "manifest"
        }

        print(json.dumps(summary, indent=2))

        print(
            "===== VOCABULARY RAW VERIFICATION PASSED ====="
        )

    finally:
        s3.close()


if __name__ == "__main__":
    main()
