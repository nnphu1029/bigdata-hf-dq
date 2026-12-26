import logging
import os
import tempfile

from pathlib import Path
from uuid import uuid4

from lakehouse import landing


logger = logging.getLogger(__name__)

BUFFER_SIZE = 1024 * 1024

TEMP_DIR = Path(
    os.environ.get(
        "MEDHARMONIQ_UPLOAD_TEMP",
        "/data/medharmoniq/uploads"
    )
)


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

    TEMP_DIR.mkdir(parents=True, exist_ok=True)

    s3 = landing.get_s3_client()

    if landing.batch_exists(s3, source, batch_id):
        raise RuntimeError("Batch already exists")

    metadata = []

    try:
        with tempfile.TemporaryDirectory(
            prefix=f"{batch_id}-",
            dir=TEMP_DIR
        ) as tmp:

            for index, file in enumerate(files):
                local_path = Path(tmp) / f"upload-{index}"

                file.file.seek(0)

                with local_path.open("wb") as output:
                    while True:
                        buffer = file.file.read(BUFFER_SIZE)

                        if not buffer:
                            break

                        output.write(buffer)

                info = landing.upload_part(
                    s3=s3,
                    source=source,
                    batch_id=batch_id,
                    path=local_path,
                    name=file.filename,
                    records=None
                )

                metadata.append(info)

                # Release temporary disk space.
                local_path.unlink()

            manifest = landing.build_manifest(
                source,
                batch_id,
                metadata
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
