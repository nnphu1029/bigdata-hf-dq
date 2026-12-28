"""Distributed normalization and grouping of V4 DQ findings."""

import argparse
import json
from functools import reduce

from pyspark import StorageLevel
from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

GROUP_COLUMNS = [
    "engine",
    "category",
    "issue_type",
    "rule_id",
    "severity",
    "table_name",
]

DETECTORS = {
    "rule_issues": ("SPARK_SQL", "RECORD"),
    "iqr_issues": ("IQR", "RECORD"),
    "psi_issues": ("PSI", "POPULATION"),
    "if_issues": ("ISOLATION_FOREST", "PATIENT_YEAR"),
}

LINEAGE_COLUMNS = [
    "batch_id",
    "dq_run_id",
    "publication_sha256",
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--plan",
        default="/execution-plan.json",
    )
    args = parser.parse_args()

    with open(args.plan, encoding="utf-8") as handle:
        contract = json.load(handle)

    root = "s3a://silver/" + contract["output_prefix"]

    spark = create_spark_session(
        "MedHarmoniQ-Consolidation-V4",
        profile="dq",
    )

    cached = []

    def persist(df):
        df = df.persist(StorageLevel.MEMORY_AND_DISK)
        cached.append(df)
        return df

    try:
        frames = []

        for artifact, (engine, scope) in DETECTORS.items():
            df = (
                spark.read.format("delta")
                .option("versionAsOf", 0)
                .load(f"{root}/{artifact}")
            )

            if artifact == "rule_issues":
                if "issue_type" not in df.columns:
                    df = df.withColumn(
                        "issue_type",
                        F.col("rule_id"),
                    )

            df = df.select(
                *LINEAGE_COLUMNS,
                "engine",
                "rule_id",
                "category",
                "issue_type",
                F.upper("severity").alias("severity"),
                F.upper("scope").alias("scope"),
                F.upper("table_name").alias("table_name"),
                F.col("record_id").cast("string"),
                F.col("person_id").cast("long"),
                F.col("event_timestamp").cast("timestamp"),
                "evidence_json",
                F.col("detected_at").cast("timestamp"),
                F.lit(engine).alias("_expected_engine"),
                F.lit(scope).alias("_expected_scope"),
            )

            frames.append(df)

        raw = reduce(
            lambda a, b: a.unionByName(b),
            frames,
        )

        # Validate lineage and scope before publishing.
        valid = F.lit(True)

        for column in LINEAGE_COLUMNS:
            valid = valid & F.col(column).eqNullSafe(
                F.lit(contract[column])
            )

        valid = (
            valid
            & F.col("engine").eqNullSafe(
                F.col("_expected_engine")
            )
            & F.col("scope").eqNullSafe(
                F.col("_expected_scope")
            )
            & F.col("severity").isin(
                "INFO", "REVIEW", "WARNING", "ERROR"
            )
            & F.col("detected_at").isNotNull()
            & F.col("evidence_json").isNotNull()
            & F.json_object_keys("evidence_json").isNotNull()
        )

        for column in GROUP_COLUMNS:
            valid = (
                valid
                & F.col(column).isNotNull()
                & (F.length(F.trim(F.col(column))) > 0)
            )

        valid = valid & (
            (
                (F.col("scope") == "RECORD")
                & F.col("record_id").isNotNull()
                & (F.length(F.trim("record_id")) > 0)
                & F.col("table_name").isin(
                    "PERSON",
                    "CONDITION_OCCURRENCE",
                    "MEASUREMENT",
                    "DRUG_EXPOSURE",
                )
            )
            | (
                (F.col("scope") == "PATIENT_YEAR")
                & F.col("person_id").isNotNull()
                & F.col("record_id").isNull()
                & F.col("event_timestamp").isNotNull()
                & (
                    F.col("table_name")
                    == "PATIENT_YEAR_FEATURES"
                )
            )
            | (
                (F.col("scope") == "POPULATION")
                & F.col("record_id").isNull()
                & F.col("person_id").isNull()
            )
        )

        # Native Spark identity, without Python UDF.
        identity_columns = [
            "engine",
            "rule_id",
            "table_name",
            "record_id",
            "person_id",
            "evidence_json",
        ]

        issue_identity = F.to_json(
            F.struct(*identity_columns),
            {"ignoreNullFields": "false"},
        )

        # Preserve the original group ID algorithm.
        group_identity = F.concat_ws(
            "|",
            *[
                F.coalesce(F.col(c), F.lit("<NULL>"))
                for c in GROUP_COLUMNS
            ],
        )

        normalized = persist(
            raw.withColumn(
                "_valid",
                F.coalesce(valid, F.lit(False)),
            )
            .withColumn(
                "issue_id",
                F.substring(
                    F.sha2(issue_identity, 256),
                    1,
                    32,
                ),
            )
            .withColumn(
                "group_id",
                F.substring(
                    F.sha2(group_identity, 256),
                    1,
                    32,
                ),
            )
            .drop("_expected_engine", "_expected_scope")
        )

        integrity = normalized.agg(
            F.count("*").alias("total"),
            F.countDistinct("issue_id").alias("unique_ids"),
            F.count(
                F.when(~F.col("_valid"), 1)
            ).alias("invalid"),
        ).first()

        total = integrity["total"]

        if integrity["invalid"]:
            raise RuntimeError(
                f"Invalid findings: {integrity['invalid']}"
            )

        if integrity["unique_ids"] != total:
            raise RuntimeError(
                "Duplicate issue IDs require review"
            )

        issues = normalized.drop("_valid").select(
            "issue_id",
            "group_id",
            *GROUP_COLUMNS,
            "scope",
            "record_id",
            "person_id",
            "event_timestamp",
            "evidence_json",
            "detected_at",
            *LINEAGE_COLUMNS,
        )

        groups = persist(
            issues.groupBy(
                "group_id",
                *GROUP_COLUMNS,
                *LINEAGE_COLUMNS,
            ).agg(
                F.count("*").alias("issue_count"),
                F.countDistinct("person_id").alias(
                    "person_count"
                ),
                F.min("issue_id").alias("sample_issue_id"),
            )
        )

        summary = groups.agg(
            F.count("*").alias("total_groups"),
            F.countDistinct("group_id").alias(
                "unique_groups"
            ),
            F.coalesce(
                F.sum("issue_count"),
                F.lit(0),
            ).alias("grouped_issues"),
        ).first()

        if summary["grouped_issues"] != total:
            raise RuntimeError("Group count mismatch")

        if summary["total_groups"] != summary["unique_groups"]:
            raise RuntimeError("Duplicate group IDs")

        issues.write.format("delta").mode(
            "errorifexists"
        ).save(
            f"{root}/consolidated/issues_detail"
        )

        groups.write.format("delta").mode(
            "errorifexists"
        ).save(
            f"{root}/consolidated/issue_groups"
        )

        print("\n========== ISSUES BY ENGINE ==========")

        groups.groupBy("engine").agg(
            F.sum("issue_count").alias("issue_count")
        ).orderBy("engine").show(truncate=False)

        print("\n========== ISSUES BY SEVERITY ==========")

        groups.groupBy("severity").agg(
            F.sum("issue_count").alias("issue_count")
        ).orderBy("severity").show(truncate=False)

        print("\n========== ISSUE GROUPS ==========")

        groups.select(
            "engine",
            "rule_id",
            "severity",
            "issue_count",
            "person_count",
        ).orderBy(
            F.desc("issue_count")
        ).show(20, truncate=False)

        print("\n========== CONSOLIDATION RESULT ==========")
        print("TOTAL ISSUES:", total)
        print("UNIQUE ISSUE IDS:", integrity["unique_ids"])
        print("INVALID FINDINGS:", integrity["invalid"])
        print("TOTAL GROUPS:", summary["total_groups"])
        print("GROUPED ISSUES:", summary["grouped_issues"])
        print("OUTPUT:", f"{root}/consolidated")
        print("CONSOLIDATION V4: SUCCESS")

    finally:
        for df in reversed(cached):
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
