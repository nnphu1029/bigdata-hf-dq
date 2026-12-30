"""Distributed manual correction candidate selection."""

import json

from pyspark import StorageLevel
from pyspark.sql import functions as F
from pyspark.sql.window import Window

from source_verification_v4 import resolve_lineage, frame_stats
from bronze_evidence_v4 import lookup_bronze

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def open_delta(spark, artifact):

    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


def main():

    with open(
        "/execution-plan.json",
        encoding="utf-8",
    ) as handle:
        plan = json.load(handle)

    spark = create_spark_session(
        "MedHarmoniQ-Manual-Candidates-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    cached = []

    def persist(df):
        df = df.persist(StorageLevel.MEMORY_AND_DISK)
        cached.append(df)
        return df

    try:

        issues = open_delta(
            spark,
            plan["issues_artifact"],
        )

        measurements = open_delta(
            spark,
            plan["measurement_artifact"],
        )

        require(
            issues.count() == plan["total_issues"],
            "DQ issue count mismatch",
        )

        print("[PASS] DQ findings identity")

        proposals = persist(spark.read.schema(
            """
            group_id STRING,
            ops ARRAY<STRUCT<
                kind: STRING,
                table: STRING,
                record_id: LONG,
                new: STRING
            >>
            """
        ).json(plan["proposals_path"]))

        proposal_stats = proposals.agg(
            F.count("*").alias("proposals"),
            F.coalesce(F.sum(
                F.when(F.col("ops").isNull(), 0).otherwise(F.size("ops"))
            ), F.lit(0)).alias("operations"),
        ).first()
        require(
            proposal_stats["proposals"] == plan["total_proposals"],
            "Proposal count mismatch",
        )

        operations = proposals.select(
            F.explode("ops").alias("op")
        ).select("op.*")

        require(
            proposal_stats["operations"] == plan["total_operations"],
            "Operation count mismatch",
        )

        measurement_ops = operations.filter(
            F.col("table") == "measurement"
        )

        reserved = persist(
            measurement_ops.select(F.explode(
                F.when(
                    F.col("kind") == "delete",
                    F.array("record_id", F.col("new").cast("long"))
                ).otherwise(F.array("record_id"))
            ).alias("record_id")).distinct()
        )

        stats = frame_stats(
            reserved,
            invalid=F.col("record_id").isNull()
            | (F.col("record_id") <= 0),
        )

        require(stats["invalid"] == 0, "Invalid reserved measurement")

        reserved_count = stats["rows"]

        proposals.unpersist()

        print("[PASS] Agent reservation control")

        priority = plan["priority"]

        direct_rules = [
            rule for rule in priority
            if rule != "IQR"
        ]

        eligible = persist(
            issues.filter(
                (F.col("table_name") == "MEASUREMENT")
                & (F.col("scope") == "RECORD")
                & (
                    F.col("rule_id").isin(direct_rules)
                    | (
                        (F.col("engine") == "IQR")
                        & (
                            F.col("issue_type")
                            == "UNIVARIATE_OUTLIER"
                        )
                        & (F.col("severity") == "REVIEW")
                    )
                )
            ).withColumn(
                "record_id",
                F.col("record_id").cast("long"),
            ).withColumn(
                "kind",
                F.when(
                    F.col("engine") == "IQR",
                    F.lit("IQR"),
                ).otherwise(F.col("rule_id"))
            )
        )

        stats = frame_stats(
            eligible,
            invalid=F.col("record_id").isNull()
            | (F.col("record_id") <= 0),
        )

        require(stats["invalid"] == 0, "Invalid manual finding ID")

        eligible_count = stats["rows"]

        unreserved = persist(
            eligible.join(
                reserved,
                "record_id",
                "left_anti",
            )
        )

        unreserved_count = unreserved.count()

        eligible.unpersist()
        reserved.unpersist()

        snapshots = measurements.select(
            F.col("measurement_id").cast("long")
            .alias("record_id"),

            F.col("person_id").alias("snapshot_person_id"),

            "value_as_number",

            F.lit(True).alias("_snapshot_found"),
        )

        joined = persist(
            unreserved.join(
                snapshots,
                "record_id",
                "left",
            )
        )

        invalid_snapshot = (
            F.col("_snapshot_found").isNull()
            | F.col("person_id").isNull()
            | F.col("snapshot_person_id").isNull()
            | (F.col("person_id") != F.col("snapshot_person_id"))
        )
        valid_filter = (
            (F.col("kind") != "MEASUREMENT_RESULT_MISSING")
            | F.col("value_as_number").isNull()
        )
        stats = joined.agg(
            F.count("*").alias("rows"),
            F.count(F.when(invalid_snapshot, 1)).alias("invalid"),
            F.count(F.when(valid_filter, 1)).alias("valid"),
        ).first()

        require(
            stats["rows"] == unreserved_count,
            "Duplicate Silver snapshots"
        )

        require(
            stats["invalid"] == 0,
            "Snapshot or patient identity mismatch"
        )

        unreserved.unpersist()

        print("[PASS] Silver snapshot identity")

        valid = joined.filter(valid_filter)
        valid_count = stats["valid"]

        rank = F.lit(999)

        for kind, value in priority.items():
            rank = F.when(
                F.col("kind") == kind,
                F.lit(value),
            ).otherwise(rank)

        candidates = persist(
            valid.withColumn(
                "_priority", rank
            ).withColumn(
                "_rank",
                F.row_number().over(
                    Window.partitionBy("record_id")
                    .orderBy("_priority", "issue_id")
                ),
            ).filter(
                F.col("_rank") == 1
            ).select(
                "issue_id",
                "group_id",
                "rule_id",
                "record_id",
                "person_id",
                "kind",
                F.lit("PENDING_SOURCE_REVIEW")
                .alias("status"),
            )
        )

        stats = frame_stats(
            candidates,
            key="record_id"
        )

        candidate_count = stats["rows"]

        require(
            stats["unique"] == candidate_count,
            "Duplicate manual candidates"
        )

        joined.unpersist()

        print("[PASS] Candidate uniqueness")

        resolved = persist(
            resolve_lineage(
                spark,
                plan["correction"],
                issue_ids=candidates.select("issue_id"),
            )
        )

        evidence = lookup_bronze(
            spark,
            resolved,
            plan["mapping_plan"],
        )

        source_summary = evidence.groupBy("issue_id").agg(
            F.count("*").alias("source_observations"),

            F.first("bronze_status")
            .alias("_bronze_status"),

            F.first("dataset_id")
            .alias("_dataset_id"),

            F.first("source_record_id")
            .alias("_source_record_id"),

            F.first(
                F.sha2("source_values_json", 256)
            ).alias("_evidence_sha256"),
        )

        verified = persist(
            candidates.join(
                source_summary,
                "issue_id",
                "left",
            ).withColumn(
                "bronze_status",
                F.when(
                    F.col("source_observations").isNull(),
                    "LINEAGE_NOT_FOUND",
                ).when(
                    F.col("source_observations") != 1,
                    "MULTIPLE_SOURCE_OBSERVATIONS",
                ).when(
                    (F.col("_bronze_status") == "BRONZE_MATCHED")
                    & F.col("_evidence_sha256").isNull(),
                    "EVIDENCE_MISSING",
                ).otherwise(
                    F.col("_bronze_status")
                ),
            ).withColumn(
                "dataset_id",
                F.when(
                    F.col("bronze_status") == "BRONZE_MATCHED",
                    F.col("_dataset_id"),
                ),
            ).withColumn(
                "source_record_id",
                F.when(
                    F.col("bronze_status") == "BRONZE_MATCHED",
                    F.col("_source_record_id"),
                ),
            ).withColumn(
                "evidence_sha256",
                F.when(
                    F.col("bronze_status") == "BRONZE_MATCHED",
                    F.col("_evidence_sha256"),
                ),
            ).withColumn(
                "status",
                F.when(
                    F.col("bronze_status") == "BRONZE_MATCHED",
                    "PENDING_HUMAN_REVIEW",
                ).otherwise(
                    "SOURCE_REVIEW_REQUIRED"
                ),
            ).drop(
                "_bronze_status",
                "_dataset_id",
                "_source_record_id",
                "_evidence_sha256",
                "source_observations",
            )
        )

        stats = frame_stats(
            verified,
            key="record_id"
        )

        require(
            stats["rows"] == candidate_count,
            "Manual evidence coverage mismatch"
        )

        require(
            stats["unique"] == candidate_count,
            "Duplicate candidate evidence"
        )

        resolved.unpersist()

        status_counts = {}
        kind_counts = {}
        for row in verified.groupBy("bronze_status", "kind").count().collect():
            status = row["bronze_status"]
            kind = row["kind"]
            status_counts[status] = status_counts.get(status, 0) + row["count"]
            kind_counts[kind] = kind_counts.get(kind, 0) + row["count"]

        matched = status_counts.get("BRONZE_MATCHED", 0)

        print("[PASS] Manual evidence coverage")

        print("\n========== MANUAL BRONZE EVIDENCE ==========")

        for status, count in sorted(status_counts.items()):
            print(f"{status:35} {count:6}")

        print("Unique Bronze matches:", matched)
        print("Source review required:", candidate_count - matched)

        root = (
            "s3a://silver/"
            + plan["output_prefix"]
        )

        verified.write.format("delta").mode(
            "errorifexists"
        ).save(root + "/candidates")

        verified.select(
            "issue_id",
            "group_id",
            "rule_id",
            "record_id",
            "person_id",
            "kind",
            "status",
            "bronze_status",
        ).write.mode(
            "errorifexists"
        ).option(
            "maxRecordsPerFile", 500,
        ).partitionBy(
            "kind",
        ).json(root + "/serving")

        receipt = {
            "serving_rows": candidate_count,
            "selection_id": plan["selection_id"],
            "proposal_manifest_sha256":
                plan["proposal_manifest_sha256"],
            "candidate_count": candidate_count,
            "source_matched": matched,
            "review_required": candidate_count - matched,
            "reserved_measurements": reserved_count,
            "cdm_mutations": 0,
        }

        spark.createDataFrame(
            [receipt]
        ).coalesce(1).write.mode(
            "errorifexists"
        ).json(root + "/receipt")

        print("[PASS] Candidate artifact written")


        print("\n========== MANUAL CANDIDATES V4 ==========")

        for kind, count in sorted(kind_counts.items()):
            print(f"{kind:40} {count:6}")

        print("------------------------------------------")
        print("Eligible findings:       ", eligible_count)
        print("Reserved measurements:   ", reserved_count)
        print("Excluded reserved issues:", eligible_count - unreserved_count)
        print("Other excluded issues:   ", unreserved_count - valid_count)
        print("Overlapping findings:    ", valid_count - candidate_count)
        print("Manual candidates:       ", candidate_count)
        print("CDM mutations:           ", 0)
        print("RESULT: PASS")
        print("==========================================")

    finally:

        for df in reversed(cached):
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
