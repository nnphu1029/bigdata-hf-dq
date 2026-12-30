import hashlib
import json

from datetime import datetime, timezone

from boto3.s3.transfer import TransferConfig
from lakehouse import landing


BUCKET = landing.BUCKET
PREFIX = "raw"
SCHEMA_VERSION = 2
DATASET_SCHEMA_VERSION = 3
SUPPORTED_READY_VERSIONS = frozenset({2, 3})

BUFFER_SIZE = 8 * 1024 * 1024

COPY_CONFIG = TransferConfig(
    multipart_threshold=64 * 1024 * 1024,
    multipart_chunksize=64 * 1024 * 1024,
    max_concurrency=2
)


def batch_prefix(source, batch_id):
    prefix = landing.batch_prefix(source, batch_id)
    return PREFIX + prefix[len(landing.PREFIX):]


def manifest_digest(manifest):
    payload = json.dumps(
        manifest,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(payload).hexdigest()


def object_exists(s3, key):
    result = s3.list_objects_v2(
        Bucket=BUCKET,
        Prefix=key,
        MaxKeys=1
    )

    return any(
        item["Key"] == key
        for item in result.get("Contents", [])
    )


def batch_ready(s3, source, batch_id):
    return object_exists(
        s3,
        batch_prefix(source, batch_id) + "_SUCCESS"
    )


def read_json(s3, key):
    body = s3.get_object(
        Bucket=BUCKET,
        Key=key
    )["Body"]

    try:
        return json.loads(body.read())
    finally:
        body.close()


def write_json(s3, key, data):
    s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=json.dumps(
            data,
            ensure_ascii=False,
            indent=2
        ).encode("utf-8"),
        ContentType="application/json"
    )


def verify_object(s3, key, expected):
    response = s3.get_object(
        Bucket=BUCKET,
        Key=key
    )

    body = response["Body"]

    digest = hashlib.sha256()
    total_bytes = 0

    try:
        if response["ContentLength"] != expected["size_bytes"]:
            raise RuntimeError(f"Size mismatch: {key}")

        while True:
            chunk = body.read(BUFFER_SIZE)

            if not chunk:
                break

            digest.update(chunk)
            total_bytes += len(chunk)

    finally:
        body.close()

    if total_bytes != expected["size_bytes"]:
        raise RuntimeError(f"Read size mismatch: {key}")

    if digest.hexdigest() != expected["sha256"]:
        raise RuntimeError(f"SHA256 mismatch: {key}")

    return {
        "etag": response["ETag"],
        "version_id": response.get("VersionId"),
        "size_bytes": total_bytes
    }


def verify_identity(s3, file):
    head = s3.head_object(
        Bucket=BUCKET,
        Key=file["key"]
    )

    if head["ContentLength"] != file["size_bytes"]:
        raise RuntimeError("Bronze size changed")

    if head["ETag"] != file["etag"]:
        raise RuntimeError("Bronze ETag changed")

    if file.get("version_id") is not None:
        if head.get("VersionId") != file["version_id"]:
            raise RuntimeError("Bronze version changed")


def read_manifest(s3, source, batch_id):
    if not batch_ready(s3, source, batch_id):
        raise RuntimeError("Bronze batch is not ready")

    manifest = read_json(
        s3,
        batch_prefix(source, batch_id) + "manifest.json"
    )

    if (
        manifest["schema_version"] not in SUPPORTED_READY_VERSIONS
        or manifest["source"] != source
        or manifest["batch_id"] != batch_id
        or manifest["status"] != "READY"
    ):
        raise RuntimeError("Invalid Bronze manifest")

    return manifest


