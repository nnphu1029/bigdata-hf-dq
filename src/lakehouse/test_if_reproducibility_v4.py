"""Distributed Isolation Forest reproducibility test."""

import json
import time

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

with open("/execution-plan.json") as f:
    manifest = json.load(f)

spark = create_spark_session(
    "MedHarmoniQ-IF-Reproducibility",
    profile="dq",
)

PARTITIONS = 6
TOLERANCE = 1e-9

KEYS = [
    "person_id",
    "measurement_year",
    "analysis_period",
]

cached = []


def cache(df):
    df.persist(StorageLevel.MEMORY_AND_DISK)
    cached.append(df)
    df.count()
    return df


def read(name):
    artifact = manifest["artifacts"][name]

    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


def stable_partition(df):
    return (
        df.repartition(
            PARTITIONS,
            *[F.col(c) for c in KEYS],
        )
        .sortWithinPartitions(*KEYS)
    )


def clean(name):
    value = F.col(name).cast("double")

    return F.when(
        value.isNull()
        | F.isnan(value)
        | (F.abs(value) == float("inf")),
        F.lit(None).cast("double"),
    ).otherwise(value).alias(name)


try:
    spark.conf.set(
        "spark.sql.adaptive.coalescePartitions.enabled",
        "false",
    )

    summary = read("if_summary").first().asDict()

    model_features = summary[
        "feature_columns"
    ].split(",")

    source = cache(
        read("patient_year").select(
            *KEYS,
            *[clean(c) for c in model_features],
        )
    )

    if source.groupBy(*KEYS).count().filter(
        F.col("count") != 1
    ).limit(1).count():
        raise RuntimeError("Duplicate patient-year keys")

    def fit_and_score(data, name):
        started = time.perf_counter()

        print(f"\n========== TRAINING {name} ==========")

        reference = cache(
            stable_partition(
                data.filter(
                    F.col("analysis_period") == "reference"
                )
            )
        )

        current = cache(
            stable_partition(
                data.filter(
                    F.col("analysis_period") == "current"
                )
            )
        )

        reference_n = reference.count()
        current_n = current.count()

        assert reference_n == summary["reference_n"]
        assert current_n == summary["current_n"]

        imputed = [
            f"_imputed_{i}"
            for i in range(len(model_features))
        ]

        pipeline = Pipeline(stages=[
            Imputer(
                strategy="median",
                inputCols=model_features,
                outputCols=imputed,
                relativeError=0.001,
            ),
            VectorAssembler(
                inputCols=imputed,
                outputCol="raw_features",
                handleInvalid="error",
            ),
            StandardScaler(
                inputCol="raw_features",
                outputCol="features",
                withMean=True,
                withStd=True,
            ),
        ])

        preprocessing = pipeline.fit(reference)

        train = cache(
            stable_partition(
                preprocessing.transform(reference)
                .select(*KEYS, "features")
            )
        )

        predict = (
            preprocessing.transform(current)
            .select(*KEYS, "features")
        )

        forest = (
            spark._jvm.com.linkedin.relevance
            .isolationforest.IsolationForest()
        )

        forest.setNumEstimators(
            int(summary["num_trees"])
        )

        forest.setMaxSamples(
            float(summary["max_samples"])
        )

        forest.setContamination(
            float(summary["contamination"])
        )

        forest.setRandomSeed(
            int(summary["random_seed"])
        )

        forest.setFeaturesCol("features")
        forest.setPredictionCol("prediction")
        forest.setScoreCol("outlierScore")

        model = forest.fit(train._jdf)

        predictions = DataFrame(
            model.transform(predict._jdf),
            spark,
        )

        scores = cache(
            predictions.select(
                *KEYS,
                F.col("prediction").alias("label"),
                F.col("outlierScore").alias("score"),
            )
        )

        score = F.col("score")

        invalid = (
            F.col("label").isNull()
            | ~F.col("label").isin(0.0, 1.0)
            | score.isNull()
            | F.isnan(score)
            | (F.abs(score) == float("inf"))
            | (score < 0)
            | (score > 1)
        )

        assert scores.filter(invalid).count() == 0
        assert scores.count() == current_n
        assert scores.select(*KEYS).distinct().count() == current_n

        anomalies = scores.filter(
            F.col("label") == 1.0
        ).count()

        print("REFERENCE ROWS:", reference_n)
        print("CURRENT ROWS:", current_n)
        print("TRAINING PARTITIONS:", train.rdd.getNumPartitions())
        print("ANOMALIES:", anomalies)
        print(
            "ELAPSED SECONDS:",
            round(time.perf_counter() - started, 3),
        )

        reference.unpersist()
        current.unpersist()
        train.unpersist()

        return scores

    first = fit_and_score(source, "A")

    second = fit_and_score(
        source.repartition(11)
        .sortWithinPartitions(
            F.col("person_id").desc(),
            F.col("measurement_year").desc(),
        ),
        "B",
    )

    print("\n========== REPRODUCIBILITY COMPARISON ==========")

    assert first.select(*KEYS).join(
        second.select(*KEYS),
        KEYS,
        "left_anti",
    ).count() == 0

    assert second.select(*KEYS).join(
        first.select(*KEYS),
        KEYS,
        "left_anti",
    ).count() == 0

    joined = (
        first.select(
            *KEYS,
            F.col("label").alias("label_a"),
            F.col("score").alias("score_a"),
        )
        .join(
            second.select(
                *KEYS,
                F.col("label").alias("label_b"),
                F.col("score").alias("score_b"),
            ),
            KEYS,
        )
    )

    diff = F.abs(
        F.col("score_a") - F.col("score_b")
    )

    result = joined.agg(
        F.count("*").alias("compared_rows"),

        F.sum(
            F.when(
                F.col("label_a") != F.col("label_b"),
                1,
            ).otherwise(0)
        ).alias("changed_labels"),

        F.max(diff).alias("max_score_diff"),

        F.avg(diff).alias("mean_score_diff"),

        F.corr(
            "score_a", "score_b"
        ).alias("score_correlation"),

        F.sum(
            F.when(
                (F.col("label_a") == 1.0)
                & (F.col("label_b") == 1.0),
                1,
            ).otherwise(0)
        ).alias("anomaly_intersection"),

        F.sum(
            F.when(
                (F.col("label_a") == 1.0)
                | (F.col("label_b") == 1.0),
                1,
            ).otherwise(0)
        ).alias("anomaly_union"),
    ).first().asDict()

    result["label_agreement_pct"] = (
        100.0
        * (result["compared_rows"] - result["changed_labels"])
        / result["compared_rows"]
    )

    result["anomaly_jaccard"] = (
        result["anomaly_intersection"]
        / result["anomaly_union"]
        if result["anomaly_union"] else 1.0
    )

    print(json.dumps(result, indent=2))

    passed = (
        result["compared_rows"] == summary["current_n"]
        and result["changed_labels"] == 0
        and result["max_score_diff"] <= TOLERANCE
    )

    print(
        "TRAINING REPRODUCIBILITY:",
        "PASS" if passed else "FAIL",
    )

    if not passed:
        raise AssertionError(
            "Training reproducibility criteria not met"
        )

finally:
    for df in reversed(cached):
        df.unpersist()

    finish_spark_session(spark)
