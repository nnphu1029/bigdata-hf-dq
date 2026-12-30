"""Distributed DQ metrics for published Silver snapshots."""

import argparse
import json
from functools import reduce

from pyspark import StorageLevel
from row_rule_groups import shuffle_partitions
from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

TABLES = {
    "person": "person_id",
    "condition_occurrence": "condition_occurrence_id",
    "measurement": "measurement_id",
    "drug_exposure": "drug_exposure_id",
}

LINEAGE = [
    "batch_id",
    "dq_run_id",
    "publication_sha256",
]


DIMENSIONS = (
    "engine", "severity", "category",
    "scope", "table_name"
)


def dimension_counts(issues):
    # Aggregate the finite dimension combinations before expanding into
    # individual dimensions, avoiding five tagged rows per raw finding.
    combinations = issues.groupBy(*DIMENSIONS).count()
    tagged = combinations.select(
        "count",
        F.explode(
            F.array(*[
                F.struct(
                    F.lit(c).alias("dimension"),
                    F.col(c).alias("value")
                )
                for c in DIMENSIONS
            ])
        ).alias("item")
    ).select("item.*", "count")

    result = {c: {} for c in DIMENSIONS}

    for row in tagged.groupBy(
        "dimension", "value"
    ).agg(F.sum("count").alias("count")).collect():
        result[row["dimension"]][row["value"]] = row["count"]

    return result


