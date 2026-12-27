"""Structural integrity validation for staged OMOP vocabulary."""

from __future__ import annotations

import argparse
import json
import time
from functools import reduce
from operator import or_

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from vocabulary_schema import (
    SCHEMAS,
    PRIMARY_KEYS,
)

from process_vocabulary import (
    verify_schema,
    latest_version,
)

from profile_vocabulary import count_if


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_report(spark, prefix):
    path = prefix + "/_stage_report.json"

    jvm = spark._jvm
    conf = (
        spark.sparkContext
        ._jsc.hadoopConfiguration()
    )

    target = jvm.org.apache.hadoop.fs.Path(path)
    fs = target.getFileSystem(conf)

    size = fs.getFileStatus(target).getLen()

    require(
        0 < size <= 1024 * 1024,
        "Invalid staging report size",
    )

    stream = fs.open(target)

    try:
        payload = bytes(
            stream.readNBytes(int(size) + 1)
        )

        require(
            len(payload) == size,
            "Incomplete or changed staging report",
        )

    finally:
        stream.close()

    report = json.loads(
        payload.decode("utf-8")
    )

    require(
        isinstance(report, dict),
        "Invalid staging report structure",
    )

    print(
        "[PASS] Staging report loaded via Hadoop FS",
        flush=True,
    )

    return report


def validate_table(frame, table, expected_rows):
    started = time.monotonic()

    verify_schema(frame, table)

    keys = list(PRIMARY_KEYS[table])

    required = [
        name
        for name, _, nullable in SCHEMAS[table]
        if not nullable
    ]

    null_key = reduce(
        or_,
        [F.col(key).isNull() for key in keys],
    )

    aggregates = [
        F.count(F.lit(1)).alias("rows"),

        F.countDistinct(
            *[F.col(key) for key in keys]
        ).alias("distinct_keys"),

        count_if(null_key).alias("null_keys"),

        F.min(
            F.xxhash64(*frame.columns)
        ).alias("scan_probe"),
    ]

    for name in required:
        aggregates.append(
            count_if(
                F.col(name).isNull()
            ).alias(f"null__{name}")
        )

    for name, data_type, nullable in SCHEMAS[table]:

        if data_type == "integer":
            aggregates.append(
                count_if(
                    F.col(name) < 0
                ).alias(f"negative__{name}")
            )

        if data_type == "string" and not nullable:
            aggregates.append(
                count_if(
                    F.length(
                        F.trim(F.col(name))
                    ) == 0
                ).alias(f"blank__{name}")
            )

    if "valid_start_date" in frame.columns:
        aggregates.append(
            count_if(
                F.col("valid_start_date")
                > F.col("valid_end_date")
            ).alias("invalid_date_range")
        )

    row = frame.agg(*aggregates).first().asDict()

    duplicate_rows = (
        row["rows"]
        - row["null_keys"]
        - row["distinct_keys"]
    )

    nulls = {
        name: value
        for name, value in row.items()
        if name.startswith("null__")
    }

    blanks = {
        name: value
        for name, value in row.items()
        if name.startswith("blank__")
    }

    negatives = {
        name: value
        for name, value in row.items()
        if name.startswith("negative__")
    }

    checks = {
        "schema": True,
        "row_count": row["rows"] == expected_rows,
        "primary_key_not_null": row["null_keys"] == 0,
        "primary_key_unique": duplicate_rows == 0,
        "required_not_null": not any(nulls.values()),
        "required_not_blank": not any(blanks.values()),
        "nonnegative_ids": not any(negatives.values()),
        "valid_date_ranges": (
            row.get("invalid_date_range", 0) == 0
        ),
    }

    return {
        "table": table,
        "status": (
            "PASS"
            if all(checks.values())
            else "FAIL"
        ),
        "expected_rows": expected_rows,
        "actual_rows": row["rows"],
        "primary_keys": keys,
        "distinct_keys": row["distinct_keys"],
        "null_keys": row["null_keys"],
        "duplicate_key_rows": duplicate_rows,
        "required_nulls": nulls,
        "required_blanks": blanks,
        "negative_ids": negatives,
        "invalid_date_range": row.get(
            "invalid_date_range", 0
        ),
        "checks": checks,
        "elapsed_seconds": round(
            time.monotonic() - started, 2
        ),
    }


