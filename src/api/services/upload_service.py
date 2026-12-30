import logging

from uuid import uuid4

from lakehouse import landing


logger = logging.getLogger(__name__)

def cleanup_batch(s3, source, batch_id):
    prefix = landing.batch_prefix(source, batch_id)

    paginator = s3.get_paginator("list_objects_v2")

    for page in paginator.paginate(
        Bucket=landing.BUCKET,
        Prefix=prefix
    ):
        for obj in page.get("Contents", []):
            s3.delete_object(
                Bucket=landing.BUCKET,
                Key=obj["Key"]
            )


def upload_files(source, files):
    files = list(files)

    if not files:
        raise ValueError("No files provided")

    batch_id = uuid4().hex
    prefix = landing.batch_prefix(source, batch_id)

    names = set()

    # Validate all filenames before uploading.
    for file in files:
        name = file.filename
        landing.detect_format(name)

        if name in names:
            raise ValueError(f"Duplicate filename: {name}")

        names.add(name)

    s3 = landing.get_s3_client()

    try:
        if landing.batch_exists(s3, source, batch_id):
            raise RuntimeError("Batch already exists")

        metadata = []

        try:
            for file in files:
                metadata.append(
                    landing.upload_stream_part(
                        s3=s3,
                        source=source,
                        batch_id=batch_id,
                        stream=file.file,
                        name=file.filename,
                        records=None,
                    )
                )

            manifest = landing.build_manifest(
                source, batch_id, metadata
            )
            landing.complete_batch(s3, manifest)

        except Exception:
            try:
                if not landing.batch_ready(
                    s3, source, batch_id
                ):
                    cleanup_batch(s3, source, batch_id)
            except Exception:
                logger.exception(
                    "Failed to clean incomplete batch %s",
                    batch_id
                )

            raise

        return {
            "batch_id": batch_id,
            "source": source,
            "status": "ready",
            "landing_path": f"s3a://{landing.BUCKET}/{prefix}",
            "manifest": manifest
        }
    finally:
        s3.close()