def membership(silver, affected, keys):
    """Exact key multiplicities without join fan-out or separate distinct."""
    null_key = F.lit(False)
    for name in keys:
        null_key = null_key | F.col(name).isNull()

    def tagged(frame, present, side):
        return frame.select(
            *keys,
            F.lit(present).alias("_present"),
            F.lit(1 - present).alias("_affected"),
            F.when(null_key, F.lit(side)).otherwise(F.lit(0)).alias("_null_side"),
        )

    return (
        tagged(silver, 1, 1).unionByName(tagged(affected, 0, 2))
        .groupBy(*keys, "_null_side").agg(
            F.sum("_present").alias("_present"),
            F.max("_affected").alias("_affected"),
        )
    )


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
        "MedHarmoniQ-DQ-Metrics-V4",
        profile="dq",
    )

    cached = []

    def persist(df):
        df = df.persist(StorageLevel.MEMORY_AND_DISK)
        cached.append(df)
        return df

    def read_delta(path, version=0):
        return (
            spark.read.format("delta")
            .option("versionAsOf", version)
            .load(path)
        )

    def with_lineage(df):
        for column in LINEAGE:
            df = df.withColumn(
                column,
                F.lit(contract[column]),
            )
        return df

    try:
        spark.conf.set("spark.sql.shuffle.partitions", str(shuffle_partitions(
            sum(contract["tables"].values()), spark.sparkContext.defaultParallelism
        )))
        issues = persist(
            read_delta(
                f"{root}/consolidated/issues_detail"
            ).select(
                *LINEAGE,
                "issue_id",
                "group_id",
                "engine",
                "category",
                "severity",
                "scope",
                "table_name",
                "record_id",
                "person_id",
            )
        )

        lineage_valid = F.lit(True)

        for column in LINEAGE:
            lineage_valid = (
                lineage_valid
                & F.col(column).eqNullSafe(
                    F.lit(contract[column])
                )
            )

        stats = issues.agg(
            F.count("*").alias("total_issues"),
            F.countDistinct("issue_id").alias(
                "unique_issues"
            ),
            F.countDistinct("group_id").alias(
                "total_groups"
            ),
            F.count(
                F.when(~lineage_valid, 1)
            ).alias("invalid_lineage"),
            F.count(
                F.when(
                    F.col("severity") != "INFO", 1
                )
            ).alias("open_issues"),
            F.count(
                F.when(
                    F.col("scope") == "POPULATION", 1
                )
            ).alias("population_issues"),
        ).first().asDict()

        if stats["invalid_lineage"]:
            raise RuntimeError("Invalid issue lineage")

        if stats["total_issues"] != stats["unique_issues"]:
            raise RuntimeError("Duplicate issue IDs")

        actionable = issues.filter(F.col("severity") != "INFO")

        # Read only primary keys from verified Silver.
        # No clinical payload columns are required.
        keys = []

        for table, pk in TABLES.items():
            artifact = contract["artifacts"][table]

            frame = read_delta(
                artifact["path"],
                artifact["version"],
            ).select(
                F.lit(table.upper()).alias("table_name"),
                F.col(pk).cast("string").alias("record_id"),
            )

            keys.append(frame)

        silver_keys = persist(
            reduce(
                lambda a, b: a.unionByName(b),
                keys,
            )
        )

        # Patient-level quality.
        patients = silver_keys.filter(
            F.col("table_name") == "PERSON"
        ).select(
            F.col("record_id").cast("long").alias(
                "person_id"
            )
        )

        affected_people = (
            actionable.filter(
                F.col("person_id").isNotNull()
                & F.col("scope").isin(
                    "RECORD", "PATIENT_YEAR"
                )
            )
            .select("person_id")
        )

        # Exact multiplicities: group keys once, retaining orphans and
        # duplicate Silver rows. Null keys from opposite sides never match.
        patient_stats = (
            membership(patients, affected_people, ["person_id"])
            .agg(
                F.coalesce(F.sum("_present"), F.lit(0)).alias("total_people"),
                F.coalesce(F.sum(F.when(F.col("_affected") == 1,
                                      F.col("_present")).otherwise(0)), F.lit(0))
                .alias("affected_people"),
                F.count(F.when((F.col("_present") == 0)
                               & (F.col("_affected") == 1), 1))
                .alias("orphan_people"),
            ).first().asDict()
        )
        orphan_people = patient_stats["orphan_people"]

        total_people = patient_stats["total_people"]
        affected = patient_stats["affected_people"]
        clean = total_people - affected

        dq_score = (
            round(100.0 * clean / total_people, 2)
            if total_people else 0.0
        )

        # Record-level quality.
        affected_records = (
            actionable.filter(
                F.col("scope") == "RECORD"
            )
            .select("table_name", "record_id")
        )

        grouped_records = persist(
            membership(silver_keys, affected_records, ["table_name", "record_id"])
            .groupBy("table_name").agg(
                F.sum("_present").alias("total_records"),
                F.sum(F.when(F.col("_affected") == 1,
                             F.col("_present")).otherwise(0)).alias("affected_records"),
                F.count(F.when((F.col("_present") == 0)
                               & (F.col("_affected") == 1), 1))
                .alias("unmatched_records"),
            )
        )

        # Count unmatched records before joining the fixed table catalog:
        # even an unknown table or a null key must still be rejected.
        record_stats = grouped_records.agg(
            F.coalesce(F.sum("total_records"), F.lit(0)).alias("total"),
            F.coalesce(F.sum("affected_records"), F.lit(0)).alias("affected"),
            F.coalesce(F.sum("unmatched_records"), F.lit(0)).alias("unmatched"),
        ).first()
        unmatched_records = record_stats["unmatched"]
        if unmatched_records:
            raise RuntimeError(f"Unmatched record findings: {unmatched_records}")

        table_catalog = spark.createDataFrame(
            [(t.upper(),) for t in TABLES], "table_name STRING"
        )
        table_metrics = (
            table_catalog.join(
                grouped_records.drop("unmatched_records"),
                "table_name", "left"
            ).fillna(0)
            .withColumn("clean_records", F.col("total_records") - F.col("affected_records"))
            .withColumn(
                "affected_rate_pct",
                F.when(F.col("total_records") > 0, F.round(
                    100.0 * F.col("affected_records") / F.col("total_records"), 2
                )).otherwise(F.lit(0.0)),
            )
        )

        # Bounded aggregates only.
        dimensions = dimension_counts(issues)

        for dimension, counts in dimensions.items():
            if sum(counts.values()) != stats["total_issues"]:
                raise RuntimeError(
                    f"Count mismatch: {dimension}"
                )

        summary = {
            "total_people": total_people,
            "affected_people": affected,
            "clean_people": clean,
            "dq_score_pct": dq_score,
            "total_records": record_stats["total"],
            "affected_records": record_stats["affected"],
            "total_issues": stats["total_issues"],
            "open_issues": stats["open_issues"],
            "issue_groups": stats["total_groups"],
            "population_issues": stats["population_issues"],
            "unmatched_person_ids": orphan_people,
            "unmatched_record_ids": unmatched_records,
            "partial": contract["partial"],
            "record_quarantine_count":
                contract["record_quarantine_count"],
            "score_method": "CLEAN_PATIENT_RATIO_V1",
            "excluded_severity": "INFO",
        }

        summary_df = with_lineage(
            spark.createDataFrame([summary])
            .withColumn(
                "dimension_counts_json",
                F.lit(
                    json.dumps(
                        dimensions,
                        sort_keys=True,
                    )
                ),
            )
            .withColumn(
                "computed_at",
                F.current_timestamp(),
            )
        )

        summary_df.write.format("delta").mode(
            "errorifexists"
        ).save(
            f"{root}/metrics/dq_summary"
        )

        with_lineage(
            table_metrics
        ).write.format("delta").mode(
            "errorifexists"
        ).save(
            f"{root}/metrics/table_metrics"
        )

        print("\n========== DQ METRICS ==========")

        print(
            json.dumps(
                summary,
                indent=2,
                ensure_ascii=False,
            )
        )

        print("\n========== DIMENSION COUNTS ==========")

        print(
            json.dumps(
                dimensions,
                indent=2,
                ensure_ascii=False,
            )
        )

        print("DQ METRICS V4: SUCCESS")

    finally:
        for df in reversed(cached):
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
