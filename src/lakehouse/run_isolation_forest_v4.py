"""Distributed Isolation Forest for verified DQ V4 runs."""

import argparse
import json
from datetime import date

from pyspark import StorageLevel
from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from pyspark.ml import Pipeline
from pyspark.ml.feature import (
    Imputer,
    VectorAssembler,
    StandardScaler,
)

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


CLINICAL_FEATURES = [
    "lvef",
    "bnp",
    "ntprobnp",
    "creatinine_umol_l",
    "potassium",
    "heart_rate",
    "systolic_bp",
    "diastolic_bp",
]

SEED = 20261207
NUM_TREES = 300
DEFAULT_TRAINING_PARTITIONS = 6


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--plan",
        default="/execution-plan.json",
    )

    parser.add_argument(
        "--contamination",
        type=float,
        default=0.05,
    )

    parser.add_argument(
        "--min-reference-rows",
        type=int,
        default=30,
    )

    parser.add_argument(
        "--current-end",
        default="2026-12-31",
    )

    parser.add_argument(
        "--training-partitions",
        type=int,
        default=DEFAULT_TRAINING_PARTITIONS,
    )

    args = parser.parse_args()

    if args.training_partitions < 1:
        raise ValueError("Invalid training partitions")

    if not 0 < args.contamination <= 0.5:
        raise ValueError("Invalid contamination")

    if args.min_reference_rows < 2:
        raise ValueError("Invalid minimum reference rows")

    current_end = date.fromisoformat(args.current_end)

    with open(args.plan) as file:
        contract = json.load(file)

    batch_id = contract["batch_id"]
    dq_run_id = contract["dq_run_id"]
    publication_sha256 = contract["publication_sha256"]

    root = "s3a://silver/" + contract["output_prefix"]

    spark = create_spark_session(
        "MedHarmoniQ-IsolationForest-V4",
        profile="dq",
    )

    cached = []

    def persist(df):
        df.persist(StorageLevel.MEMORY_AND_DISK)
        cached.append(df)
        return df

    try:
        spark.sparkContext.setLogLevel("WARN")

        spark.conf.set(
            "spark.sql.adaptive.enabled", "true"
        )

        spark.conf.set(
            "spark.sql.adaptive.coalescePartitions.enabled",
            "false",
        )

        # 1. Read verified patient-year snapshot

        source = (
            spark.read.format("delta")
            .option("versionAsOf", 0)
            .load(f"{root}/features/patient_year")
        )

        lineage = (
            F.col("batch_id").eqNullSafe(batch_id)
            & F.col("dq_run_id").eqNullSafe(dq_run_id)
            & F.col("publication_sha256").eqNullSafe(
                publication_sha256
            )
        )

        conditions = sorted(
            c for c in source.columns
            if c.startswith("condition_")
        )

        candidates = (
            CLINICAL_FEATURES
            + ["age_year"]
            + conditions
            + ["drug_exposure_count"]
        )

        keys = [
            "person_id",
            "measurement_year",
            "analysis_period",
        ]

        def stable_partition(df):
            return (
                df.repartition(
                    args.training_partitions,
                    *[F.col(c) for c in keys],
                )
                .sortWithinPartitions(*keys)
            )

        # Convert non-finite values to null for imputation.

        def clean(name):
            value = F.col(name).cast("double")

            return F.when(
                value.isNull()
                | F.isnan(value)
                | (F.abs(value) == float("inf")),
                F.lit(None).cast("double"),
            ).otherwise(value).alias(name)

        features = persist(
            source.select(
                *keys,
                *[clean(c) for c in candidates],
                lineage.alias("_lineage_valid"),
            )
        )

        # Validate every source row, count both periods and identify usable
        # reference features in one scan (before deterministic partitioning).
        ref = F.col("analysis_period") == "reference"
        cur = F.col("analysis_period") == "current"
        reference_stats = features.agg(
            F.count(F.when(~F.col("_lineage_valid"), 1)).alias("invalid_lineage"),
            F.count(F.when(ref, 1)).alias("rows"),
            F.count(F.when(cur, 1)).alias("current_rows"),
            *[F.count(F.when(ref, F.col(c))).alias(c) for c in candidates],
        ).first()

        if reference_stats["invalid_lineage"]:
            raise RuntimeError("Patient-year lineage mismatch")
        reference_n = reference_stats["rows"]
        current_n = reference_stats["current_rows"]

        reference = persist(stable_partition(
            features.filter(ref).drop("_lineage_valid")
        ))
        # Current rows are only scored, not used for model training.
        current = features.filter(cur).drop("_lineage_valid")

        if reference_n < args.min_reference_rows:
            raise RuntimeError("Insufficient reference rows")

        if current_n == 0:
            raise RuntimeError("No current rows")

        model_features = [
            c for c in candidates
            if reference_stats[c] > 0
        ]

        if len(model_features) < 2:
            raise RuntimeError("Insufficient usable features")

        # 3. Distributed MLlib preprocessing

        imputed = [
            f"_imputed_{i}"
            for i in range(len(model_features))
        ]

        imputer = Imputer(
            strategy="median",
            inputCols=model_features,
            outputCols=imputed,
            relativeError=0.001,
        )

        assembler = VectorAssembler(
            inputCols=imputed,
            outputCol="raw_features",
            handleInvalid="error",
        )

        scaler = StandardScaler(
            inputCol="raw_features",
            outputCol="features",
            withMean=True,
            withStd=True,
        )

        preprocessing = Pipeline(
            stages=[imputer, assembler, scaler]
        )

        preprocessing_model = preprocessing.fit(reference)

        train = persist(
            stable_partition(
                preprocessing_model.transform(reference)
                .select(*keys, "features")
            )
        )

        if train.count() != reference_n:
            raise RuntimeError("Training row count mismatch")

        if train.rdd.getNumPartitions() != args.training_partitions:
            raise RuntimeError("Training partition count mismatch")

        reference.unpersist()

        predict = (
            preprocessing_model.transform(current)
            .select(*keys, "features")
        )

        # 4. LinkedIn distributed Isolation Forest

        forest = (
            spark._jvm.com.linkedin.relevance
            .isolationforest.IsolationForest()
        )

        forest.setNumEstimators(NUM_TREES)
        forest.setMaxSamples(
            float(min(256, reference_n))
        )
        forest.setContamination(args.contamination)
        forest.setRandomSeed(SEED)

        forest.setFeaturesCol("features")
        forest.setPredictionCol("prediction")
        forest.setScoreCol("outlierScore")

        java_model = forest.fit(train._jdf)
        train.unpersist()

        predictions = DataFrame(
            java_model.transform(predict._jdf),
            spark,
        )

        # LinkedIn convention:
        # prediction 1 = anomaly, 0 = normal.
        # Preserve legacy labels: -1 = anomaly, 1 = normal.
        # Raw score: higher means more anomalous.

        scores = persist(
            predictions.select(
                *keys,
                F.when(
                    F.col("prediction") == 1.0, -1
                ).when(
                    F.col("prediction") == 0.0, 1
                ).alias("anomaly_label"),
                F.col("outlierScore")
                .cast("double")
                .alias("anomaly_score"),
            )
            .withColumn(
                "feature_columns",
                F.lit(",".join(model_features)),
            )
            .withColumn("batch_id", F.lit(batch_id))
            .withColumn("dq_run_id", F.lit(dq_run_id))
            .withColumn(
                "publication_sha256",
                F.lit(publication_sha256),
            )
        )

        # 5. Validate prediction results

        score = F.col("anomaly_score")

        invalid = (
            F.col("anomaly_label").isNull()
            | score.isNull()
            | F.isnan(score)
            | (F.abs(score) == float("inf"))
            | (score < 0)
            | (score > 1)
        )

        metrics = scores.agg(
            F.count("*").alias("scored"),
            F.sum(
                F.when(
                    F.col("anomaly_label") == -1, 1
                ).otherwise(0)
            ).alias("anomalies"),
            F.sum(
                F.when(invalid, 1).otherwise(0)
            ).alias("invalid"),
        ).first()

        features.unpersist()

        if metrics["scored"] != current_n:
            raise RuntimeError("Prediction count mismatch")

        if metrics["invalid"] != 0:
            raise RuntimeError("Invalid predictions")

        # 6. Normalize findings

        issues = (
            scores.filter(F.col("anomaly_label") == -1)
            .select(
                "batch_id",
                "dq_run_id",
                "publication_sha256",
                F.lit("ISOLATION_FOREST").alias("engine"),
                F.lit("IF_PATIENT_YEAR_FEATURES")
                .alias("rule_id"),
                F.lit("STATISTICAL").alias("category"),
                F.lit("MULTIVARIATE_ANOMALY")
                .alias("issue_type"),
                F.lit("REVIEW").alias("severity"),
                F.lit("PATIENT_YEAR").alias("scope"),
                F.lit("PATIENT_YEAR_FEATURES")
                .alias("table_name"),
                F.lit(None).cast("string")
                .alias("record_id"),
                "person_id",
                F.least(
                    F.make_date(
                        F.col("measurement_year"),
                        F.lit(12),
                        F.lit(31),
                    ),
                    F.lit(current_end),
                ).cast("timestamp").alias("event_timestamp"),
                F.to_json(
                    F.struct(
                        "anomaly_score",
                        "measurement_year",
                        F.array(*[
                            F.lit(c)
                            for c in model_features
                        ]).alias("features"),
                        F.lit("HIGHER_IS_MORE_ANOMALOUS")
                        .alias("score_direction"),
                    )
                ).alias("evidence_json"),
                F.current_timestamp().alias("detected_at"),
            )
        )

        # 7. Persist model artifacts and Delta outputs

        preprocessing_model.write().save(
            f"{root}/models/if_preprocessing"
        )

        java_model.write().save(
            f"{root}/models/isolation_forest"
        )

        scores.write.format("delta").mode(
            "errorifexists"
        ).save(f"{root}/if_scores")

        issues.write.format("delta").mode(
            "errorifexists"
        ).save(f"{root}/if_issues")

        summary = spark.createDataFrame([{
            "batch_id": batch_id,
            "dq_run_id": dq_run_id,
            "publication_sha256": publication_sha256,
            "reference_n": reference_n,
            "current_n": current_n,
            "scored_n": metrics["scored"],
            "anomaly_count": metrics["anomalies"],
            "feature_count": len(model_features),
            "feature_columns": ",".join(model_features),
            "num_trees": NUM_TREES,
            "max_samples": min(256, reference_n),
            "contamination": args.contamination,
            "random_seed": SEED,
            "training_partitions": args.training_partitions,
            "training_order": "PATIENT_YEAR_KEY_ASC",
            "adaptive_coalescing": False,
            "implementation": "LINKEDIN_IF_3.0.6",
            "score_direction": "HIGHER_IS_MORE_ANOMALOUS",
            "status": "COMPLETED",
        }])

        summary.write.format("delta").mode(
            "errorifexists"
        ).save(f"{root}/if_summary")

        print("MODEL FEATURES:", model_features)
        print("TRAINING PARTITIONS:", args.training_partitions)
        print("TRAINING ORDER: PATIENT_YEAR_KEY_ASC")
        print("REFERENCE ROWS:", reference_n)
        print("CURRENT ROWS:", current_n)
        print("SCORED ROWS:", metrics["scored"])
        print("ANOMALIES:", metrics["anomalies"])
        print("INVALID PREDICTIONS:", metrics["invalid"])
        print("DISTRIBUTED ISOLATION FOREST V4: SUCCESS")

    finally:
        for df in reversed(cached):
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
