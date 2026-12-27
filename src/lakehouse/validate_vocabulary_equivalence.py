"""Validate typed Raw-to-Delta vocabulary equivalence."""

import json
import time

from pyspark import StorageLevel

from spark_session import create_spark_session
from vocabulary_schema import (
    SCHEMAS,
    CSV_OPTIONS,
    spark_schema,
)

VERSION = (
    "2db3d55b4402e14492360084d50a01bb35"
    "cc7e80d876bc164212461e8e22bb14"
)

ATTEMPT = "8b49f8d93c9b4de6879e806f9efcabb8"

BASE = "s3a://reference/omop/vocabulary"

TABLE_ORDER = [
    "DOMAIN",
    "VOCABULARY",
    "CONCEPT_CLASS",
    "RELATIONSHIP",
    "CONCEPT",
    "CONCEPT_RELATIONSHIP",
]


def validate_table(spark, table):
    started = time.monotonic()

    raw_path = (
        f"{BASE}/raw/version={VERSION}/"
        f"tables/{table}.csv"
    )

    delta_path = (
        f"{BASE}/delta/version={VERSION}/"
        f"attempt={ATTEMPT}/{table.lower()}"
    )

    columns = [
        column[0] for column in SCHEMAS[table]
    ]

    options = {
        **CSV_OPTIONS,
        "quote": "",
    }

    raw = (
        spark.read
        .options(**options)
        .schema(spark_schema(table))
        .csv(raw_path)
        .select(*columns)
    )

    delta = (
        spark.read
        .format("delta")
        .option("versionAsOf", 0)
        .load(delta_path)
        .select(*columns)
    )

    if raw.dtypes != delta.dtypes:
        raise RuntimeError(
            f"Schema mismatch: {table}"
        )

    raw.persist(StorageLevel.MEMORY_AND_DISK)
    delta.persist(StorageLevel.MEMORY_AND_DISK)

    try:
        raw_rows = raw.count()
        delta_rows = delta.count()

        raw_only = raw.exceptAll(delta).count()
        delta_only = delta.exceptAll(raw).count()

        passed = (
            raw_rows == delta_rows
            and raw_only == 0
            and delta_only == 0
        )

        return {
            "table": table,
            "status": "PASS" if passed else "FAIL",
            "raw_rows": raw_rows,
            "delta_rows": delta_rows,
            "raw_only_rows": raw_only,
            "delta_only_rows": delta_only,
            "elapsed_seconds": round(
                time.monotonic() - started, 2
            ),
        }

    finally:
        raw.unpersist(blocking=True)
        delta.unpersist(blocking=True)


spark = create_spark_session(
    "VocabularyEquivalenceValidation"
)

try:
    settings = {
        "spark.sql.adaptive.enabled": "true",
        "spark.sql.adaptive.coalescePartitions.enabled": "true",
        "spark.sql.adaptive.skewJoin.enabled": "true",
        "spark.sql.shuffle.partitions": "48",
        "spark.sql.csv.parser.columnPruning.enabled": "false",
        "spark.sql.files.ignoreMissingFiles": "false",
        "spark.sql.files.ignoreCorruptFiles": "false",
        "spark.sql.session.timeZone": "UTC",
    }

    for key, value in settings.items():
        spark.conf.set(key, value)

    results = []

    for table in TABLE_ORDER:
        print(
            f"\n===== CHECKING {table} =====",
            flush=True,
        )

        result = validate_table(spark, table)
        results.append(result)

        print(
            json.dumps(result, indent=2),
            flush=True,
        )

    failed = [
        result["table"]
        for result in results
        if result["status"] != "PASS"
    ]

    summary = {
        "status": (
            "VOCABULARY_EQUIVALENCE_VERIFIED"
            if not failed
            else "VOCABULARY_EQUIVALENCE_FAILED"
        ),
        "version_id": VERSION,
        "attempt_id": ATTEMPT,
        "snapshot_version": 0,
        "tables_checked": len(results),
        "total_raw_rows": sum(
            r["raw_rows"] for r in results
        ),
        "total_delta_rows": sum(
            r["delta_rows"] for r in results
        ),
        "total_raw_only_rows": sum(
            r["raw_only_rows"] for r in results
        ),
        "total_delta_only_rows": sum(
            r["delta_only_rows"] for r in results
        ),
        "failed_tables": failed,
        "tables": results,
        "publication_ready": False,
    }

    print(
        "\n===== EQUIVALENCE SUMMARY =====",
        flush=True,
    )

    print(
        json.dumps(summary, indent=2),
        flush=True,
    )

    if failed:
        raise RuntimeError(
            f"Equivalence failed: {failed}"
        )

    print(
        "[PASS] Vocabulary equivalence verified",
        flush=True,
    )

finally:
    spark.stop()
