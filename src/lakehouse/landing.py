import os
import re
import json
import hashlib
from pathlib import Path
from datetime import datetime, timezone

import boto3
from botocore.config import Config

BUCKET = "bronze"
PREFIX = "landing"
SCHEMA_VERSION = 1


def get_s3_client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["S3_ENDPOINT_URL"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"}
        )
    )


def batch_prefix(source, batch_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", source):
        raise ValueError("Invalid source")

    if not re.fullmatch(r"[a-f0-9]{32}", batch_id):
        raise ValueError("Invalid batch ID")

    return f"{PREFIX}/source={source}/batch_id={batch_id}/"


def sha256_file(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(
            stream, "sha256"
        ).hexdigest()


def batch_exists(s3, source, batch_id):
    result = s3.list_objects_v2(
        Bucket=BUCKET,
        Prefix=batch_prefix(source, batch_id),
        MaxKeys=1
    )
    return bool(result.get("Contents"))


def batch_ready(s3, source, batch_id):
    key = batch_prefix(source, batch_id) + "_SUCCESS"

    result = s3.list_objects_v2(
        Bucket=BUCKET,
        Prefix=key,
        MaxKeys=1
    )

    return any(
        obj["Key"] == key
        for obj in result.get("Contents", [])
    )


SUPPORTED_FORMATS = {
    "csv": "text/csv",
    "json": "application/json",
    "jsonl": "application/x-ndjson",
    "ndjson": "application/x-ndjson",
    "xlsx": (
        "application/vnd.openxmlformats-"
        "officedocument.spreadsheetml.sheet"
    )
}


def detect_format(name):
    if not isinstance(name, str):
        raise ValueError("Invalid file name")

    if (
        not name
        or len(name.encode("utf-8")) > 255
        or name.startswith(".")
        or any(c in name for c in "*?[]{}#%")
        or "/" in name
        or chr(92) in name
        or any(ord(c) < 32 or ord(c) == 127 for c in name)
        or name.lower() in {"manifest.json", "_success"}
    ):
        raise ValueError(f"Invalid file name: {name}")

    file_format = Path(name).suffix.lower().lstrip(".")

    if file_format not in SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported format: {file_format}")

    return file_format


def validate_record_count(records):
    if records is None:
        return

    if type(records) is not int or records < 0:
        raise ValueError("Invalid record count")


def total_record_count(files):
    counts = [f["records"] for f in files]

    for count in counts:
        validate_record_count(count)

    if any(count is None for count in counts):
        return None

    return sum(counts)


def build_manifest(source, batch_id, files):
    batch_prefix(source, batch_id)

    if not isinstance(files, list) or not files:
        raise ValueError("Empty or invalid file list")

    formats = {
        detect_format(f["name"])
        for f in files
    }

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "source": source,
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "format": (
            next(iter(formats))
            if len(formats) == 1
            else "mixed"
        ),
        "total_records": total_record_count(files),
        "file_count": len(files),
        "files": files
    }

    validate_manifest(manifest, source, batch_id)
    return manifest


def validate_manifest(manifest, source, batch_id):
    batch_prefix(source, batch_id)

    if manifest["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Unsupported schema version")

    if manifest["source"] != source:
        raise ValueError("Source mismatch")

    if manifest["batch_id"] != batch_id:
        raise ValueError("Batch ID mismatch")

    files = manifest["files"]

    if not isinstance(files, list) or not files:
        raise ValueError("Empty or invalid file list")

    if manifest["file_count"] != len(files):
        raise ValueError("File count mismatch")

    names = set()
    formats = set()

    for file in files:
        name = file["name"]
        file_format = detect_format(name)

        formats.add(file_format)

        if file.get("format", file_format) != file_format:
            raise ValueError("File format mismatch")

        if name in names:
            raise ValueError(f"Duplicate file: {name}")

        names.add(name)

        validate_record_count(file["records"])

        if (
            type(file["size_bytes"]) is not int
            or file["size_bytes"] <= 0
        ):
            raise ValueError("Invalid file size")

        if not re.fullmatch(
            r"[a-f0-9]{64}", file["sha256"]
        ):
            raise ValueError("Invalid checksum")

    expected_format = (
        next(iter(formats))
        if len(formats) == 1
        else "mixed"
    )

    if manifest["format"] != expected_format:
        raise ValueError("Manifest format mismatch")

    validate_record_count(manifest["total_records"])

    if manifest["total_records"] != total_record_count(files):
        raise ValueError("Total record count mismatch")

    return True


def upload_stream_part(
    s3, source, batch_id, stream, name, records=None
):
    if batch_ready(s3, source, batch_id):
        raise RuntimeError("Batch already completed")

    file_format = detect_format(name)
    validate_record_count(records)

    key = batch_prefix(source, batch_id) + name
    existing = s3.list_objects_v2(
        Bucket=BUCKET, Prefix=key, MaxKeys=1
    )

    if any(obj["Key"] == key for obj in existing.get("Contents", [])):
        raise RuntimeError(f"File already exists: {name}")

    stream.seek(0)
    digest = hashlib.sha256()
    size = 0

    while True:
        chunk = stream.read(1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)

    if size <= 0:
        raise ValueError("Empty file")

    stream.seek(0)

    s3.upload_fileobj(
        stream,
        BUCKET,
        key,
        ExtraArgs={
            "ContentType": SUPPORTED_FORMATS[file_format]
        }
    )

    return {
        "name": name,
        "format": file_format,
        "records": records,
        "size_bytes": size,
        "sha256": digest.hexdigest(),
    }


def upload_part(
    s3, source, batch_id, path, name, records=None
):
    with Path(path).open("rb") as stream:
        return upload_stream_part(
            s3, source, batch_id, stream, name, records
        )


def complete_batch(s3, manifest):
    source = manifest["source"]
    batch_id = manifest["batch_id"]

    validate_manifest(manifest, source, batch_id)

    if batch_ready(s3, source, batch_id):
        raise RuntimeError("Batch already completed")

    prefix = batch_prefix(source, batch_id)

    for file in manifest["files"]:
        info = s3.head_object(
            Bucket=BUCKET,
            Key=prefix + file["name"]
        )

        if info["ContentLength"] != file["size_bytes"]:
            raise RuntimeError("Uploaded file size mismatch")

    s3.put_object(
        Bucket=BUCKET,
        Key=prefix + "manifest.json",
        Body=json.dumps(
            manifest, indent=2
        ).encode("utf-8"),
        ContentType="application/json"
    )

    s3.put_object(
        Bucket=BUCKET,
        Key=prefix + "_SUCCESS",
        Body=b""
    )


def read_manifest(s3, source, batch_id):
    if not batch_ready(s3, source, batch_id):
        raise RuntimeError("Batch is not ready")

    key = batch_prefix(source, batch_id) + "manifest.json"

    with s3.get_object(Bucket=BUCKET, Key=key)["Body"] as body:
        manifest = json.loads(body.read())

    validate_manifest(manifest, source, batch_id)

    return manifest
