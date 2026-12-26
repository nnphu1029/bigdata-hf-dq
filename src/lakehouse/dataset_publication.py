from copy import deepcopy
from datetime import datetime, timezone

from lakehouse import landing, bronze
from lakehouse.dataset_contract import validate_datasets


def verify_ready_objects(s3, manifest):
    checked = set()

    for item in (
        manifest["files"]
        + manifest.get("datasets", [])
    ):
        if item["key"] not in checked:
            bronze.verify_identity(s3, item)
            checked.add(item["key"])


def publish_datasets(
    s3,
    source,
    batch_id,
    inspection
):
    prefix = bronze.batch_prefix(source, batch_id)

    original = landing.read_manifest(
        s3, source, batch_id
    )

    landing_digest = bronze.manifest_digest(
        original
    )

    if bronze.batch_ready(s3, source, batch_id):
        existing = bronze.read_manifest(
            s3, source, batch_id
        )

        if existing["landing_sha256"] != landing_digest:
            raise RuntimeError("Landing manifest changed")

        verify_ready_objects(s3, existing)

        print("BRONZE ALREADY READY")

        return existing

    prepared = bronze.read_json(
        s3, prefix + "prepared.json"
    )

    if (
        prepared["schema_version"] != 2
        or prepared["status"] != "PREPARED"
        or prepared["source"] != source
        or prepared["batch_id"] != batch_id
        or prepared["landing_sha256"] != landing_digest
    ):
        raise RuntimeError("Invalid prepared manifest")

    contract = bronze.read_json(
        s3, prefix + "datasets.json"
    )

    validate_datasets(prepared, contract)

    if (
        inspection["schema_version"] != 2
        or inspection["status"] != "PASS"
        or inspection["source"] != source
        or inspection["batch_id"] != batch_id
        or inspection["prepared_sha256"]
        != bronze.manifest_digest(prepared)
        or inspection["datasets_sha256"]
        != bronze.manifest_digest(contract)
        or inspection["file_count"]
        != prepared["file_count"]
        or inspection["dataset_count"]
        != contract["dataset_count"]
    ):
        raise RuntimeError("Invalid dataset inspection")

    inspected = {
        item["dataset_id"]: item
        for item in inspection["datasets"]
    }

    expected_ids = {
        item["dataset_id"]
        for item in contract["datasets"]
    }

    if (
        set(inspected) != expected_ids
        or len(inspection["datasets"])
        != len(expected_ids)
    ):
        raise RuntimeError("Inspection dataset mismatch")

    manifest = deepcopy(prepared)

    datasets = deepcopy(contract["datasets"])

    grouped = {
        file["key"]: []
        for file in manifest["files"]
    }

    total_records = 0

    for dataset in datasets:

        result = inspected[dataset["dataset_id"]]

        for field in (
            "key",
            "source_key",
            "format",
            "sheet"
        ):
            if result.get(field) != dataset.get(field):
                raise RuntimeError(
                    f"Dataset identity mismatch: {field}"
                )

        records = result["records"]

        if type(records) is not int or records <= 0:
            raise RuntimeError("Invalid record count")

        expected = dataset.get("records")

        if expected is not None and records != expected:
            raise RuntimeError("Dataset record mismatch")

        columns = result["columns"]

        if (
            not isinstance(columns, list)
            or not columns
            or any(
                not isinstance(c, str) or not c
                for c in columns
            )
        ):
            raise RuntimeError("Invalid dataset columns")

        if len({
            c.casefold() for c in columns
        }) != len(columns):
            raise RuntimeError("Duplicate dataset columns")

        if (
            dataset.get("columns") is not None
            and dataset["columns"] != columns
        ):
            raise RuntimeError("Dataset schema mismatch")

        dataset["records"] = records
        dataset["columns"] = columns
        dataset["schema"] = result["schema"]
        dataset["partitions"] = result["partitions"]
        dataset["non_null_counts"] = result[
            "non_null_counts"
        ]

        grouped[dataset["source_key"]].append(dataset)

        total_records += records

    for file in manifest["files"]:

        children = grouped[file["key"]]

        records = sum(
            item["records"]
            for item in children
        )

        expected = file.get("records")

        if expected is not None and records != expected:
            raise RuntimeError("Source record mismatch")

        file["records"] = records

        file["dataset_ids"] = [
            item["dataset_id"]
            for item in children
        ]

        if file["format"] != "xlsx":
            file["columns"] = children[0]["columns"]

    if total_records != inspection["total_records"]:
        raise RuntimeError("Total record mismatch")

    manifest.update({
        "schema_version": bronze.DATASET_SCHEMA_VERSION,
        "status": "READY",
        "dataset_count": len(datasets),
        "datasets": datasets,
        "total_records": total_records,
        "prepared_sha256":
            bronze.manifest_digest(prepared),
        "datasets_sha256":
            bronze.manifest_digest(contract),
        "inspection_sha256":
            bronze.manifest_digest(inspection),
        "published_at": datetime.now(
            timezone.utc
        ).isoformat()
    })

    # Verify physical objects before publication.
    verify_ready_objects(s3, manifest)

    manifest_key = prefix + "manifest.json"

    if bronze.object_exists(s3, manifest_key):
        raise RuntimeError(
            "Existing final manifest; refusing overwrite"
        )

    bronze.write_json(
        s3,
        manifest_key,
        manifest
    )

    # Publication marker must be written last.
    s3.put_object(
        Bucket=bronze.BUCKET,
        Key=prefix + "_SUCCESS",
        Body=b""
    )

    print("BRONZE MANIFEST VERSION: 3")
    print("FILES:", manifest["file_count"])
    print("DATASETS:", manifest["dataset_count"])
    print("RECORDS:", total_records)
    print("BRONZE PUBLICATION: SUCCESS")

    return manifest
