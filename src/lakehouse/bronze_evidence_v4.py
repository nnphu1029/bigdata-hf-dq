"""Resolve approved Bronze evidence for B4."""

import json

from functools import reduce

from pyspark import StorageLevel
from pyspark.sql import functions as F

from source_verification_v4 import resolve_lineage

from spark_mapping_v4 import (
    read_mapped_dataset,
    executable_datasets,
)

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


KEYS = [
    "dataset_id",
    "source_kind",
    "source_record_id",
]


def lookup_bronze(spark, resolved, plan):

    targets = resolved.withColumn(
        "source_kind",
        F.when(
            F.col("table_name") == "PERSON",
            "person",
        ).otherwise("event"),
    )

    requested = (
        targets.select(*KEYS)
        .dropna()
        .filter(
            F.length(F.trim("source_record_id")) > 0
        )
        .distinct()
    )

    datasets = [
        d for d in executable_datasets(plan)
        if "source_record_id" in d["columns"]
    ]
    known = [d["dataset_id"] for d in datasets]
    # Only collect IDs present in the verified, finite mapping plan.
    active = {
        row["dataset_id"]
        for row in requested.where(
            F.col("dataset_id").isin(known)
        ).select("dataset_id").distinct().collect()
    } if len(known) > 1 else set(known)

    candidates = []

    for dataset in datasets:

        if dataset["dataset_id"] not in active:
            continue

        raw = read_mapped_dataset(spark, dataset)

        record = F.col("source_record_id").cast("string")

        variants = []

        if "person" in dataset["tables"]:
            variants.append(
                F.struct(
                    F.lit("person").alias("source_kind"),
                    record.alias("source_record_id"),
                )
            )

        if set(dataset["tables"]) - {"person"}:
            variants.append(
                F.struct(
                    F.lit("event").alias("source_kind"),
                    F.trim(record).alias("source_record_id"),
                )
            )

        if not variants:
            continue

        fields = [
            F.col(c)
            for c in raw.columns
            if c not in {
                "person_source_value",
                "source_record_id",
            }
        ]

        # Serialize the full evidence only after record membership filtering.
        evidence = F.struct(*fields)

        projected = raw.select(
            F.lit(dataset["dataset_id"])
            .alias("dataset_id"),

            F.explode(F.array(*variants))
            .alias("key"),

            evidence.alias("_source_values"),

        ).select(
            "dataset_id",
            "key.*",
            "_source_values",
        )

        dataset_requested = requested.filter(
            F.col("dataset_id") == F.lit(
                dataset["dataset_id"]
            )
        )

        candidates.append(
            projected.join(
                dataset_requested,
                KEYS,
                "left_semi",
            ).withColumn(
                "source_values_json",
                F.to_json("_source_values", {"ignoreNullFields": "false"}),
            ).drop("_source_values")
        )

    if candidates:
        matched = reduce(
            lambda a, b: a.unionByName(b),
            candidates,
        )
    else:
        matched = spark.createDataFrame(
            [],
            "dataset_id string, "
            "source_kind string, "
            "source_record_id string, "
            "source_values_json string",
        )

    indexed = matched.groupBy(*KEYS).agg(
        F.count("*").alias("source_match_count"),
        F.first("source_values_json")
        .alias("source_values_json"),
    ).withColumn(
        "source_values_json",
        F.when(
            F.col("source_match_count") == 1,
            F.col("source_values_json"),
        ),
    )

    result = targets.join(
        indexed,
        KEYS,
        "left",
    )

    return result.withColumn(
        "bronze_status",

        F.when(
            F.col("dataset_id").isNull(),
            "LINEAGE_NOT_FOUND",
        ).when(
            F.col("source_record_id").isNull()
            | (F.length(F.trim("source_record_id")) == 0),
            "SOURCE_ID_MISSING",
        ).when(
            F.col("source_match_count").isNull(),
            "BRONZE_NOT_FOUND",
        ).when(
            F.col("source_match_count") != 1,
            "BRONZE_AMBIGUOUS",
        ).otherwise("BRONZE_MATCHED"),
    )


def main():

    with open(
        "/execution-plan.json",
        encoding="utf-8",
    ) as file:
        bundle = json.load(file)

    spark = create_spark_session(
        "MedHarmoniQ-BronzeEvidence-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    resolved = None

    try:

        resolved = resolve_lineage(
            spark,
            bundle["correction"],
        ).persist(
            StorageLevel.MEMORY_AND_DISK
        )

        result = lookup_bronze(
            spark,
            resolved,
            bundle["mapping_plan"],
        )

        summary = result.groupBy("issue_id").agg(
            F.first("table_name").alias("table_name"),
            F.count("*").alias("candidate_count"),

            F.first("bronze_status")
            .alias("single_status"),

        ).withColumn(
            "status",
            F.when(
                F.col("candidate_count") > 1,
                "MULTIPLE_SOURCE_OBSERVATIONS",
            ).otherwise(
                F.col("single_status")
            ),
        )

        rows = (
            summary
            .groupBy("table_name", "status")
            .count()
            .orderBy("table_name", "status")
            .collect()
        )

        print("========== BRONZE EVIDENCE V4 ==========")

        total = unique = 0

        for row in rows:

            print(
                f"{row.table_name:22} "
                f"{row.status:30} "
                f"{row['count']:>8}"
            )

            total += row["count"]

            if row.status == "BRONZE_MATCHED":
                unique += row["count"]

        print("----------------------------------------")
        print(f"Total findings:       {total}")
        print(f"Unique Bronze matches: {unique}")
        print(f"Review required:      {total - unique}")

        print(
            "RESULT:",
            "PASS" if unique == total
            else "REVIEW_REQUIRED",
        )

        print("========================================")

    finally:

        if resolved is not None:
            resolved.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
