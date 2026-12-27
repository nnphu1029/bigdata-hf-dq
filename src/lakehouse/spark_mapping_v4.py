"""Read verified multi-dataset execution plans using Spark."""

import hashlib
import hmac
import json
from pathlib import Path


MAX_PLAN_BYTES = 16 * 1024 * 1024

SUPPORTED_FORMATS = {
    "csv", "json", "jsonl", "ndjson", "parquet"
}


def load_execution_plan(path):

    with Path(path).open("rb") as stream:
        payload = stream.read(MAX_PLAN_BYTES + 1)

    if not 0 < len(payload) <= MAX_PLAN_BYTES:
        raise ValueError("Invalid execution plan size")

    plan = json.loads(payload)

    if plan["format_version"] != 4:
        raise ValueError("Unsupported execution plan")

    if plan["execution_mode"] != "STAGING_ONLY":
        raise ValueError("Invalid execution mode")

    if plan["status"] not in {"READY", "PARTIAL_READY"}:
        raise ValueError("Execution not permitted")

    content = dict(plan)
    digest = content.pop("plan_sha256")

    canonical = json.dumps(
        content,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    actual = hashlib.sha256(canonical).hexdigest()

    if not hmac.compare_digest(digest, actual):
        raise ValueError("Execution plan checksum mismatch")

    datasets = plan["datasets"]

    if len(datasets) != plan["dataset_count"]:
        raise ValueError("Dataset count mismatch")

    if len({d["dataset_id"] for d in datasets}) != len(datasets):
        raise ValueError("Duplicate dataset identity")

    if sum(d["source"]["total_rows"] for d in datasets) != (
        plan["total_rows"]
    ):
        raise ValueError("Source row count mismatch")

    executable_tables = set()

    for dataset in datasets:

        for table in dataset["tables"]:

            if dataset["table_plans"][table]["status"] != "READY":
                raise ValueError("Blocked table marked executable")

            executable_tables.add(table)

        if dataset["tables"] and dataset["status"] not in {
            "READY", "PARTIAL_READY"
        }:
            raise ValueError("Invalid dataset execution status")

    if executable_tables != set(plan["tables"]):
        raise ValueError("Executable table mismatch")

    return plan


def executable_datasets(plan, table=None):

    for dataset in plan["datasets"]:

        if not dataset["tables"]:
            continue

        if table is not None and table not in dataset["tables"]:
            continue

        yield dataset


def quoted(name):
    return "`" + name.replace("`", "``") + "`"


def read_mapped_dataset(spark, dataset):

    from pyspark.sql import functions as F

    if not dataset["tables"]:
        raise ValueError("Dataset is not executable")

    source = dataset["source"]

    if source["bucket"] != "bronze":
        raise ValueError("Expected Bronze source")

    fmt = source["format"]

    if fmt not in SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported source format: {fmt}")

    path = f"s3a://bronze/{source['key']}"

    reader = spark.read

    if fmt == "csv":

        raw = (
            reader
            .option("header", "true")
            .option("multiLine", "true")
            .option("mode", "FAILFAST")
            .csv(path)
        )

    elif fmt in {"json", "jsonl", "ndjson"}:

        raw = (
            reader
            .option(
                "multiLine",
                "true" if fmt == "json" else "false",
            )
            .option("mode", "FAILFAST")
            .option("primitivesAsString", "true")
            .json(path)
        )

    elif fmt == "parquet":

        raw = reader.parquet(path)

    else:
        raise ValueError("Unsupported format")

    expected = source["columns"]

    if len(raw.columns) != len(expected):
        raise RuntimeError("Bronze schema size changed")

    if set(raw.columns) != set(expected):
        raise RuntimeError("Bronze schema changed")

    if fmt == "csv" and raw.columns != expected:
        raise RuntimeError("CSV column order changed")

    projection = [
        F.col(quoted(column)).alias(slot)
        for slot, column in dataset["columns"].items()
    ]

    return raw.select(*projection)


class MappedDatasetCache:
    """Reuse projected Bronze datasets within one Spark attempt."""

    def __init__(self, spark):
        self.spark = spark
        self.frames = {}

    def read(self, dataset):

        from pyspark import StorageLevel

        key = dataset["dataset_id"]

        if key not in self.frames:
            self.frames[key] = read_mapped_dataset(
                self.spark, dataset
            ).persist(StorageLevel.MEMORY_AND_DISK)

        return self.frames[key]

    def close(self):

        for frame in self.frames.values():
            frame.unpersist()

        self.frames.clear()
