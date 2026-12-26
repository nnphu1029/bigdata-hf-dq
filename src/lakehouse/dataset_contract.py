import re

from lakehouse import bronze


NATIVE_FORMATS = frozenset({
    "csv",
    "json",
    "jsonl",
    "ndjson"
})


def validate_datasets(prepared, contract):
    if (
        contract.get("schema_version") != 1
        or contract.get("source") != prepared["source"]
        or contract.get("batch_id") != prepared["batch_id"]
        or contract.get("prepared_sha256")
        != bronze.manifest_digest(prepared)
    ):
        raise RuntimeError("Dataset contract mismatch")

    files = {
        item["key"]: item
        for item in prepared["files"]
    }

    datasets = contract["datasets"]

    if (
        not datasets
        or contract["dataset_count"] != len(datasets)
    ):
        raise RuntimeError("Invalid dataset count")

    prefix = bronze.batch_prefix(
        prepared["source"],
        prepared["batch_id"]
    )

    seen_ids = set()
    seen_keys = set()
    seen_sheets = set()

    source_counts = {
        key: 0
        for key in files
    }

    source_records = {
        key: 0
        for key in files
    }

    for dataset in datasets:

        dataset_id = dataset["dataset_id"]
        key = dataset["key"]
        source_key = dataset["source_key"]
        fmt = dataset["format"]

        if not re.fullmatch(
            r"file-[0-9]{4,}(?:-sheet-[0-9]{4,})?",
            dataset_id
        ):
            raise RuntimeError("Invalid dataset ID")

        if dataset_id in seen_ids or key in seen_keys:
            raise RuntimeError("Duplicate dataset")

        if source_key not in files:
            raise RuntimeError("Unknown dataset source")

        seen_ids.add(dataset_id)
        seen_keys.add(key)

        source_counts[source_key] += 1

        file = files[source_key]

        if type(dataset["size_bytes"]) is not int:
            raise RuntimeError("Invalid dataset size")

        if dataset["size_bytes"] <= 0:
            raise RuntimeError("Empty dataset object")

        if not dataset.get("etag"):
            raise RuntimeError("Missing dataset ETag")

        checksum = dataset.get("sha256")

        if not isinstance(checksum, str):
            raise RuntimeError("Missing dataset checksum")

        if not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise RuntimeError("Invalid dataset checksum")

        records = dataset.get("records")

        if records is not None:
            if type(records) is not int or records < 0:
                raise RuntimeError("Invalid dataset records")

            source_records[source_key] += records

        if file["format"] == "xlsx":

            if fmt != "parquet":
                raise RuntimeError(
                    "Excel dataset must use Parquet"
                )

            if not re.fullmatch(
                re.escape(prefix)
                + r"_derived/file-[0-9]{4,}/"
                + r"sheet-[0-9]{4,}\.parquet",
                key
            ):
                raise RuntimeError("Invalid derived key")

            sheet = dataset.get("sheet")

            if not isinstance(sheet, str) or not sheet:
                raise RuntimeError("Invalid Excel sheet")

            sheet_identity = (source_key, sheet)

            if sheet_identity in seen_sheets:
                raise RuntimeError("Duplicate Excel sheet")

            seen_sheets.add(sheet_identity)

            if records is None:
                raise RuntimeError("Missing Excel row count")

            columns = dataset.get("columns")

            if (
                not isinstance(columns, list)
                or not columns
                or any(
                    not isinstance(name, str) or not name
                    for name in columns
                )
            ):
                raise RuntimeError("Invalid Excel columns")

            if len({
                name.casefold() for name in columns
            }) != len(columns):
                raise RuntimeError("Duplicate columns")

        elif file["format"] in NATIVE_FORMATS:

            if (
                key != source_key
                or fmt != file["format"]
                or dataset["size_bytes"] != file["size_bytes"]
                or dataset["etag"] != file["etag"]
                or dataset.get("version_id")
                != file.get("version_id")
                or checksum != file["sha256"]
                or records != file.get("records")
            ):
                raise RuntimeError("Native dataset mismatch")

        else:
            raise RuntimeError("Unsupported source format")

    for key, file in files.items():

        count = source_counts[key]

        if count == 0:
            raise RuntimeError("Source has no dataset")

        if file["format"] != "xlsx" and count != 1:
            raise RuntimeError(
                "Native file must have one dataset"
            )

        if (
            file["format"] == "xlsx"
            and file.get("records") is not None
            and file["records"] != source_records[key]
        ):
            raise RuntimeError("Excel total records mismatch")

    return contract


def verify_dataset_objects(s3, contract):
    for dataset in contract["datasets"]:
        bronze.verify_identity(s3, dataset)
