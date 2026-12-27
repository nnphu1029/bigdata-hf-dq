"""Validate references between staged OMOP vocabulary tables."""

from __future__ import annotations

import argparse
import json
import re
import time

from pyspark import StorageLevel
from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from vocabulary_schema import SCHEMAS

from process_vocabulary import (
    verify_schema,
    latest_version,
)

from validate_vocabulary_integrity import (
    read_report,
    require,
)


SMALL_TABLES = {
    "DOMAIN",
    "VOCABULARY",
    "CONCEPT_CLASS",
    "RELATIONSHIP",
}


REFERENCES = [
    ("FK01", "CONCEPT", "domain_id",
     "DOMAIN", "domain_id"),

    ("FK02", "CONCEPT", "vocabulary_id",
     "VOCABULARY", "vocabulary_id"),

    ("FK03", "CONCEPT", "concept_class_id",
     "CONCEPT_CLASS", "concept_class_id"),

    ("FK04", "CONCEPT_RELATIONSHIP", "concept_id_1",
     "CONCEPT", "concept_id"),

    ("FK05", "CONCEPT_RELATIONSHIP", "concept_id_2",
     "CONCEPT", "concept_id"),

    ("FK06", "CONCEPT_RELATIONSHIP", "relationship_id",
     "RELATIONSHIP", "relationship_id"),

    ("FK07", "DOMAIN", "domain_concept_id",
     "CONCEPT", "concept_id"),

    ("FK08", "VOCABULARY", "vocabulary_concept_id",
     "CONCEPT", "concept_id"),

    ("FK09", "CONCEPT_CLASS", "concept_class_concept_id",
     "CONCEPT", "concept_id"),

    ("FK10", "RELATIONSHIP", "relationship_concept_id",
     "CONCEPT", "concept_id"),

    ("FK11", "RELATIONSHIP", "reverse_relationship_id",
     "RELATIONSHIP", "relationship_id"),
]


def open_tables(spark, prefix, report):
    frames = {}

    require(
        set(report["tables"]) == set(SCHEMAS),
        "Incomplete vocabulary tables",
    )

    for table in sorted(SCHEMAS):
        entry = report["tables"][table]
        path = f"{prefix}/{table.lower()}"

        require(
            entry["target_path"] == path
            and entry["snapshot_version"] == 0
            and latest_version(spark, path) == 0,
            f"Invalid snapshot: {table}",
        )

        frame = (
            spark.read
            .format("delta")
            .option("versionAsOf", 0)
            .load(path)
        )

        verify_schema(frame, table)

        frames[table] = frame

    return frames


def validate_reference(
    frames,
    concept_keys,
    reference,
    report,
):
    started = time.monotonic()

    (
        check_id,
        source_table,
        source_column,
        target_table,
        target_column,
    ) = reference

    source = frames[source_table].select(
        F.col(source_column).alias("fk")
    )

    if target_table == "CONCEPT":
        target = concept_keys

    else:
        target = F.broadcast(
            frames[target_table].select(
                F.col(target_column).alias("fk")
            )
        )

    missing = source.join(
        target,
        on="fk",
        how="left_anti",
    )

    metrics = missing.agg(
        F.count("*").alias("missing_rows"),

        F.countDistinct("fk").alias(
            "missing_distinct_keys"
        ),

        F.count(
            F.when(
                F.col("fk").isNull(),
                F.lit(1),
            )
        ).alias("null_references"),

        F.min("fk").alias("min_missing_key"),
        F.max("fk").alias("max_missing_key"),

    ).first().asDict()

    source_rows = report["tables"][
        source_table
    ]["target_rows"]

    missing_rows = metrics["missing_rows"]

    return {
        "check_id": check_id,
        "status": (
            "PASS"
            if missing_rows == 0
            else "REVIEW_REQUIRED"
        ),
        "source_table": source_table,
        "source_column": source_column,
        "target_table": target_table,
        "target_column": target_column,
        "source_rows": source_rows,
        "matched_rows": source_rows - missing_rows,
        "missing_rows": missing_rows,
        "missing_distinct_keys": metrics[
            "missing_distinct_keys"
        ],
        "null_references": metrics[
            "null_references"
        ],
        "min_missing_key": metrics[
            "min_missing_key"
        ],
        "max_missing_key": metrics[
            "max_missing_key"
        ],
        "missing_percentage": round(
            100 * missing_rows / source_rows,
            8,
        ) if source_rows else 0.0,
        "elapsed_seconds": round(
            time.monotonic() - started,
            2,
        ),
    }


def execute(spark, version, attempt):
    prefix = (
        "s3a://reference/omop/vocabulary/delta/"
        f"version={version}/attempt={attempt}"
    )

    report = read_report(spark, prefix)

    require(
        report["status"] == "VOCABULARY_DELTA_STAGED"
        and report["version_id"] == version
        and report["attempt_id"] == attempt
        and report["publication_ready"] is False,
        "Invalid staging identity",
    )

    frames = open_tables(
        spark, prefix, report
    )

    concept_keys = (
        frames["CONCEPT"]
        .select(
            F.col("concept_id").alias("fk")
        )
        .persist(StorageLevel.MEMORY_AND_DISK)
    )

    results = []

    try:
        for reference in REFERENCES:
            print(
                f"\n===== {reference[0]}: "
                f"{reference[1]}.{reference[2]} =====",
                flush=True,
            )

            result = validate_reference(
                frames,
                concept_keys,
                reference,
                report,
            )

            results.append(result)

            print(
                json.dumps(result, indent=2),
                flush=True,
            )

    finally:
        concept_keys.unpersist()

    review = [
        item["check_id"]
        for item in results
        if item["status"] != "PASS"
    ]

    summary = {
        "status": (
            "VOCABULARY_REFERENCES_VERIFIED"
            if not review
            else "VOCABULARY_REFERENCES_REVIEW_REQUIRED"
        ),
        "version_id": version,
        "attempt_id": attempt,
        "checks_executed": len(results),
        "checks_passed": len(results) - len(review),
        "checks_requiring_review": review,
        "references": results,
        "publication_ready": False,
    }

    print(
        "\n===== REFERENTIAL INTEGRITY SUMMARY =====",
        flush=True,
    )

    print(
        json.dumps(summary, indent=2),
        flush=True,
    )

    print(
        "===== REFERENTIAL INTEGRITY SCAN COMPLETED =====",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--version", required=True
    )

    parser.add_argument(
        "--attempt", required=True
    )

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
        "MedHarmoniQ-Vocabulary-References"
    )

    try:
        spark.sparkContext.setLogLevel("WARN")

        settings = {
            "spark.sql.adaptive.enabled": "true",
            "spark.sql.adaptive.coalescePartitions.enabled": "true",
            "spark.sql.adaptive.skewJoin.enabled": "true",
            "spark.sql.shuffle.partitions": "48",
            "spark.sql.autoBroadcastJoinThreshold": "-1",
            "spark.sql.adaptive.autoBroadcastJoinThreshold": "-1",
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
