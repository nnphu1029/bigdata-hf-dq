import re

from lakehouse import landing


def get_batch(source, batch_id):
    s3 = landing.get_s3_client()

    if not landing.batch_ready(
        s3, source, batch_id
    ):
        return None

    manifest = landing.read_manifest(
        s3, source, batch_id
    )

    return {
        "batch_id": batch_id,
        "source": source,
        "status": "ready",
        "landing_path": (
            f"s3a://{landing.BUCKET}/"
            + landing.batch_prefix(source, batch_id)
        ),
        "manifest": manifest
    }


def list_batches(source=None):
    s3 = landing.get_s3_client()

    prefix = f"{landing.PREFIX}/"

    if source is not None:
        if not re.fullmatch(
            r"[A-Za-z0-9_-]+", source
        ):
            raise ValueError("Invalid source")

        prefix += f"source={source}/"

    pattern = re.compile(
        rf"{re.escape(landing.PREFIX)}/"
        r"source=([A-Za-z0-9_-]+)/"
        r"batch_id=([a-f0-9]{32})/_SUCCESS"
    )

    paginator = s3.get_paginator(
        "list_objects_v2"
    )

    batches = []

    for page in paginator.paginate(
        Bucket=landing.BUCKET,
        Prefix=prefix
    ):
        for obj in page.get("Contents", []):
            match = pattern.fullmatch(obj["Key"])

            if not match:
                continue

            batch_source, batch_id = match.groups()

            manifest = landing.read_manifest(
                s3, batch_source, batch_id
            )

            batches.append({
                "batch_id": batch_id,
                "source": batch_source,
                "status": "ready",
                "created_at": manifest["created_at"],
                "format": manifest["format"],
                "file_count": manifest["file_count"],
                "total_records": manifest["total_records"],
                "size_bytes": sum(
                    f["size_bytes"]
                    for f in manifest["files"]
                )
            })

    batches.sort(
        key=lambda b: b["created_at"],
        reverse=True
    )

    return {
        "total": len(batches),
        "batches": batches
    }
