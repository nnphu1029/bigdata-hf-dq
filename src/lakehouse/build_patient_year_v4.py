"""Distributed patient-year feature engineering V4."""

import argparse
import json
from datetime import date

from pyspark import StorageLevel
import dq_feature_cache_v4 as feature_cache
from row_rule_groups import shuffle_partitions
from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

parser = argparse.ArgumentParser()
parser.add_argument("--plan", default="/execution-plan.json")
parser.add_argument("--reference-start", default="2024-01-01")
parser.add_argument("--reference-end", default="2025-12-31")
parser.add_argument("--current-start", default="2026-01-01")
parser.add_argument("--current-end", default="2026-12-31")
args = parser.parse_args()

with open(args.plan, encoding="utf-8") as f:
    contract = json.load(f)

batch_id = contract["batch_id"]
dq_run_id = contract["dq_run_id"]
publication_sha256 = contract["publication_sha256"]

output_path = "s3a://silver/" + contract["output_prefix"]
features_uri = f"{output_path}/features"

spark = create_spark_session(
    "MedHarmoniQ-PatientYear-V4",
    profile="dq",
)

try:
    spark.sparkContext.setLogLevel("WARN")

    spark.conf.set("spark.sql.adaptive.enabled", "true")
    spark.conf.set(
        "spark.sql.adaptive.coalescePartitions.enabled", "true"
    )
    spark.conf.set(
        "spark.sql.adaptive.skewJoin.enabled", "true"
    )

    spark.conf.set("spark.sql.shuffle.partitions", str(shuffle_partitions(
        sum(contract["tables"].values()), spark.sparkContext.defaultParallelism
    )))

    REFERENCE_START = args.reference_start
    REFERENCE_END = args.reference_end
    CURRENT_START = args.current_start
    CURRENT_END = args.current_end

    periods = [
        date.fromisoformat(value)
        for value in (
            REFERENCE_START,
            REFERENCE_END,
            CURRENT_START,
            CURRENT_END,
        )
    ]

    if not periods[0] <= periods[1] < periods[2] <= periods[3]:
        raise ValueError("Invalid or overlapping analysis periods")

    feature_path = f"{features_uri}"

    keys = [
        "person_id",
        "measurement_year",
        "analysis_period"
    ]

    feature_names = [
        "lvef",
        "bnp",
        "ntprobnp",
        "creatinine_umol_l",
        "potassium",
        "heart_rate",
        "systolic_bp",
        "diastolic_bp"
    ]


    def comparison_period(date_col):

        return (
            F.when(
                F.col(date_col).between(
                    REFERENCE_START,
                    REFERENCE_END
                ),
                F.lit("reference")
            )
            .when(
                F.col(date_col).between(
                    CURRENT_START,
                    CURRENT_END
                ),
                F.lit("current")
            )
        )


    # 1. Load verified datasets
    def read_silver(name, columns):
        artifact = contract["artifacts"][name]

        return (
            spark.read.format("delta")
            .option("versionAsOf", artifact["version"])
            .load(artifact["path"])
            .select(*columns)
        )

    measurement = feature_cache.open_analysis(
        spark, f"{feature_path}/measurement_analysis"
    )
    if not feature_cache.retained():
        measurement = measurement.persist(StorageLevel.MEMORY_AND_DISK)
    analysis_snapshot = measurement

    valid_lineage = (
        F.col("batch_id").eqNullSafe(F.lit(batch_id))
        & F.col("dq_run_id").eqNullSafe(F.lit(dq_run_id))
        & F.col("publication_sha256").eqNullSafe(
            F.lit(publication_sha256)
        )
    )

    expected_period = F.coalesce(
        comparison_period("measurement_date"),
        F.lit("outside"),
    )

    if measurement.filter(
        ~valid_lineage
        | ~F.col("analysis_period").eqNullSafe(expected_period)
    ).limit(1).count():
        raise RuntimeError(
            "Measurement lineage or analysis period mismatch"
        )

    measurement = measurement.select(
        "person_id",
        "measurement_year",
        "analysis_period",
        "analysis_eligible",
        "enable_model",
        "feature_name",
        "canonical_value",
    )

    person = read_silver(
        "person",
        ["person_id", "year_of_birth", "gender_concept_id"],
    )

    condition = read_silver(
        "condition_occurrence",
        ["person_id", "condition_concept_id", "condition_start_date"],
    )

    drug = read_silver(
        "drug_exposure",
        ["person_id", "drug_exposure_start_date"],
    )


    # 2. Aggregate measurement features by patient-year
    eligible = (
        measurement
        .filter(
            F.col("analysis_eligible")
            & F.col("enable_model")
            & F.col("analysis_period").isin(
                "reference", "current"
            )
        )
    )

    features = (
        eligible
        .groupBy(*keys)
        .agg(*[
            F.expr(
                f"percentile(CASE WHEN feature_name = '{name}' "
                "THEN canonical_value END, 0.5)"
            ).alias(name)
            for name in feature_names
        ])
    )


    # 3. Join demographic features
    features = (
        features.join(
            person.select(
                "person_id",
                "year_of_birth",
                "gender_concept_id"
            ),
            "person_id",
            "left"
        )
        .withColumn(
            "age_year",
            F.col("measurement_year")
            - F.col("year_of_birth")
        )
    )


    # 4. Time-aware condition features
    positive_conditions = condition.filter(
        F.col("condition_concept_id") > 0
    ).persist(StorageLevel.MEMORY_AND_DISK)

    # Only collect the small dictionary of concept identifiers.
    concept_rows = (
        positive_conditions
        .select("condition_concept_id")
        .distinct()
        .limit(101)
        .collect()
    )

    if len(concept_rows) > 100:
        raise RuntimeError(
            "Too many condition concepts for prototype pivot"
        )

    concept_ids = sorted([
        row["condition_concept_id"]
        for row in concept_rows
    ])

    condition_features = []

    if concept_ids:

        first_recorded = (
            positive_conditions
            .groupBy("person_id")
            .pivot(
                "condition_concept_id",
                concept_ids
            )
            .agg(
                F.min("condition_start_date")
            )
        )

        features = features.join(
            first_recorded,
            "person_id",
            "left"
        )

        year_end = F.make_date(
            F.col("measurement_year"),
            F.lit(12),
            F.lit(31)
        )

        period_end = (
            F.when(
                F.col("analysis_period") == "reference",
                F.to_date(F.lit(REFERENCE_END))
            )
            .otherwise(
                F.to_date(F.lit(CURRENT_END))
            )
        )

        cutoff = F.least(
            year_end,
            period_end
        )

        concept_columns = {
            str(concept_id) for concept_id in concept_ids
        }

        expressions = []

        for concept_id in concept_ids:
            source_col = str(concept_id)
            feature_col = f"condition_{concept_id}"

            expressions.append(
                F.when(
                    F.col(source_col).isNotNull()
                    & (F.col(source_col) <= cutoff),
                    F.lit(1),
                ).otherwise(F.lit(0)).alias(feature_col)
            )

            condition_features.append(feature_col)

        features = features.select(
            *[
                F.col(c)
                for c in features.columns
                if c not in concept_columns
            ],
            *expressions,
        )


    # 5. Aggregate drug exposure count
    annual_drugs = (
        drug.withColumn(
            "measurement_year",
            F.year("drug_exposure_start_date")
        )
        .withColumn(
            "analysis_period",
            comparison_period("drug_exposure_start_date")
        )
        .filter(
            F.col("analysis_period").isNotNull()
        )
        .groupBy(*keys)
        .agg(
            F.count("*").alias("drug_exposure_count")
        )
    )


    # 6. Assemble final feature dataset
    features = (
        features.join(
            annual_drugs,
            keys,
            "left"
        )
        .fillna(
            0,
            subset=["drug_exposure_count"]
        )
        .withColumn(
            "batch_id",
            F.lit(batch_id)
        )
        .withColumn("dq_run_id", F.lit(dq_run_id))
        .withColumn(
            "publication_sha256",
            F.lit(publication_sha256)
        )
    )



    # 7. Validate and publish patient-year features
    features = features.persist(StorageLevel.MEMORY_AND_DISK)

    metrics = (
        features.groupBy(*keys)
        .count()
        .agg(
            F.sum("count").alias("records"),
            F.sum(
                F.when(F.col("count") > 1, 1).otherwise(0)
            ).alias("duplicates"),
        )
        .first()
    )

    if not metrics.records:
        raise RuntimeError("Empty patient-year feature dataset")

    if metrics.duplicates:
        raise RuntimeError("Duplicate patient-year keys")

    patient_year_path = f"{feature_path}/patient_year"

    features.write.format("delta").mode("errorifexists").save(
        patient_year_path
    )

    model_features = (
        feature_names
        + ["age_year"]
        + condition_features
        + ["drug_exposure_count"]
    )

    print("MODEL FEATURES:", model_features)
    print("TOTAL MODEL FEATURES:", len(model_features))
    print("PATIENT-YEAR RECORDS:", metrics.records)
    print("DUPLICATE FEATURE KEYS:", metrics.duplicates)
    print("PATIENT-YEAR FEATURE PREPARATION: SUCCESS")

finally:
    for name in ("features", "positive_conditions"):
        frame = locals().get(name)
        if frame is not None:
            frame.unpersist()

    if "analysis_snapshot" in locals() and not feature_cache.retained():
        analysis_snapshot.unpersist()
    feature_cache.release()
    finish_spark_session(spark)
