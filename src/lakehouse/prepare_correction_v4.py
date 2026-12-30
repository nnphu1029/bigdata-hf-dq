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


def _record_scope():
    return (
        (F.col("engine") == "SPARK_SQL")
        & (F.col("scope") == "RECORD")
    )


def _duplicate_ids():
    return F.from_json(
        F.get_json_object(
            "evidence_json",
            "$.duplicate_record_ids",
        ),
        "array<long>",
    )


def _invalid_duplicate():
    ids = _duplicate_ids()
    return (
        _record_scope()
        & F.col("rule_id").isin(DUPLICATE_RULES)
        & (ids.isNull() | (F.size(ids) < 2))
    )


def _invalid_target():
    return (
        F.col("record_id").isNull()
        | (F.col("record_id") <= 0)
        | ~F.col("table_name").isin(list(PK))
    )


def _build_targets(issues):
    direct = F.array(
        F.col("record_id").cast("long")
    )

    ids = F.when(
        F.col("rule_id").isin(DUPLICATE_RULES),
        F.concat(direct, _duplicate_ids()),
    ).otherwise(direct)

    return (
        issues.filter(_record_scope())
        .select(
            "group_id",
            F.lower("table_name").alias("table_name"),
            F.explode(ids).alias("record_id"),
        )
        .distinct()
    )


def prepare_targets(issues):
    # Preserve validation for standalone callers.
    if issues.filter(
        _invalid_duplicate()
    ).limit(1).count():
        raise RuntimeError("Invalid duplicate evidence")

    targets = _build_targets(issues)

    if targets.filter(
        _invalid_target()
    ).limit(1).count():
        raise RuntimeError("Invalid correction target")

    return targets


def prepare_snapshots(spark, contract, targets, active_tables=None):

    frames = []

    tables = list(contract["tables"])
    if active_tables is not None:
        # Keep the original empty-frame construction for empty input.
        tables = [t for t in tables if t in active_tables] or tables

    for table in tables:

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

        invalid_group = (
            F.col("group_id").isNull()
            | ~F.col("group_id").rlike(
                "^[a-f0-9]{32}$"
            )
        )

        issue_stats = issues.agg(
            F.count("*").alias("total"),
            F.count(
                F.when(invalid_group, 1)
            ).alias("invalid_group"),
            F.count(
                F.when(_invalid_duplicate(), 1)
            ).alias("invalid_duplicate"),
        ).first()

        if issue_stats["invalid_group"]:
            raise RuntimeError("Invalid group identifier")

        if issue_stats["invalid_duplicate"]:
            raise RuntimeError("Invalid duplicate evidence")

        issue_count = issue_stats["total"]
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
            _build_targets(issues)
        )

        target_stats = targets.agg(
            F.count("*").alias("total"),
            F.count(
                F.when(_invalid_target(), 1)
            ).alias("invalid"),
            F.collect_set(
                F.when(F.col("table_name").isin(list(PK)),
                       F.col("table_name"))
            ).alias("active_tables"),
        ).first()

        if target_stats["invalid"]:
            raise RuntimeError("Invalid correction target")

        target_count = target_stats["total"]

        snapshots = persist(
            prepare_snapshots(
                spark,
                contract,
                targets,
                active_tables=target_stats["active_tables"],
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
            # Group-scoped readers need fewer small objects. Findings are
            # intentionally not repartitioned: their order can affect ops.
            snapshots.repartition("group_id").write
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