def prepare_batch(s3, source, batch_id, *, original=None):
    if original is None:
        original = landing.read_manifest(s3, source, batch_id)
    else:
        landing.validate_manifest(original, source, batch_id)

    digest = manifest_digest(original)

    src_prefix = landing.batch_prefix(source, batch_id)
    dst_prefix = batch_prefix(source, batch_id)

    if batch_ready(s3, source, batch_id):
        existing = read_manifest(s3, source, batch_id)

        if existing["landing_sha256"] != digest:
            raise RuntimeError("Landing manifest changed")

        for file in existing["files"]:
            verify_identity(s3, file)

        return existing

    prepared_key = dst_prefix + "prepared.json"
    manifest_key = dst_prefix + "manifest.json"

    # Protect legacy and unpublished final manifests.
    if object_exists(s3, manifest_key):
        raise RuntimeError(
            "Existing Bronze manifest without READY marker; "
            "refusing overwrite"
        )

    # Reuse a previously prepared batch.
    if object_exists(s3, prepared_key):
        existing = read_json(s3, prepared_key)

        if (
            existing.get("schema_version") != SCHEMA_VERSION
            or existing.get("status") != "PREPARED"
            or existing.get("source") != source
            or existing.get("batch_id") != batch_id
            or existing.get("landing_sha256") != digest
        ):
            raise RuntimeError(
                "Existing prepared manifest mismatch"
            )

        expected = {
            dst_prefix + item["name"]: item
            for item in original["files"]
        }

        files = existing["files"]

        if (
            len(files) != len(expected)
            or existing["file_count"] != len(files)
            or {item["key"] for item in files} != set(expected)
        ):
            raise RuntimeError(
                "Prepared file list mismatch"
            )

        for file in files:
            source_file = expected[file["key"]]

            if (
                file["sha256"] != source_file["sha256"]
                or file["size_bytes"] != source_file["size_bytes"]
                or file["name"] != source_file["name"]
                or file["format"] != landing.detect_format(
                    source_file["name"]
                )
                or file["records"] != source_file["records"]
            ):
                raise RuntimeError(
                    "Prepared file metadata mismatch"
                )

            verify_identity(s3, file)

        print("PREPARED BATCH REUSED")
        print("SERVER-SIDE COPY: SKIPPED")

        return existing

    # Do not overwrite unidentified partial or legacy data.
    occupied = s3.list_objects_v2(
        Bucket=BUCKET,
        Prefix=dst_prefix,
        MaxKeys=1
    )

    if occupied.get("Contents"):
        raise RuntimeError(
            "Bronze prefix contains unidentified objects; "
            "refusing overwrite"
        )

    prepared_files = []

    for file in original["files"]:
        name = file["name"]

        src_key = src_prefix + name
        dst_key = dst_prefix + name

        source_identity = verify_object(
            s3, src_key, file
        )

        copy_source = {
            "Bucket": BUCKET,
            "Key": src_key
        }

        if source_identity["version_id"] is not None:
            copy_source["VersionId"] = (
                source_identity["version_id"]
            )

        s3.copy(
            copy_source,
            BUCKET,
            dst_key,
            ExtraArgs={
                "CopySourceIfMatch": source_identity["etag"]
            },
            Config=COPY_CONFIG
        )

        target = s3.head_object(
            Bucket=BUCKET,
            Key=dst_key
        )

        if target["ContentLength"] != file["size_bytes"]:
            raise RuntimeError(f"Copy size mismatch: {name}")

        prepared_files.append({
            **file,
            "format": landing.detect_format(name),
            "key": dst_key,
            "etag": target["ETag"],
            "version_id": target.get("VersionId")
        })

        print("PREPARED:", name)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "source": source,
        "batch_id": batch_id,
        "status": "PREPARED",
        "landing_sha256": digest,
        "prepared_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "format": original["format"],
        "file_count": len(prepared_files),
        "files": prepared_files
    }

    write_json(
        s3,
        dst_prefix + "prepared.json",
        manifest
    )

    return manifest


def publish_batch(s3, source, batch_id, inspection):
    prefix = batch_prefix(source, batch_id)

    if batch_ready(s3, source, batch_id):
        existing = read_manifest(s3, source, batch_id)

        for file in existing["files"]:
            verify_identity(s3, file)

        return existing

    manifest = read_json(
        s3, prefix + "prepared.json"
    )

    if (
        manifest["schema_version"] != SCHEMA_VERSION
        or manifest["status"] != "PREPARED"
        or manifest["source"] != source
        or manifest["batch_id"] != batch_id
    ):
        raise RuntimeError("Invalid prepared manifest")

    if (
        inspection["status"] != "PASS"
        or inspection["source"] != source
        or inspection["batch_id"] != batch_id
        or inspection["prepared_sha256"] != manifest_digest(manifest)
    ):
        raise RuntimeError("Invalid inspection result")

    original = landing.read_manifest(s3, source, batch_id)

    if manifest_digest(original) != manifest["landing_sha256"]:
        raise RuntimeError("Landing manifest changed")

    inspected = {
        item["key"]: item
        for item in inspection["files"]
    }

    expected_keys = {
        item["key"]
        for item in manifest["files"]
    }

    if (
        set(inspected) != expected_keys
        or len(inspection["files"]) != len(expected_keys)
    ):
        raise RuntimeError("Inspection file mismatch")

    total_records = 0

    for file in manifest["files"]:
        verify_identity(s3, file)

        result = inspected[file["key"]]

        records = result["records"]

        if type(records) is not int or records < 0:
            raise RuntimeError("Invalid inspected record count")

        if file["records"] is not None:
            if file["records"] != records:
                raise RuntimeError("Record count mismatch")

        file["records"] = records
        file["columns"] = result["columns"]

        total_records += records

    manifest["status"] = "READY"
    manifest["total_records"] = total_records
    manifest["published_at"] = datetime.now(
        timezone.utc
    ).isoformat()

    write_json(
        s3,
        prefix + "manifest.json",
        manifest
    )

    s3.put_object(
        Bucket=BUCKET,
        Key=prefix + "_SUCCESS",
        Body=b""
    )

    return manifest
