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


def prepare_inspection(spark, file, index):
    fmt = file["format"]

    if fmt not in SUPPORTED_NATIVE_FORMATS:
        raise ValueError(f"Unsupported inspection format: {fmt}")

    df = read_source(
        spark,
        f"s3a://bronze/{file['key']}",
        source_format=fmt,
    )

    columns = df.columns

    if not columns:
        raise RuntimeError("Empty source schema")

    if len(set(c.casefold() for c in columns)) != len(columns):
        raise RuntimeError("Duplicate column names")

    aggregate = df.agg(
        F.count(F.lit(1)).alias("_row_count"),
        F.array(*[
            F.count(F.col(quote_column(name)))
            for name in columns
        ]).alias("_counts"),
    ).withColumn("_index", F.lit(index))

    metadata = {
        "key": file["key"],
        "name": file["name"],
        "format": fmt,
        "columns": columns,
        "schema": df.schema.jsonValue(),
        "partitions": df.rdd.getNumPartitions(),
    }

    return aggregate, metadata


def finish_inspection(file, metadata, stats):
    records = int(stats["_row_count"])

    if records <= 0:
        raise RuntimeError(f"No records found: {file['name']}")

    expected = file.get("records")

    if expected is not None and records != expected:
        raise RuntimeError(
            f"Record count mismatch: expected={expected}, actual={records}"
        )

    return {
        **metadata,
        "records": records,
        "non_null_counts": {
            name: int(count)
            for name, count in zip(
                metadata["columns"], stats["_counts"]
            )
        },
    }


def inspect_files(spark, files):
    # Limit logical-plan size according to available parallelism.
    window = max(1, min(8, spark.sparkContext.defaultParallelism))
    results = []

    for offset in range(0, len(files), window):
        group = files[offset:offset + window]
        prepared = [
            prepare_inspection(spark, file, index)
            for index, file in enumerate(group)
        ]

        combined = prepared[0][0]

        for aggregate, _ in prepared[1:]:
            combined = combined.unionByName(aggregate)

        # Collect only aggregate rows, never source records.
        rows = combined.collect()
        stats = {row["_index"]: row for row in rows}

        if len(rows) != len(group) or set(stats) != set(range(len(group))):
            raise RuntimeError("Incomplete inspection results")

        for index, file in enumerate(group):
            results.append(
                finish_inspection(
                    file, prepared[index][1], stats[index]
                )
            )

        print(
            f"PASS INSPECTION_GROUP datasets={len(group)}",
            flush=True,
        )

    return results


def inspect_file(spark, file):
    return inspect_files(spark, [file])[0]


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
    spark.conf.set("spark.sql.adaptive.enabled", "true")
    spark.conf.set("spark.sql.adaptive.coalescePartitions.enabled", "true")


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
            items = []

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

                items.append(item)

            for dataset, result in zip(
                datasets, inspect_files(spark, items)
            ):

                if (
                    dataset.get("columns") is not None
                    and result["columns"]
                    != dataset["columns"]
                ):
                    raise RuntimeError(
                        "Dataset schema mismatch"
                    )

                result["dataset_id"] = dataset["dataset_id"]
                result["source_key"] = dataset["source_key"]

                if "sheet" in dataset:
                    result["sheet"] = dataset["sheet"]

                results.append(result)

        else:
            results = inspect_files(spark, files)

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
