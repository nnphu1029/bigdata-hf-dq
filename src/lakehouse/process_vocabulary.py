"""Convert verified Athena vocabulary CSV to staged Delta tables."""

from __future__ import annotations

import argparse
import json
import time


from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from vocabulary_schema import SCHEMAS
from vocabulary_contract import (
    load_contract,
    canonical_bytes,
)

from profile_vocabulary import (
    read_table,
    profile_table,
)


SMALL_TABLES = {
    "CONCEPT_CLASS",
    "DOMAIN",
    "RELATIONSHIP",
    "VOCABULARY",
}

TYPE_MAP = {
    "integer": "int",
    "string": "string",
    "date": "date",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_schema(frame, table):
    expected = [
        (name, TYPE_MAP[data_type])
        for name, data_type, _ in SCHEMAS[table]
    ]

    actual = [
        (field.name, field.dataType.simpleString())
        for field in frame.schema.fields
    ]

    require(
        actual == expected,
        f"Delta schema mismatch: {table}",
    )


def latest_version(spark, path):
    require(
        path.startswith(
            "s3a://reference/omop/vocabulary/delta/"
        )
        and "`" not in path,
        "Invalid Delta history path",
    )

    row = spark.sql(
        f"DESCRIBE HISTORY delta.`{path}` LIMIT 1"
    ).first()

    require(
        row is not None,
        "Delta history is empty",
    )

    return int(row["version"])


def write_table(spark, table, entry):
    started = time.monotonic()

    print(
        f"\n===== PROCESSING {table} =====",
        flush=True,
    )

    source = read_table(
        spark,
        table,
        entry["source_path"],
    )

    source_partitions = source.rdd.getNumPartitions()

    # The source was profiled previously.
    # Revalidate its current contents before writing.
    source_profile = profile_table(source, table)

    require(
        source_profile["status"] == "PASS",
        f"Source profiling failed: {table}",
    )

    output = (
        source.coalesce(1)
        if table in SMALL_TABLES
        else source
    )

    (
        output.write
        .format("delta")
        .mode("errorifexists")
        .option("compression", "snappy")
        .save(entry["target_path"])
    )

    print(
        f"[PASS] {table}: Delta write",
        flush=True,
    )

    require(
        latest_version(
            spark, entry["target_path"]
        ) == 0,
        f"Unexpected Delta version: {table}",
    )

    snapshot = (
        spark.read
        .format("delta")
        .option("versionAsOf", 0)
        .load(entry["target_path"])
    )

    verify_schema(snapshot, table)

    target_profile = profile_table(snapshot, table)

    require(
        target_profile["status"] == "PASS",
        f"Delta profiling failed: {table}",
    )

    require(
        target_profile["row_count"]
        == source_profile["row_count"],
        f"Row reconciliation failed: {table}",
    )

    for field in (
        "required_nulls",
        "negative_ids",
        "invalid_date_range",
        "scan_probe",
    ):
        require(
            target_profile[field]
            == source_profile[field],
            f"Profile mismatch: {table}.{field}",
        )

    files = snapshot.inputFiles()

    require(
        len(files) > 0,
        f"No Delta data files: {table}",
    )

    result = {
        "status": "PASS",
        "table": table,
        "source_path": entry["source_path"],
        "target_path": entry["target_path"],
        "snapshot_version": 0,
        "source_rows": source_profile["row_count"],
        "target_rows": target_profile["row_count"],
        "column_count": len(snapshot.columns),
        "source_partitions": source_partitions,
        "data_file_count": len(files),
        "schema_verified": True,
        "row_count_verified": True,
        "profile_verified": True,
        "elapsed_seconds": round(
            time.monotonic() - started, 2
        ),
    }

    print(
        json.dumps(result, indent=2),
        flush=True,
    )

    print(
        f"[PASS] {table}: Snapshot verified",
        flush=True,
    )

    return result


def write_report(spark, path, report):
    payload = canonical_bytes(report)

    require(
        len(payload) <= 1024 * 1024,
        "Vocabulary report too large",
    )

    jvm = spark._jvm

    conf = (
        spark.sparkContext
        ._jsc.hadoopConfiguration()
    )

    target = jvm.org.apache.hadoop.fs.Path(path)

    fs = target.getFileSystem(conf)

    # overwrite=False
    stream = fs.create(target, False)

    try:
        stream.write(bytearray(payload))
    finally:
        stream.close()

    print(
        "[PASS] Staging report written",
        flush=True,
    )


def execute(spark, contract):
    results = {}

    # Process smaller tables first to fail early
    # on schema or storage problems.
    order = [
        "DOMAIN",
        "VOCABULARY",
        "CONCEPT_CLASS",
        "RELATIONSHIP",
        "CONCEPT",
        "CONCEPT_RELATIONSHIP",
    ]

    for table in order:
        results[table] = write_table(
            spark,
            table,
            contract["tables"][table],
        )

    source_rows = sum(
        item["source_rows"]
        for item in results.values()
    )

    target_rows = sum(
        item["target_rows"]
        for item in results.values()
    )

    require(
        source_rows == target_rows,
        "Total row reconciliation failed",
    )

    report = {
        "schema_version": 1,
        "status": "VOCABULARY_DELTA_STAGED",
        "version_id": contract["version_id"],
        "attempt_id": contract["attempt_id"],
        "contract_sha256": contract["contract_sha256"],
        "schema_sha256": contract["schema_sha256"],
        "delta_prefix": contract["delta_prefix"],
        "tables_written": len(results),
        "total_source_rows": source_rows,
        "total_target_rows": target_rows,
        "total_data_files": sum(
            item["data_file_count"]
            for item in results.values()
        ),
        "tables": results,
        "publication_ready": False,
    }

    report_path = (
        contract["delta_prefix"]
        + "/_stage_report.json"
    )

    write_report(spark, report_path, report)

    print(
        "\n===== VOCABULARY DELTA SUMMARY =====",
        flush=True,
    )

    print(
        json.dumps(report, indent=2),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--contract", required=True)
    args = parser.parse_args()

    contract = load_contract(args.contract)

    spark = create_spark_session(
        "MedHarmoniQ-Vocabulary-Processor"
    )

    try:
        spark.sparkContext.setLogLevel("WARN")

        settings = {
            "spark.sql.session.timeZone": "UTC",
            "spark.sql.legacy.timeParserPolicy": "CORRECTED",
            "spark.sql.adaptive.enabled": "true",
            "spark.sql.adaptive.coalescePartitions.enabled": "true",
            "spark.sql.shuffle.partitions": "12",
            "spark.sql.files.maxPartitionBytes": str(
                128 * 1024 * 1024
            ),
            "spark.sql.files.ignoreCorruptFiles": "false",
            "spark.sql.files.ignoreMissingFiles": "false",
            "spark.sql.csv.parser.columnPruning.enabled": "false",
            "spark.sql.parquet.compression.codec": "snappy",
        }

        for key, value in settings.items():
            spark.conf.set(key, value)

        execute(spark, contract)

        print(
            "===== SPARK VOCABULARY DELTA WRITE PASSED =====",
            flush=True,
        )

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
