"""Import versioned Athena vocabulary artifacts into Silo."""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from zipfile import ZipFile

from .bronze_reader import get_s3_client

from .vocabulary_manifest import (
    BUCKET,
    PREFIX,
    TABLE_SCHEMAS,
    build_manifest,
    canonical_bytes,
)

from .vocabulary_storage import (
    CHUNK_SIZE,
    file_identity,
    store_file,
    verify_remote,
    require,
)


WORK_ROOT = Path(
    "/data/medharmoniq/vocabulary/work"
)


def extract_table(archive, name, target, expected_size):
    digest = hashlib.sha256()
    received = 0

    with archive.open(name) as source:
        with target.open("xb") as output:
            while chunk := source.read(CHUNK_SIZE):
                received += len(chunk)

                require(
                    received <= expected_size,
                    f"Unexpected extracted size: {name}",
                )

                digest.update(chunk)
                output.write(chunk)

    require(
        received == expected_size,
        f"Incomplete extraction: {name}",
    )

    return digest.hexdigest()


def store_metadata(s3, work, key, payload):
    data = canonical_bytes(payload)
    path = work / key.rsplit("/", 1)[-1]

    path.write_bytes(data)

    result = store_file(
        s3,
        path,
        key,
        expected_sha256=hashlib.sha256(data).hexdigest(),
        expected_size=len(data),
    )

    return result["receipt"]


def print_result(name, result):
    receipt = result["receipt"]

    print(
        f"[PASS] {name}: "
        f"{result['action']}, "
        f"{receipt['size_bytes']} bytes",
        flush=True,
    )


def verify_receipt_current(s3, receipt):
    current = s3.head_object(
        Bucket=BUCKET,
        Key=receipt["key"],
    )

    require(
        current.get("VersionId") == receipt["version_id"]
        and current.get("ETag") == receipt["etag"]
        and current["ContentLength"] == receipt["size_bytes"],
        f"Artifact changed: {receipt['key']}",
    )


def import_archive(s3, archive_path, work_root=WORK_ROOT):
    archive_path = Path(archive_path).resolve()
    work_root = Path(work_root)

    initial_identity = file_identity(archive_path)

    print(
        "===== SOURCE INSPECTION =====",
        flush=True,
    )

    source_manifest = build_manifest(
        archive_path,
        verify_crc=True,
    )

    version = source_manifest["version_id"]

    prefix = (
        f"{PREFIX}/raw/version={version}"
    )

    require(
        file_identity(archive_path) == initial_identity,
        "Source archive changed",
    )

    print(f"Vocabulary version: {version}", flush=True)

    work_root.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700,
    )

    receipts = {}

    with tempfile.TemporaryDirectory(
        prefix="import-",
        dir=work_root,
    ) as directory:
        work = Path(directory)

        print(
            "\n===== ORIGINAL ARCHIVE =====",
            flush=True,
        )

        source = source_manifest["source"]

        result = store_file(
            s3,
            archive_path,
            source["object_key"],
            expected_sha256=source["sha256"],
            expected_size=source["size_bytes"],
        )

        receipts["vocabulary.zip"] = result["receipt"]

        print_result("vocabulary.zip", result)

        print(
            "\n===== SELECTED TABLES =====",
            flush=True,
        )

        with ZipFile(archive_path) as archive:
            for table in sorted(TABLE_SCHEMAS):
                name = f"{table}.csv"
                entry = source_manifest["files"][name]
                target = work / name

                require(
                    file_identity(archive_path)
                    == initial_identity,
                    "Source archive changed",
                )

                print(
                    f"[INFO] Extracting {name}",
                    flush=True,
                )

                try:
                    digest = extract_table(
                        archive,
                        name,
                        target,
                        entry["size_bytes"],
                    )

                    result = store_file(
                        s3,
                        target,
                        entry["object_key"],
                        expected_sha256=digest,
                        expected_size=entry["size_bytes"],
                    )

                    receipts[name] = result["receipt"]

                    print_result(name, result)

                finally:
                    target.unlink(missing_ok=True)

        require(
            file_identity(archive_path)
            == initial_identity,
            "Source archive changed during import",
        )

        expected_names = {
            "vocabulary.zip",
            *(
                f"{table}.csv"
                for table in TABLE_SCHEMAS
            ),
        }

        require(
            set(receipts) == expected_names,
            "Incomplete artifact set",
        )

        print(
            "\n===== RAW ARTIFACT VERIFICATION =====",
            flush=True,
        )

        for name, receipt in sorted(receipts.items()):
            verify_receipt_current(s3, receipt)
            print(f"[PASS] {name}", flush=True)

        raw_manifest = {
            "schema_version": 1,
            "status": "RAW_IMPORTED",
            "version_id": version,
            "source_manifest": source_manifest,
            "artifacts": receipts,
            "summary": {
                "artifact_count": len(receipts),
                "table_count": len(TABLE_SCHEMAS),
                "total_stored_bytes": sum(
                    item["size_bytes"]
                    for item in receipts.values()
                ),
            },
            "publication_ready": False,
        }

        manifest_receipt = store_metadata(
            s3,
            work,
            f"{prefix}/manifest.json",
            raw_manifest,
        )

        print(
            "[PASS] Raw manifest stored",
            flush=True,
        )

        for receipt in receipts.values():
            verify_receipt_current(s3, receipt)

        verify_receipt_current(
            s3,
            manifest_receipt,
        )

        marker = {
            "schema_version": 1,
            "status": "RAW_IMPORTED",
            "version_id": version,
            "manifest_receipt": manifest_receipt,
            "artifact_count": len(receipts),
            "publication_ready": False,
        }

        marker_receipt = store_metadata(
            s3,
            work,
            f"{prefix}/_SUCCESS",
            marker,
        )

        for receipt in (
            *receipts.values(),
            manifest_receipt,
            marker_receipt,
        ):
            verify_receipt_current(s3, receipt)

        print(
            "[PASS] Raw success marker verified",
            flush=True,
        )

    return {
        "status": "RAW_IMPORTED",
        "version_id": version,
        "bucket": BUCKET,
        "prefix": prefix,
        "artifact_count": len(receipts),
        "table_count": len(TABLE_SCHEMAS),
        "total_stored_bytes": (
            raw_manifest["summary"]["total_stored_bytes"]
        ),
        "manifest_receipt": manifest_receipt,
        "marker_receipt": marker_receipt,
        "publication_ready": False,
    }


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--archive",
        required=True,
    )

    parser.add_argument(
        "--work-dir",
        default=str(WORK_ROOT),
    )

    args = parser.parse_args()

    s3 = get_s3_client()

    try:
        result = import_archive(
            s3,
            args.archive,
            args.work_dir,
        )

        print(json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        ))

        print(
            "===== VOCABULARY RAW IMPORT PASSED =====",
            flush=True,
        )

    finally:
        s3.close()


if __name__ == "__main__":
    main()
