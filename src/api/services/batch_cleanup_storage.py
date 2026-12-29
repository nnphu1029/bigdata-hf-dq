"""Bounded-memory cleanup primitives for Silo object storage."""

from lakehouse import landing

ALLOWED_BUCKETS = frozenset({
    "bronze", "silver", "gold",
})

DELETE_BATCH_SIZE = 1000


def validate_scope(bucket, prefix, *, reset_all=False):
    if bucket not in ALLOWED_BUCKETS:
        raise ValueError("Protected bucket")

    if not isinstance(prefix, str):
        raise ValueError("Invalid prefix")

    if prefix == "" and not reset_all:
        raise ValueError("Whole-bucket cleanup forbidden")

    if prefix and (
        not prefix.endswith("/")
        or prefix.startswith("/")
        or ".." in prefix.split("/")
    ):
        raise ValueError("Invalid cleanup prefix")


def inspect_scope(s3, bucket, prefix, *, reset_all=False):
    validate_scope(bucket, prefix, reset_all=reset_all)

    count = 0
    size = 0

    paginator = s3.get_paginator("list_objects_v2")

    for page in paginator.paginate(
        Bucket=bucket,
        Prefix=prefix,
    ):
        for obj in page.get("Contents", []):
            count += 1
            size += obj["Size"]

    return {
        "bucket": bucket,
        "prefix": prefix,
        "object_count": count,
        "size_bytes": size,
    }


def purge_scope(
    s3, bucket, prefix, *,
    reset_all=False,
    writers_quiesced=False,
):
    validate_scope(bucket, prefix, reset_all=reset_all)

    if not writers_quiesced:
        raise RuntimeError("Writers must be quiesced")

    deleted = 0

    while True:
        page = s3.list_objects_v2(
            Bucket=bucket,
            Prefix=prefix,
            MaxKeys=DELETE_BATCH_SIZE,
        )

        objects = [
            {"Key": obj["Key"]}
            for obj in page.get("Contents", [])
        ]

        if not objects:
            break

        result = s3.delete_objects(
            Bucket=bucket,
            Delete={
                "Objects": objects,
                "Quiet": False,
            },
        )

        if result.get("Errors"):
            raise RuntimeError("Silo object deletion failed")

        confirmed = {
            item["Key"]
            for item in result.get("Deleted", [])
        }

        expected = {item["Key"] for item in objects}

        if confirmed != expected:
            raise RuntimeError("Incomplete deletion receipt")

        deleted += len(confirmed)

    remaining = s3.list_objects_v2(
        Bucket=bucket,
        Prefix=prefix,
        MaxKeys=1,
    )

    if remaining.get("Contents"):
        raise RuntimeError("Cleanup verification failed")

    return {
        "bucket": bucket,
        "prefix": prefix,
        "deleted_objects": deleted,
        "verified_empty": True,
    }


def inspect_reset_all():
    s3 = landing.get_s3_client()

    try:
        return [
            inspect_scope(
                s3, bucket, "", reset_all=True
            )
            for bucket in sorted(ALLOWED_BUCKETS)
        ]
    finally:
        s3.close()
