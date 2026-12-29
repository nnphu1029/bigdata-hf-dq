import argparse
import hashlib
import json
import re

from datetime import datetime, timezone

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session
)

from source_reader import (
    read_source,
    quote_column,
    SUPPORTED_NATIVE_FORMATS
)


def manifest_digest(manifest):
    payload = json.dumps(
        manifest,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(payload).hexdigest()


def read_json_object(spark, path):
    # Metadata is a single object: read directly on the driver.
    conf = spark.sparkContext._jsc.hadoopConfiguration()
    target = spark._jvm.org.apache.hadoop.fs.Path(path)
    fs = target.getFileSystem(conf)
    stream = fs.open(target)

    try:
        return json.loads(
            bytes(stream.readAllBytes()).decode("utf-8-sig")
        )
    finally:
        stream.close()


def write_json_object(spark, path, data):
    jvm = spark._jvm

    conf = (
        spark.sparkContext
        ._jsc.hadoopConfiguration()
    )

    target = jvm.org.apache.hadoop.fs.Path(path)
    fs = target.getFileSystem(conf)

    payload = json.dumps(
        data,
        ensure_ascii=False,
        indent=2
    ).encode("utf-8")

    stream = fs.create(target, True)

    try:
        stream.write(bytearray(payload))
    finally:
        stream.close()


def inspect_file(spark, file):
    fmt = file["format"]

    if fmt not in SUPPORTED_NATIVE_FORMATS:
        raise ValueError(
            f"Unsupported inspection format: {fmt}"
        )

    path = f"s3a://bronze/{file['key']}"

    df = read_source(
        spark,
        path,
        source_format=fmt
    )

    columns = df.columns

    if not columns:
        raise RuntimeError("Empty source schema")

    if len(set(c.casefold() for c in columns)) != len(columns):
        raise RuntimeError("Duplicate column names")

    # Force Spark to read all columns.
    # Avoid count-only column pruning.
    expressions = [
        F.count(F.lit(1)).alias("_row_count")
    ]

    expressions.extend(
        F.count(
            F.col(quote_column(name))
        ).alias(f"_column_{index}")
        for index, name in enumerate(columns)
    )

    stats = df.agg(*expressions).first()

    records = int(stats["_row_count"])

    if records <= 0:
        raise RuntimeError(
            f"No records found: {file['name']}"
        )

    expected = file.get("records")

    if expected is not None and records != expected:
        raise RuntimeError(
            f"Record count mismatch: "
            f"expected={expected}, actual={records}"
        )

    result = {
        "key": file["key"],
        "name": file["name"],
        "format": fmt,
        "records": records,
        "columns": columns,
        "schema": df.schema.jsonValue(),
        "partitions": df.rdd.getNumPartitions(),
        "non_null_counts": {
            name: int(stats[f"_column_{index}"])
            for index, name in enumerate(columns)
        }
    }

    print("FILE:", file["name"])
    print("FORMAT:", fmt)
    print("RECORDS:", records)
    print("COLUMNS:", len(columns))
    print("PARTITIONS:", result["partitions"])
    print("INSPECTION: PASS")

    return result


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--source", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--datasets", action="store_true")

    args = parser.parse_args()

    if not re.fullmatch(
        r"[A-Za-z0-9_-]+", args.source
    ):
        parser.error("Invalid source")

    if not re.fullmatch(
        r"[a-f0-9]{32}", args.batch_id
    ):
        parser.error("Invalid batch ID")

    prefix = (
        f"raw/source={args.source}/"
        f"batch_id={args.batch_id}/"
    )

    base = f"s3a://bronze/{prefix}"

    spark = create_spark_session(
        "MedHarmoniQ-Bronze-Inspection"
    )

    spark.sparkContext.setLogLevel("WARN")

    try:
        manifest = read_json_object(
            spark,
            base + "prepared.json"
        )

        if (
            manifest["schema_version"] != 2
            or manifest["status"] != "PREPARED"
            or manifest["source"] != args.source
            or manifest["batch_id"] != args.batch_id
        ):
            raise RuntimeError(
                "Invalid prepared manifest"
            )

        files = manifest["files"]

        if not files or len(files) != manifest["file_count"]:
            raise RuntimeError("Invalid file list")

        keys = set()

        for file in files:
            name = file["name"]

            if (
                "/" in name
                or chr(92) in name
                or name.startswith(".")
                or file["key"] != prefix + name
                or file["key"] in keys
            ):
                raise RuntimeError(
                    "Invalid source file identity"
                )

            keys.add(file["key"])

        contract = None

        if args.datasets:
            contract = read_json_object(
                spark,
                base + "datasets.json"
            )

            if (
                contract.get("schema_version") != 1
                or contract.get("source") != args.source
                or contract.get("batch_id") != args.batch_id
                or contract.get("prepared_sha256")
                != manifest_digest(manifest)
            ):
                raise RuntimeError(
                    "Invalid dataset contract"
                )

            datasets = contract["datasets"]

            if (
                not datasets
                or len(datasets)
                != contract["dataset_count"]
            ):
                raise RuntimeError(
                    "Invalid dataset list"
                )

            source_keys = {
                file["key"] for file in files
            }

            seen_ids = set()
            seen_keys = set()
            results = []

            for dataset in datasets:
                key = dataset["key"]
                dataset_id = dataset["dataset_id"]

                if (
                    dataset_id in seen_ids
                    or key in seen_keys
                    or dataset["source_key"] not in source_keys
                    or not key.startswith(prefix)
                    or any(c in key for c in "*?[]{}")
                    or chr(92) in key
                ):
                    raise RuntimeError(
                        "Invalid dataset identity"
                    )

                if dataset["format"] == "parquet":
                    if not re.fullmatch(
                        re.escape(prefix)
                        + r"_derived/file-[0-9]{4,}/"
                        + r"sheet-[0-9]{4,}\.parquet",
                        key
                    ):
                        raise RuntimeError(
                            "Invalid derived dataset path"
                        )

                elif key != dataset["source_key"]:
                    raise RuntimeError(
                        "Invalid native dataset path"
                    )

                seen_ids.add(dataset_id)
                seen_keys.add(key)

                item = {
                    **dataset,
                    "name": key.rsplit("/", 1)[-1]
                }

                result = inspect_file(spark, item)

                if (
                    dataset.get("columns") is not None
                    and result["columns"]
                    != dataset["columns"]
                ):
                    raise RuntimeError(
                        "Dataset schema mismatch"
                    )

                result["dataset_id"] = dataset_id
                result["source_key"] = dataset["source_key"]

                if "sheet" in dataset:
                    result["sheet"] = dataset["sheet"]

                results.append(result)

        else:
            results = [
                inspect_file(spark, file)
                for file in files
            ]

        report = {
            "schema_version": 1,
            "source": args.source,
            "batch_id": args.batch_id,
            "status": "PASS",
            "prepared_sha256": manifest_digest(
                manifest
            ),
            "inspected_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "spark_version": spark.version,
            "file_count": len(results),
            "total_records": sum(
                file["records"]
                for file in results
            ),
            "files": results
        }

        if contract is not None:
            report["schema_version"] = 2
            report["file_count"] = len(files)
            report["dataset_count"] = len(results)
            report["datasets_sha256"] = manifest_digest(
                contract
            )
            report["datasets"] = report.pop("files")

        output = base + "inspection.json"

        write_json_object(
            spark,
            output,
            report
        )

        print("TOTAL RECORDS:", report["total_records"])
        print("OUTPUT:", output)
        print("SPARK INSPECTION: SUCCESS")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
