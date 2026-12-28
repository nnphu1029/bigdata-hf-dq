"""Prepare distributed, group-scoped Correction inputs."""

import json

from functools import reduce

from pyspark import StorageLevel
from pyspark.sql import functions as F

from source_verification_v4 import open_delta, PK

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


DUPLICATE_RULES = [
    "CONDITION_DUPLICATE_CANDIDATE",
    "MEASUREMENT_DUPLICATE_CANDIDATE",
    "DRUG_DUPLICATE_CANDIDATE",
]


def prepare_targets(issues):

    sql = issues.filter(
        (F.col("engine") == "SPARK_SQL")
        & (F.col("scope") == "RECORD")
    )

    direct = sql.select(
        "group_id",
        F.lower("table_name").alias("table_name"),
        F.col("record_id").cast("long").alias("record_id"),
    )

    duplicates = (
        sql.filter(F.col("rule_id").isin(DUPLICATE_RULES))
        .withColumn(
            "duplicate_ids",
            F.from_json(
                F.get_json_object(
                    "evidence_json",
                    "$.duplicate_record_ids",
                ),
                "array<long>",
            ),
        )
    )

    if duplicates.filter(
        F.col("duplicate_ids").isNull()
        | (F.size("duplicate_ids") < 2)
    ).limit(1).count():

        raise RuntimeError("Invalid duplicate evidence")

    additional = duplicates.select(
        "group_id",
        F.lower("table_name").alias("table_name"),
        F.explode("duplicate_ids").alias("record_id"),
    )

    targets = direct.unionByName(
        additional
    ).distinct()

    invalid = targets.filter(
        F.col("record_id").isNull()
        | (F.col("record_id") <= 0)
        | ~F.col("table_name").isin(list(PK))
    )

    if invalid.limit(1).count():
        raise RuntimeError("Invalid correction target")

    return targets


def prepare_snapshots(spark, contract, targets):

    frames = []

    for table in contract["tables"]:

        artifact = contract["silver_artifacts"][table]

        cdm = open_delta(spark, artifact)

        pk = PK[table]

        requested = targets.filter(
            F.col("table_name") == table
        ).select(
            "group_id",
            "record_id",
        )

        matched = requested.alias("t").join(
            cdm.alias("r"),

            F.col("t.record_id")
            == F.col(f"r.{pk}"),

            "inner",
        )

        snapshot = F.to_json(
            F.struct(*[
                F.col(f"r.{column}").alias(column)
                for column in cdm.columns
            ]),
            {"ignoreNullFields": "false"},
        )

        text_values = F.to_json(
            F.struct(*[
                F.col(f"r.{column}")
                .cast("string").alias(column)
                for column in cdm.columns
            ]),
            {"ignoreNullFields": "false"},
        )

        frames.append(
            matched.select(
                F.col("t.group_id"),
                F.lit(table).alias("table_name"),
                F.col("t.record_id"),
                F.lit(artifact["version"])
                .alias("delta_version"),
                snapshot.alias("snapshot_json"),
                text_values.alias("text_values_json"),
            )
        )

    if not frames:
        raise RuntimeError("No Silver tables available")

    return reduce(
        lambda a, b: a.unionByName(b),
        frames,
    )


def main():

    with open(
        "/execution-plan.json",
        encoding="utf-8",
    ) as file:
        bundle = json.load(file)

    contract = bundle["correction"]
    output = bundle["output_uri"]

    spark = create_spark_session(
        "MedHarmoniQ-CorrectionPreparation-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    cached = []

    def persist(df):
        result = df.persist(
            StorageLevel.MEMORY_AND_DISK
        )
        cached.append(result)
        return result

    try:

        issues = persist(
            open_delta(
                spark,
                contract["dq_artifacts"]["issues_detail"],
            )
        )

        groups = open_delta(
            spark,
            contract["dq_artifacts"]["issue_groups"],
        )

        invalid_group = issues.filter(
            F.col("group_id").isNull()
            | ~F.col("group_id").rlike("^[a-f0-9]{32}$")
        )

        if invalid_group.limit(1).count():
            raise RuntimeError("Invalid group identifier")

        issue_count = issues.count()
        group_count = groups.count()

        if issue_count != contract[
            "dq_artifacts"
        ]["issues_detail"]["rows"]:
            raise RuntimeError("Issue count mismatch")

        if group_count != contract[
            "dq_artifacts"
        ]["issue_groups"]["rows"]:
            raise RuntimeError("Group count mismatch")

        targets = persist(
            prepare_targets(issues)
        )

        target_count = targets.count()

        snapshots = persist(
            prepare_snapshots(
                spark,
                contract,
                targets,
            )
        )

        stats = snapshots.agg(
            F.count("*").alias("total"),

            F.countDistinct(
                F.struct(
                    "group_id",
                    "table_name",
                    "record_id",
                )
            ).alias("unique"),
        ).first()

        if (
            stats["total"] != target_count
            or stats["unique"] != target_count
        ):
            raise RuntimeError(
                "Snapshot coverage or uniqueness mismatch"
            )

        print("[PASS] DQ issue and group counts")
        print("[PASS] Correction target resolution")
        print("[PASS] Snapshot coverage and identity")

        (
            groups.write
            .mode("errorifexists")
            .option("ignoreNullFields", "false")
            .json(f"{output}/groups")
        )

        (
            issues.write
            .mode("errorifexists")
            .option("ignoreNullFields", "false")
            .partitionBy("group_id")
            .json(f"{output}/findings")
        )

        (
            snapshots.write
            .mode("errorifexists")
            .option("ignoreNullFields", "false")
            .partitionBy("group_id")
            .json(f"{output}/snapshots")
        )

        receipt = {
            "issue_count": issue_count,
            "group_count": group_count,
            "target_count": target_count,
            "snapshot_count": stats["total"],
            "dq_manifest_sha256":
                contract["dq_manifest_sha256"],
            "correction_run_id":
                bundle["correction_run_id"],
            "cdm_mutations": 0,
        }

        (
            spark.createDataFrame([receipt])
            .coalesce(1)
            .write
            .mode("errorifexists")
            .json(f"{output}/receipt")
        )

        print("========== CORRECTION PREPARATION ==========")
        print(f"DQ findings:        {issue_count}")
        print(f"Issue groups:       {group_count}")
        print(f"Correction targets: {target_count}")
        print(f"Prepared snapshots: {stats['total']}")
        print("CDM mutations:      0")
        print("RESULT: PASS")
        print("============================================")

    finally:

        for df in cached:
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
