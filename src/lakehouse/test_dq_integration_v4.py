"""Read-only integration tests for published DQ V4 runs."""

import json
from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.ml import PipelineModel
from pyspark import StorageLevel

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


with open("/execution-plan.json") as f:
    manifest = json.load(f)

spark = create_spark_session(
    "MedHarmoniQ-DQ-Integration-Tests",
    profile="dq",
)

checks = []
cached = []


def check(name, condition):
    if not condition:
        raise AssertionError(name)

    checks.append(name)
    print(f"PASS: {name}")


def read(name):
    artifact = manifest["artifacts"][name]

    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


def cache(df):
    df.persist(StorageLevel.MEMORY_AND_DISK)
    cached.append(df)
    return df


def total(df, column):
    return df.agg(
        F.coalesce(F.sum(column), F.lit(0))
    ).first()[0]


KEYS = [
    "person_id",
    "measurement_year",
    "analysis_period",
]


try:
    print("\n========== PUBLICATION INTEGRITY ==========")

    check(
        "Published status",
        manifest["status"] == "PUBLISHED",
    )

    check(
        "Artifact completeness",
        len(manifest["artifacts"]) == 16,
    )

    check(
        "Model completeness",
        len(manifest["models"]) == 2,
    )

    check(
        "Publication validation",
        manifest["validation_checks"] == 37,
    )

    frames = {}

    for name, artifact in manifest["artifacts"].items():
        df = read(name)

        valid = F.lit(True)

        for col in (
            "batch_id",
            "dq_run_id",
            "publication_sha256",
        ):
            valid = valid & F.col(col).eqNullSafe(
                F.lit(manifest[col])
            )

        stats = df.agg(
            F.count("*").alias("rows"),
            F.count(
                F.when(~valid, 1)
            ).alias("invalid"),
        ).first()

        check(
            f"{name}: published count and lineage",
            stats["rows"] == artifact["rows"]
            and stats["invalid"] == 0,
        )

        frames[name] = df

    print("\n========== DETECTOR INTEGRITY ==========")

    rule_summary = frames["rule_summary"]

    check(
        "Rule coverage",
        rule_summary.select(
            "rule_id"
        ).distinct().count() == 33,
    )

    check(
        "Rule findings consistency",
        total(rule_summary, "issue_count")
        == manifest["detector_counts"]["SPARK_SQL"],
    )

    check(
        "IQR findings consistency",
        total(
            frames["iqr_summary"],
            "outlier_count",
        ) == manifest["detector_counts"]["IQR"],
    )

    psi = frames["psi_summary"]

    check(
        "PSI finite and nonnegative",
        psi.filter(
            F.col("psi").isNull()
            | F.isnan("psi")
            | (F.abs(F.col("psi")) == float("inf"))
            | (F.col("psi") < 0)
        ).count() == 0,
    )

    check(
        "PSI threshold consistency",
        psi.filter(
            F.col("psi") >= 0.10
        ).count() == manifest["detector_counts"]["PSI"],
    )

    print("\n========== CONSOLIDATION AND METRICS ==========")

    issues = cache(frames["issues_detail"])

    issue_count = manifest["summary"]["total_issues"]

    check(
        "Unique issue IDs",
        issues.select(
            "issue_id"
        ).distinct().count() == issue_count,
    )

    check(
        "Issue group consistency",
        total(
            frames["issue_groups"],
            "issue_count",
        ) == issue_count,
    )

    detector_counts = {
        row["engine"]: row["count"]
        for row in issues.groupBy(
            "engine"
        ).count().collect()
    }

    check(
        "Detector consolidation",
        detector_counts == {
            k: v
            for k, v in manifest["detector_counts"].items()
            if v > 0
        },
    )

    summary = frames["dq_summary"].first().asDict()

    check(
        "Patient count consistency",
        summary["clean_people"]
        + summary["affected_people"]
        == summary["total_people"],
    )

    expected_score = (
        round(
            100.0 * summary["clean_people"]
            / summary["total_people"],
            2,
        )
        if summary["total_people"] else 0.0
    )

    check(
        "DQ score consistency",
        abs(
            summary["dq_score_pct"] - expected_score
        ) <= 1e-9,
    )

    check(
        "Record count consistency",
        total(
            frames["table_metrics"],
            "total_records",
        ) == summary["total_records"],
    )

    check(
        "Affected record consistency",
        total(
            frames["table_metrics"],
            "affected_records",
        ) == summary["affected_records"],
    )

    print("\n========== FEATURE ENGINEERING ==========")

    patient_year = cache(frames["patient_year"])

    check(
        "Unique patient-year keys",
        patient_year.groupBy(*KEYS)
        .count()
        .filter(F.col("count") != 1)
        .count() == 0,
    )

    if_summary = frames["if_summary"].first().asDict()

    model_features = if_summary[
        "feature_columns"
    ].split(",")

    check(
        "Feature schema",
        set(model_features) <= set(patient_year.columns)
        and len(model_features)
        == if_summary["feature_count"],
    )

    current = patient_year.filter(
        F.col("analysis_period") == "current"
    )

    check(
        "Current feature coverage",
        current.count() == if_summary["current_n"],
    )

    print("\n========== MODEL RELOAD ==========")

    preprocessing = PipelineModel.load(
        manifest["models"]["if_preprocessing"]["path"]
    )

    check(
        "Preprocessing model reload",
        len(preprocessing.stages) == 3,
    )

    check(
        "Preprocessing feature order",
        list(
            preprocessing.stages[0].getInputCols()
        ) == model_features,
    )

    def clean(name):
        value = F.col(name).cast("double")

        return F.when(
            value.isNull()
            | F.isnan(value)
            | (F.abs(value) == float("inf")),
            F.lit(None).cast("double"),
        ).otherwise(value).alias(name)

    features = current.select(
        *KEYS,
        *[clean(c) for c in model_features],
    )

    prepared = preprocessing.transform(
        features
    ).select(*KEYS, "features")

    java_model = (
        spark._jvm.com.linkedin.relevance
        .isolationforest.IsolationForestModel
        .load(
            manifest["models"]["isolation_forest"]["path"]
        )
    )

    check(
        "Isolation Forest model reload",
        java_model is not None,
    )

    predictions = DataFrame(
        java_model.transform(prepared._jdf),
        spark,
    )

    rescored = cache(
        predictions.select(
            *KEYS,
            F.when(
                F.col("prediction") == 1.0, -1
            ).when(
                F.col("prediction") == 0.0, 1
            ).alias("new_label"),
            F.col("outlierScore")
            .cast("double")
            .alias("new_score"),
        )
    )

    original = cache(
        frames["if_scores"].select(
            *KEYS,
            F.col("anomaly_label").alias("old_label"),
            F.col("anomaly_score").alias("old_score"),
        )
    )

    check(
        "Re-scoring coverage",
        rescored.count()
        == original.count()
        == if_summary["current_n"],
    )

    check(
        "Unique prediction keys",
        rescored.select(*KEYS).distinct().count()
        == original.select(*KEYS).distinct().count()
        == if_summary["current_n"],
    )

    check(
        "Prediction key equivalence",
        rescored.select(*KEYS)
        .join(
            original.select(*KEYS),
            KEYS,
            "left_anti",
        ).count() == 0
        and original.select(*KEYS)
        .join(
            rescored.select(*KEYS),
            KEYS,
            "left_anti",
        ).count() == 0,
    )

    joined = original.join(rescored, KEYS)

    diff = F.abs(
        F.col("old_score") - F.col("new_score")
    )

    invalid = (
        F.col("new_label").isNull()
        | F.col("new_score").isNull()
        | F.isnan("new_score")
        | (F.abs(F.col("new_score")) == float("inf"))
        | (F.col("new_score") < 0)
        | (F.col("new_score") > 1)
    )

    comparison = joined.agg(
        F.count("*").alias("compared"),
        F.count(
            F.when(
                ~F.col("old_label").eqNullSafe(
                    F.col("new_label")
                ), 1
            )
        ).alias("changed_labels"),
        F.count(
            F.when(invalid, 1)
        ).alias("invalid"),
        F.max(diff).alias("max_score_diff"),
        F.avg(diff).alias("mean_score_diff"),
    ).first().asDict()

    print(json.dumps(comparison, indent=2))

    check(
        "Valid re-scoring results",
        comparison["invalid"] == 0,
    )

    check(
        "Prediction label equivalence",
        comparison["changed_labels"] == 0,
    )

    check(
        "Prediction score equivalence",
        comparison["max_score_diff"] <= 1e-9,
    )

    check(
        "Anomaly count equivalence",
        rescored.filter(
            F.col("new_label") == -1
        ).count() == if_summary["anomaly_count"],
    )

    print("\n========== INTEGRATION TEST SUMMARY ==========")
    print("CHECKS PASSED:", len(checks))
    print("DQ INTEGRATION AND MODEL RELOAD: SUCCESS")

finally:
    for df in reversed(cached):
        df.unpersist()

    finish_spark_session(spark)
