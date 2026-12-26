import hashlib
import tempfile

from pathlib import Path

from lakehouse import landing, bronze
from lakehouse.excel_adapter import convert_workbook
from lakehouse.dataset_contract import (
    validate_datasets,
    verify_dataset_objects
)


TEMP_DIR = Path("/data/medharmoniq/ingestion")
BUFFER_SIZE = 8 * 1024 * 1024


def download_verified(s3, file, target):
    response = s3.get_object(
        Bucket=bronze.BUCKET,
        Key=file["key"],
        IfMatch=file["etag"]
    )

    body = response["Body"]

    digest = hashlib.sha256()
    total_bytes = 0

    try:
        with target.open("wb") as output:
            while True:
                chunk = body.read(BUFFER_SIZE)

                if not chunk:
                    break

                output.write(chunk)
                digest.update(chunk)
                total_bytes += len(chunk)

    finally:
        body.close()

    if total_bytes != file["size_bytes"]:
        raise RuntimeError("Excel size mismatch")

    if digest.hexdigest() != file["sha256"]:
        raise RuntimeError("Excel checksum mismatch")


def prepare_excel(s3, manifest):
    if manifest["status"] != "PREPARED":
        raise RuntimeError("Expected PREPARED batch")

    source = manifest["source"]
    batch_id = manifest["batch_id"]

    prefix = bronze.batch_prefix(source, batch_id)

    if bronze.batch_ready(s3, source, batch_id):
        raise RuntimeError("Batch already published")

    contract_key = prefix + "datasets.json"

    if bronze.object_exists(s3, contract_key):
        existing = bronze.read_json(
            s3, contract_key
        )

        validate_datasets(manifest, existing)
        verify_dataset_objects(s3, existing)

        print("DATASET CONTRACT REUSED")
        print("EXCEL CONVERSION: SKIPPED")
        print("PARQUET UPLOAD: SKIPPED")

        return existing

    datasets = []

    for index, file in enumerate(manifest["files"]):

        if file["format"] != "xlsx":
            datasets.append({
                "dataset_id": f"file-{index:04d}",
                "source_key": file["key"],
                "key": file["key"],
                "format": file["format"],
                "records": file.get("records"),
                "size_bytes": file["size_bytes"],
                "sha256": file["sha256"],
                "etag": file["etag"],
                "version_id": file.get("version_id")
            })

            continue

        bronze.verify_identity(s3, file)

        with tempfile.TemporaryDirectory(
            prefix=f"{batch_id}-",
            dir=TEMP_DIR
        ) as tmp:

            root = Path(tmp)
            local_file = root / "source.xlsx"

            download_verified(
                s3, file, local_file
            )

            report = convert_workbook(
                local_file,
                root / "converted"
            )

            for sheet_index, sheet in enumerate(
                report["sheets"]
            ):

                dataset_id = (
                    f"file-{index:04d}-"
                    f"sheet-{sheet_index:04d}"
                )

                path = Path(sheet["path"])

                key = (
                    prefix
                    + f"_derived/file-{index:04d}/"
                    + path.name
                )

                checksum = landing.sha256_file(path)

                s3.upload_file(
                    str(path),
                    bronze.BUCKET,
                    key,
                    ExtraArgs={
                        "ContentType":
                            "application/vnd.apache.parquet"
                    },
                    Config=bronze.COPY_CONFIG
                )

                head = s3.head_object(
                    Bucket=bronze.BUCKET,
                    Key=key
                )

                if head["ContentLength"] != sheet["size_bytes"]:
                    raise RuntimeError(
                        "Parquet upload size mismatch"
                    )

                datasets.append({
                    "dataset_id": dataset_id,
                    "source_key": file["key"],
                    "sheet": sheet["sheet"],
                    "key": key,
                    "format": "parquet",
                    "records": sheet["records"],
                    "columns": sheet["columns"],
                    "size_bytes": sheet["size_bytes"],
                    "sha256": checksum,
                    "etag": head["ETag"],
                    "version_id": head.get("VersionId"),
                    "skipped_empty_rows":
                        sheet["skipped_empty_rows"]
                })

                print(
                    "DERIVED:",
                    dataset_id,
                    "| RECORDS:",
                    sheet["records"]
                )

                path.unlink()

    result = {
        "schema_version": 1,
        "source": source,
        "batch_id": batch_id,
        "prepared_sha256":
            bronze.manifest_digest(manifest),
        "dataset_count": len(datasets),
        "datasets": datasets
    }

    validate_datasets(manifest, result)
    verify_dataset_objects(s3, result)

    bronze.write_json(
        s3,
        contract_key,
        result
    )

    return result
