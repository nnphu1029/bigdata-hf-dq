"""Distributed source-lineage resolution for B4."""

import json
from functools import reduce
from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

PK = {
    "person": "person_id",
    "condition_occurrence": "condition_occurrence_id",
    "measurement": "measurement_id",
    "drug_exposure": "drug_exposure_id",
}


def open_delta(spark, artifact):
    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


def normalize_lineage(spark, contract, table):

    artifact = contract["silver_artifacts"][
        f"_{table}_lineage"
    ]

    df = open_delta(spark, artifact)

    if table == "person":
        return df.select(
            F.lit(table.upper()).alias("table_name"),
            F.col("person_id")
            .cast("string").alias("record_id"),
            F.col("dataset_id"),
            F.col("source_record_id"),
            F.lit("person").alias("semantic_slot"),
        )

    return df.select(
        F.lit(table.upper()).alias("table_name"),
        F.col(PK[table])
        .cast("string").alias("record_id"),
        F.col("_dataset_id").alias("dataset_id"),
        F.col("_record_key").alias("source_record_id"),
        F.col("_slot").alias("semantic_slot"),
    )


def frame_stats(df, invalid=None, key=None):
    expressions = [F.count("*").alias("rows")]

    if invalid is not None:
        expressions.append(
            F.count(F.when(invalid, 1)).alias("invalid")
        )

    if key is not None:
        expressions.append(
            F.countDistinct(
                F.struct(F.col(key))
            ).alias("unique")
        )

    return df.agg(*expressions).first().asDict()


def resolve_lineage(spark, contract, issue_ids=None):

    issues = open_delta(
        spark,
        contract["dq_artifacts"]["issues_detail"],
    ).filter(F.col("scope") == "RECORD")

    if issue_ids is not None:
        issues = issues.join(
            issue_ids.select("issue_id"),
            "issue_id",
            "left_semi"
        )

    tables = list(contract["tables"])
    if issue_ids is not None and len(tables) > 1:
        # Inspect only bounded table names, not the findings themselves.
        present = {
            row["table_name"]
            for row in issues.where(
                F.col("table_name").isin([t.upper() for t in tables])
            ).select("table_name").distinct().collect()
        }
        tables = [t for t in tables if t.upper() in present] or tables

    lineage = reduce(
        lambda a, b: a.unionByName(b),
        [
            normalize_lineage(spark, contract, table)
            for table in tables
        ],
    )

    return issues.join(
        lineage,
        ["table_name", "record_id"],
        "left",
    )


def summarize(resolved):

    return (
        resolved.groupBy("issue_id")
        .agg(
            F.first("table_name").alias("table_name"),
            F.count("dataset_id").alias("lineage_count"),
            F.count(
                F.when(
                    F.col("source_record_id").isNotNull()
                    & (F.length(F.trim("source_record_id")) > 0),
                    1,
                )
            ).alias("source_id_count"),
        )
        .withColumn(
            "status",
            F.when(
                F.col("lineage_count") == 0,
                "LINEAGE_NOT_FOUND",
            )
            .when(
                F.col("lineage_count") > 1,
                "MULTIPLE_SOURCE_OBSERVATIONS",
            )
            .when(
                F.col("source_id_count") == 0,
                "SOURCE_ID_MISSING",
            )
            .otherwise("SOURCE_IDENTIFIED"),
        )
    )


def main():

    with open("/execution-plan.json", encoding="utf-8") as f:
        contract = json.load(f)

    spark = create_spark_session(
        "MedHarmoniQ-SourceVerification-V4",
        profile="dq",
    )

    try:
        resolved = resolve_lineage(spark, contract)
        summary = summarize(resolved)

        print("===== SOURCE LINEAGE SUMMARY =====")

        (
            summary
            .groupBy("table_name", "status")
            .count()
            .orderBy("table_name", "status")
            .show(truncate=False)
        )

        print("SOURCE LINEAGE PROBE: SUCCESS")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
