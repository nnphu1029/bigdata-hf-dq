"""Verified, conditional storage for OMOP vocabulary artifacts."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from botocore.exceptions import ClientError

from .vocabulary_manifest import (
    BUCKET,
    PREFIX,
    sha256_file,
)


CHUNK_SIZE = 8 * 1024 * 1024
PART_SIZE = 32 * 1024 * 1024
MULTIPART_THRESHOLD = PART_SIZE
MAX_PARTS = 10000

SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")

KEY_PATTERN = re.compile(
    rf"{re.escape(PREFIX)}/raw/"
    r"version=[0-9a-f]{64}/"
    r"(?:vocabulary\.zip|tables/[A-Z_]+\.csv|manifest\.json|_SUCCESS)"
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_key(key):
    require(
        isinstance(key, str)
        and KEY_PATTERN.fullmatch(key) is not None,
        "Invalid vocabulary object key",
    )


def validate_sha256(value):
    require(
        isinstance(value, str)
        and SHA256_PATTERN.fullmatch(value) is not None,
        "Invalid SHA256",
    )


def error_status(exc):
    return exc.response.get(
        "ResponseMetadata", {}
    ).get("HTTPStatusCode")


def file_identity(path):
    info = path.stat()

    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def head_optional(s3, key):
    validate_key(key)

    try:
        return s3.head_object(
            Bucket=BUCKET,
            Key=key,
        )
    except ClientError as exc:
        if error_status(exc) == 404:
            return None

        raise


def verify_remote(
    s3,
    key,
    expected_sha256,
    expected_size,
    *,
    version_id=None,
):
    validate_key(key)
    validate_sha256(expected_sha256)

    require(
        type(expected_size) is int
        and expected_size > 0,
        "Invalid expected size",
    )

    args = {
        "Bucket": BUCKET,
        "Key": key,
    }

    if version_id is not None:
        args["VersionId"] = version_id

    head = s3.head_object(**args)

    version = head.get("VersionId")
    etag = head.get("ETag")

    require(
        bool(version) and version != "null",
        "Missing object version",
    )

    require(bool(etag), "Missing object ETag")

    if version_id is not None:
        require(
            version == version_id,
            "Object version mismatch",
        )

    require(
        head["ContentLength"] == expected_size,
        f"Object size mismatch: {key}",
    )

    response = s3.get_object(
        Bucket=BUCKET,
        Key=key,
        VersionId=version,
        IfMatch=etag,
    )

    digest = hashlib.sha256()
    received = 0

    try:
        require(
            response.get("VersionId") == version,
            "GET version mismatch",
        )

        require(
            response.get("ETag") == etag,
            "GET ETag mismatch",
        )

        while chunk := response["Body"].read(CHUNK_SIZE):
            received += len(chunk)

            require(
                received <= expected_size,
                "Remote object exceeds expected size",
            )

            digest.update(chunk)

    finally:
        response["Body"].close()

    require(
        received == expected_size,
        "Incomplete remote object",
    )

    require(
        digest.hexdigest() == expected_sha256,
        f"Remote SHA256 mismatch: {key}",
    )

    current = s3.head_object(
        Bucket=BUCKET,
        Key=key,
    )

    require(
        current.get("VersionId") == version
        and current.get("ETag") == etag
        and current["ContentLength"] == expected_size,
        "Current object changed during verification",
    )

    return {
        "bucket": BUCKET,
        "key": key,
        "version_id": version,
        "etag": etag,
        "sha256": expected_sha256,
        "size_bytes": expected_size,
    }


def put_small(
    s3,
    path,
    key,
    expected_sha256,
    expected_size,
):
    with path.open("rb") as stream:
        payload = stream.read(expected_size + 1)

    require(
        len(payload) == expected_size,
        "Source size changed",
    )

    require(
        hashlib.sha256(payload).hexdigest()
        == expected_sha256,
        "Source SHA256 mismatch",
    )

    return s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=payload,
        ContentLength=expected_size,
        Metadata={"sha256": expected_sha256},
        IfNoneMatch="*",
    )


def put_multipart(
    s3,
    path,
    key,
    expected_sha256,
    expected_size,
):
    part_count = (
        expected_size + PART_SIZE - 1
    ) // PART_SIZE

    require(
        0 < part_count <= MAX_PARTS,
        "Invalid multipart part count",
    )

    response = s3.create_multipart_upload(
        Bucket=BUCKET,
        Key=key,
        Metadata={"sha256": expected_sha256},
    )

    upload_id = response["UploadId"]
    parts = []
    digest = hashlib.sha256()
    sent = 0
    completed = False

    try:
        with path.open("rb") as stream:
            while chunk := stream.read(PART_SIZE):
                sent += len(chunk)

                require(
                    sent <= expected_size,
                    "Source exceeds expected size",
                )

                digest.update(chunk)

                part_number = len(parts) + 1

                response = s3.upload_part(
                    Bucket=BUCKET,
                    Key=key,
                    UploadId=upload_id,
                    PartNumber=part_number,
                    Body=chunk,
                )

                parts.append({
                    "PartNumber": part_number,
                    "ETag": response["ETag"],
                })

        require(
            sent == expected_size,
            "Source size changed",
        )

        require(
            digest.hexdigest() == expected_sha256,
            "Source SHA256 mismatch",
        )

        result = s3.complete_multipart_upload(
            Bucket=BUCKET,
            Key=key,
            UploadId=upload_id,
            MultipartUpload={"Parts": parts},
            IfNoneMatch="*",
        )

        completed = True
        return result

    finally:
        if not completed:
            try:
                s3.abort_multipart_upload(
                    Bucket=BUCKET,
                    Key=key,
                    UploadId=upload_id,
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "NoSuchUpload":
                    raise


def store_file(
    s3,
    path,
    key,
    *,
    expected_sha256=None,
    expected_size=None,
):
    validate_key(key)

    path = Path(path)

    require(
        path.is_file(),
        f"Source file not found: {path}",
    )

    before = file_identity(path)
    size = before[2]

    require(size > 0, "Empty source file")

    if expected_size is not None:
        require(
            type(expected_size) is int
            and size == expected_size,
            "Source size mismatch",
        )

    if expected_sha256 is None:
        expected_sha256 = sha256_file(path)

    validate_sha256(expected_sha256)

    require(
        file_identity(path) == before,
        "Source changed during preparation",
    )

    existing = head_optional(s3, key)

    if existing is not None:
        receipt = verify_remote(
            s3,
            key,
            expected_sha256,
            size,
            version_id=existing.get("VersionId"),
        )

        require(
            file_identity(path) == before,
            "Source changed during verification",
        )

        return {
            "action": "REUSED",
            "receipt": receipt,
        }

    uploader = (
        put_multipart
        if size >= MULTIPART_THRESHOLD
        else put_small
    )

    try:
        result = uploader(
            s3,
            path,
            key,
            expected_sha256,
            size,
        )

    except ClientError as exc:
        if error_status(exc) != 412:
            raise

        receipt = verify_remote(
            s3,
            key,
            expected_sha256,
            size,
        )

        require(
            file_identity(path) == before,
            "Source changed during conflict recovery",
        )

        return {
            "action": "REUSED_AFTER_CONFLICT",
            "receipt": receipt,
        }

    version = result.get("VersionId")

    require(
        bool(version) and version != "null",
        "Upload returned no valid Version ID",
    )

    receipt = verify_remote(
        s3,
        key,
        expected_sha256,
        size,
        version_id=version,
    )

    require(
        file_identity(path) == before,
        "Source changed during upload",
    )

    return {
        "action": "UPLOADED",
        "receipt": receipt,
    }