def execute(spark, version, attempt):
    prefix = (
        "s3a://reference/omop/vocabulary/delta/"
        f"version={version}/attempt={attempt}"
    )

    report = read_report(spark, prefix)

    require(
        report["status"] == "VOCABULARY_DELTA_STAGED",
        "Vocabulary is not staged",
    )

    require(
        report["version_id"] == version
        and report["attempt_id"] == attempt,
        "Staging identity mismatch",
    )

    require(
        report["publication_ready"] is False,
        "Unexpected publication state",
    )

    require(
        set(report["tables"]) == set(SCHEMAS),
        "Incomplete vocabulary tables",
    )

    results = {}

    order = [
        "DOMAIN",
        "VOCABULARY",
        "CONCEPT_CLASS",
        "RELATIONSHIP",
        "CONCEPT",
        "CONCEPT_RELATIONSHIP",
    ]

    for table in order:
        print(
            f"\n===== VALIDATING {table} =====",
            flush=True,
        )

        entry = report["tables"][table]
        path = f"{prefix}/{table.lower()}"

        require(
            entry["target_path"] == path,
            "Unexpected target path",
        )

        require(
            entry["snapshot_version"] == 0
            and latest_version(spark, path) == 0,
            f"Unexpected snapshot: {table}",
        )

        frame = (
            spark.read
            .format("delta")
            .option("versionAsOf", 0)
            .load(path)
        )

        results[table] = validate_table(
            frame,
            table,
            entry["target_rows"],
        )

        print(
            json.dumps(
                results[table],
                indent=2,
            ),
            flush=True,
        )

    failed = [
        table
        for table, result in results.items()
        if result["status"] != "PASS"
    ]

    summary = {
        "status": (
            "VOCABULARY_STRUCTURE_VERIFIED"
            if not failed
            else "VOCABULARY_STRUCTURE_FAILED"
        ),
        "version_id": version,
        "attempt_id": attempt,
        "tables_verified": len(results),
        "total_rows": sum(
            item["actual_rows"]
            for item in results.values()
        ),
        "failed_tables": failed,
        "tables": results,
        "publication_ready": False,
    }

    print(
        "\n===== STRUCTURAL INTEGRITY SUMMARY ====="
    )

    print(
        json.dumps(summary, indent=2),
        flush=True,
    )

    require(
        not failed,
        f"Structural validation failed: {failed}",
    )

    print(
        "===== VOCABULARY STRUCTURAL INTEGRITY PASSED =====",
        flush=True,
    )


def main():
    import re

    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--attempt", required=True)
    args = parser.parse_args()

    require(
        re.fullmatch(
            r"[0-9a-f]{64}", args.version
        ) is not None,
        "Invalid version",
    )

    require(
        re.fullmatch(
            r"[0-9a-f]{32}", args.attempt
        ) is not None,
        "Invalid attempt",
    )

    spark = create_spark_session(
        "MedHarmoniQ-Vocabulary-Integrity"
    )

    try:
        spark.sparkContext.setLogLevel("WARN")

        settings = {
            "spark.sql.adaptive.enabled": "true",
            "spark.sql.adaptive.coalescePartitions.enabled": "true",
            "spark.sql.adaptive.skewJoin.enabled": "true",
            "spark.sql.shuffle.partitions": "48",
            "spark.sql.adaptive.advisoryPartitionSizeInBytes": str(
                64 * 1024 * 1024
            ),
            "spark.sql.files.ignoreCorruptFiles": "false",
            "spark.sql.files.ignoreMissingFiles": "false",
            "spark.sql.session.timeZone": "UTC",
        }

        for key, value in settings.items():
            spark.conf.set(key, value)

        execute(
            spark,
            args.version,
            args.attempt,
        )

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
