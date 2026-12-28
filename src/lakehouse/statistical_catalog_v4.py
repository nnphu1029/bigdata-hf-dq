"""Read-only statistical verification candidate discovery."""

import json

from pyspark import StorageLevel
from pyspark.sql import functions as F

from source_verification_v4 import (
    open_delta,
    resolve_lineage,
)

from bronze_evidence_v4 import lookup_bronze

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():

    with open(
        "/execution-plan.json",
        encoding="utf-8",
    ) as handle:
        plan = json.load(handle)

    contract = plan["correction"]

    spark = create_spark_session(
        "MedHarmoniQ-StatisticalCatalog-V4",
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
            contract["dq_artifacts"]["issues_detail"],
        )

        common = (
            (F.col("severity") == "REVIEW")
            & (F.col("category") == "STATISTICAL")
            & F.col("person_id").isNotNull()
        )

        iqr = persist(
            issues.filter(
                common
                & (F.col("engine") == "IQR")
                & F.col("rule_id").startswith("IQR_")
                & (F.col("scope") == "RECORD")
                & (
                    F.col("issue_type")
                    == "UNIVARIATE_OUTLIER"
                )
                & (F.col("table_name") == "MEASUREMENT")
                & F.col("record_id").isNotNull()
            )
        )

        isolation_forest = persist(
            issues.filter(
                common
                & (F.col("engine") == "ISOLATION_FOREST")
                & (
                    F.col("rule_id")
                    == "IF_PATIENT_YEAR_FEATURES"
                )
                & (F.col("scope") == "PATIENT_YEAR")
                & (
                    F.col("table_name")
                    == "PATIENT_YEAR_FEATURES"
                )
                & (
                    F.col("issue_type")
                    == "MULTIVARIATE_ANOMALY"
                )
            )
        )

        selected = persist(
            iqr.unionByName(isolation_forest)
        )

        total = selected.count()

        require(
            selected.select("issue_id")
            .distinct().count() == total,
            "Duplicate statistical findings",
        )

        require(
            selected.filter(
                F.col("evidence_json").isNull()
                | F.trim("evidence_json").isin("", "{}", "null")
            ).count() == 0,
            "Statistical evidence missing",
        )

        people = open_delta(
            spark,
            contract["silver_artifacts"]["person"],
        ).select("person_id")

        require(
            selected.join(
                people,
                "person_id",
                "left_anti",
            ).count() == 0,
            "Statistical finding person not found",
        )

        print("[PASS] Statistical eligibility policy")
        print("[PASS] Finding identity and evidence")

        # IQR: verify the original measurement source.

        resolved = persist(
            resolve_lineage(
                spark,
                contract,
            ).join(
                iqr.select("issue_id"),
                "issue_id",
                "left_semi",
            )
        )

        iqr_source = lookup_bronze(
            spark,
            resolved,
            plan["mapping_plan"],
        ).groupBy("issue_id").agg(
            F.count("*").alias("_observations"),
            F.first("bronze_status")
            .alias("_bronze_status"),
            F.first(
                F.sha2("source_values_json", 256)
            ).alias("_source_sha256"),
        )

        iqr_catalog = iqr.join(
            iqr_source,
            "issue_id",
            "left",
        ).withColumn(
            "context_status",
            F.when(
                (F.col("_observations") == 1)
                & (F.col("_bronze_status") == "BRONZE_MATCHED")
                & F.col("_source_sha256").isNotNull(),
                "IQR_BRONZE_MATCHED",
            ).otherwise("SOURCE_REVIEW_REQUIRED"),
        ).withColumn(
            "source_evidence_sha256",
            F.when(
                F.col("context_status")
                == "IQR_BRONZE_MATCHED",
                F.col("_source_sha256"),
            ),
        ).drop(
            "_observations",
            "_bronze_status",
            "_source_sha256",
        )

        print("[PASS] IQR source context")

        # Isolation Forest: verify patient-year
        # features and the published anomaly score.

        features = open_delta(
            spark,
            contract["dq_artifacts"]["patient_year"],
        ).groupBy(
            "person_id",
            "measurement_year",
        ).agg(
            F.count("*").alias("_feature_count")
        )

        scores = open_delta(
            spark,
            contract["dq_artifacts"]["if_scores"],
        ).groupBy(
            "person_id",
            "measurement_year",
        ).agg(
            F.count("*").alias("_score_count"),

            F.first("anomaly_score")
            .alias("_stored_score"),

            F.first("anomaly_label")
            .alias("_stored_label"),
        )

        if_catalog = isolation_forest.withColumn(
            "measurement_year",
            F.get_json_object(
                "evidence_json",
                "$.measurement_year",
            ).cast("int"),
        ).withColumn(
            "_evidence_score",
            F.get_json_object(
                "evidence_json",
                "$.anomaly_score",
            ).cast("double"),
        ).join(
            features,
            ["person_id", "measurement_year"],
            "left",
        ).join(
            scores,
            ["person_id", "measurement_year"],
            "left",
        ).withColumn(
            "context_status",
            F.when(
                (F.col("_feature_count") == 1)
                & (F.col("_score_count") == 1)
                & (F.col("_stored_label") == -1)
                & (
                    F.col("_stored_score")
                    == F.col("_evidence_score")
                ),
                "IF_FEATURE_SCORE_MATCHED",
            ).otherwise("FEATURE_REVIEW_REQUIRED"),
        ).withColumn(
            "source_evidence_sha256",
            F.lit(None).cast("string"),
        ).drop(
            "_feature_count",
            "_score_count",
            "_stored_score",
            "_stored_label",
            "_evidence_score",
            "measurement_year",
        )

        print("[PASS] Isolation Forest feature context")

        catalog = persist(
            iqr_catalog.unionByName(
                if_catalog
            ).withColumn(
                "evidence_sha256",
                F.sha2("evidence_json", 256),
            ).withColumn(
                "review_status",
                F.lit("UNREVIEWED"),
            ).select(
                "issue_id",
                "group_id",
                "engine",
                "rule_id",
                "table_name",
                "scope",
                "person_id",
                "record_id",
                "event_timestamp",
                "evidence_sha256",
                "source_evidence_sha256",
                "context_status",
                "review_status",
            )
        )

        require(
            catalog.count() == total,
            "Catalog coverage mismatch",
        )

        require(
            catalog.select("issue_id")
            .distinct().count() == total,
            "Catalog uniqueness mismatch",
        )

        psi_count = issues.filter(
            F.col("engine") == "PSI"
        ).count()

        print("\n========== STATISTICAL REVIEW V4 ==========")

        for row in (
            catalog.groupBy(
                "engine",
                "context_status",
            ).count().orderBy(
                "engine",
                "context_status",
            ).collect()
        ):
            print(
                f"{row['engine']:22} "
                f"{row['context_status']:30} "
                f"{row['count']:6}"
            )

        print("-------------------------------------------")
        print("IQR findings:          ", iqr.count())
        print("IF findings:           ", isolation_forest.count())
        print("PSI findings excluded: ", psi_count)
        print("Reviewable findings:   ", total)
        print("Verified valid:         0")
        print("CDM mutations:          0")
        if plan.get("statistical_output_prefix"):

            root = (
                "s3a://silver/"
                + plan["statistical_output_prefix"]
            )

            catalog.write.format("delta").mode(
                "errorifexists"
            ).save(root + "/catalog")

            catalog.withColumn(
                "shard",
                F.substring("issue_id", 1, 1),
            ).repartition(
                16, "shard"
            ).write.mode(
                "errorifexists"
            ).partitionBy(
                "shard"
            ).json(root + "/index")

            receipt = {
                "catalog_id": plan["catalog_id"],
                "dq_manifest_sha256":
                    contract["dq_manifest_sha256"],
                "iqr_findings": iqr.count(),
                "if_findings": isolation_forest.count(),
                "psi_excluded": psi_count,
                "reviewable_findings": total,
                "verified_valid": 0,
                "cdm_mutations": 0,
            }

            spark.createDataFrame(
                [receipt]
            ).coalesce(1).write.mode(
                "errorifexists"
            ).json(root + "/receipt")

            print("[PASS] Statistical catalog artifacts")

        print("RESULT: PASS")
        print("===========================================")

    finally:

        for df in reversed(cached):
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
