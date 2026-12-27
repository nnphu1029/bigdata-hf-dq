"""Distributed profiling of verified Athena vocabulary CSV."""

from __future__ import annotations

import argparse
import json

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from vocabulary_schema import (
    SCHEMAS,
    CSV_OPTIONS,
    spark_schema,
)

from vocabulary_contract import load_contract


def count_if(condition):
    return F.count(
        F.when(condition, F.lit(1))
    )


def read_table(spark, table, path):
    return (
        spark.read
        .options(**CSV_OPTIONS)
        .schema(spark_schema(table))
        .csv(path)
    )


def profile_table(frame, table):
    fields = SCHEMAS[table]

    required = [
        name
        for name, _, nullable in fields
        if not nullable
    ]

    integer_columns = [
        name
        for name, data_type, _ in fields
        if data_type == "integer"
    ]

    aggregates = [
        F.count(F.lit(1)).alias("row_count"),

        # Force all logical columns to participate
        # in the data scan.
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

    for name in integer_columns:
        aggregates.append(
            count_if(
                F.col(name) < 0
            ).alias(f"negative__{name}")
        )

    if "valid_start_date" in frame.columns:
        aggregates.append(
            count_if(
                F.col("valid_start_date")
                > F.col("valid_end_date")
            ).alias("invalid_date_range")
        )

    row = frame.agg(*aggregates).first().asDict()

    result = {
        "table": table,
        "row_count": row["row_count"],
        "column_count": len(frame.columns),
        "partitions": frame.rdd.getNumPartitions(),
        "required_nulls": {
            name: row[f"null__{name}"]
            for name in required
        },
        "negative_ids": {
            name: row[f"negative__{name}"]
            for name in integer_columns
        },
        "invalid_date_range": row.get(
            "invalid_date_range", 0
        ),
        "scan_probe": row["scan_probe"],
    }

    result["checks"] = {
        "nonempty": result["row_count"] > 0,
        "required_fields": not any(
            result["required_nulls"].values()
        ),
        "nonnegative_ids": not any(
            result["negative_ids"].values()
        ),
        "date_ranges": (
            result["invalid_date_range"] == 0
        ),
    }

    result["status"] = (
        "PASS"
        if all(result["checks"].values())
        else "FAIL"
    )

    return result


def concept_distribution(frame):
    rows = (
        frame.groupBy(
            "vocabulary_id",
            "domain_id",
            "standard_concept",
        )
        .count()
        .orderBy(
            F.desc("count"),
            "vocabulary_id",
            "domain_id",
            "standard_concept",
        )
        .collect()
    )

    return [row.asDict() for row in rows]


def execute(spark, contract):
    results = {}
    distribution = []

    for table, entry in sorted(
        contract["tables"].items()
    ):
        print(
            f"\n===== PROFILING {table} =====",
            flush=True,
        )

        frame = read_table(
            spark,
            table,
            entry["source_path"],
        )

        result = profile_table(frame, table)
        results[table] = result

        print(
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )

        if table == "CONCEPT":
            distribution = concept_distribution(frame)

    failed = [
        table
        for table, result in results.items()
        if result["status"] != "PASS"
    ]

    summary = {
        "status": (
            "VOCABULARY_PROFILED"
            if not failed
            else "VOCABULARY_PROFILE_FAILED"
        ),
        "version_id": contract["version_id"],
        "attempt_id": contract["attempt_id"],
        "contract_sha256": contract["contract_sha256"],
        "tables_profiled": len(results),
        "total_rows": sum(
            item["row_count"]
            for item in results.values()
        ),
        "failed_tables": failed,
        "tables": results,
        "concept_distribution": distribution,
        "delta_written": False,
        "publication_ready": False,
    }

    print("\n===== VOCABULARY PROFILE SUMMARY =====")

    print(
        json.dumps(
            summary,
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )

    if failed:
        raise RuntimeError(
            f"Vocabulary profiling failed: {failed}"
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--contract", required=True)
    args = parser.parse_args()

    contract = load_contract(args.contract)

    spark = create_spark_session(
        "MedHarmoniQ-Vocabulary-Profiler"
    )

    try:
        spark.sparkContext.setLogLevel("WARN")

        settings = {
            "spark.sql.session.timeZone": "UTC",
            "spark.sql.legacy.timeParserPolicy": "CORRECTED",
            "spark.sql.adaptive.enabled": "true",
            "spark.sql.adaptive.coalescePartitions.enabled": "true",
            "spark.sql.adaptive.skewJoin.enabled": "true",
            "spark.sql.shuffle.partitions": "12",
            "spark.sql.files.maxPartitionBytes": str(
                128 * 1024 * 1024
            ),
            "spark.sql.files.ignoreCorruptFiles": "false",
            "spark.sql.files.ignoreMissingFiles": "false",
            "spark.sql.csv.parser.columnPruning.enabled": "false",
        }

        for key, value in settings.items():
            spark.conf.set(key, value)

        execute(spark, contract)

        print(
            "===== SPARK VOCABULARY PROFILING PASSED =====",
            flush=True,
        )

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
