"""Compare Isolation Forest across independent DQ runs."""

import json

from pyspark.sql import functions as F
from spark_session import (
    create_spark_session,
    finish_spark_session,
)

with open("/execution-plan.json") as f:
    plan = json.load(f)

a = plan["run_a"]
b = plan["run_b"]

spark = create_spark_session(
    "MedHarmoniQ-IF-CrossRun",
    profile="dq",
)

KEYS = [
    "person_id",
    "measurement_year",
    "analysis_period",
]


def read(manifest, name):
    artifact = manifest["artifacts"][name]

    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


def compare_exact(left, right, columns):
    left = left.select(*columns)
    right = right.select(*columns)

    return (
        left.exceptAll(right).limit(1).count() == 0
        and right.exceptAll(left).limit(1).count() == 0
    )


try:
    assert a["publication_sha256"] == b["publication_sha256"]
    assert a["dq_run_id"] != b["dq_run_id"]

    print("\n========== PUBLICATION COMPARISON ==========")

    for name, manifest in (("A", a), ("B", b)):
        print("RUN:", name)
        print("DQ_RUN_ID:", manifest["dq_run_id"])
        print("DETECTORS:", manifest["detector_counts"])
        print("TOTAL ISSUES:", manifest["summary"]["total_issues"])
        print("DQ SCORE:", manifest["summary"]["dq_score_pct"])

    print("\n========== FEATURE COMPARISON ==========")

    features_a = read(a, "patient_year")
    features_b = read(b, "patient_year")

    columns = [
        c for c in features_a.columns
        if c != "dq_run_id"
    ]

    features_equal = compare_exact(
        features_a,
        features_b,
        columns,
    )

    print("PATIENT-YEAR EQUIVALENCE:", features_equal)

    summary_a = read(a, "if_summary").first().asDict()
    summary_b = read(b, "if_summary").first().asDict()

    params = [
        "feature_columns",
        "reference_n",
        "current_n",
        "num_trees",
        "max_samples",
        "contamination",
        "random_seed",
        "training_partitions",
        "training_order",
        "adaptive_coalescing",
    ]

    parameters_equal = all(
        summary_a[k] == summary_b[k]
        for k in params
    )

    print("TRAINING PARAMETERS EQUIVALENCE:", parameters_equal)

    print("\n========== PREDICTION COMPARISON ==========")

    scores_a = read(a, "if_scores").select(
        *KEYS,
        F.col("anomaly_label").alias("label_a"),
        F.col("anomaly_score").alias("score_a"),
    )

    scores_b = read(b, "if_scores").select(
        *KEYS,
        F.col("anomaly_label").alias("label_b"),
        F.col("anomaly_score").alias("score_b"),
    )

    count_a = scores_a.count()
    count_b = scores_b.count()

    assert scores_a.select(*KEYS).distinct().count() == count_a
    assert scores_b.select(*KEYS).distinct().count() == count_b

    joined = scores_a.join(
        scores_b,
        KEYS,
        "full_outer",
    )

    diff = F.abs(
        F.col("score_a") - F.col("score_b")
    )

    result = joined.agg(
        F.count("*").alias("compared_rows"),

        F.count(
            F.when(
                F.col("label_a").isNull()
                | F.col("label_b").isNull(),
                1,
            )
        ).alias("missing_predictions"),

        F.count(
            F.when(
                ~F.col("label_a").eqNullSafe(
                    F.col("label_b")
                ),
                1,
            )
        ).alias("changed_labels"),

        F.count(
            F.when(
                F.col("score_a").isNull()
                | F.col("score_b").isNull()
                | F.isnan("score_a")
                | F.isnan("score_b")
                | (F.abs(F.col("score_a")) == float("inf"))
                | (F.abs(F.col("score_b")) == float("inf")),
                1,
            )
        ).alias("invalid_scores"),

        F.max(diff).alias("max_score_diff"),

        F.avg(diff).alias("mean_score_diff"),

        F.corr(
            "score_a", "score_b"
        ).alias("score_correlation"),

        F.count(
            F.when(
                (F.col("label_a") == -1)
                & (F.col("label_b") == -1),
                1,
            )
        ).alias("anomaly_intersection"),

        F.count(
            F.when(
                (F.col("label_a") == -1)
                | (F.col("label_b") == -1),
                1,
            )
        ).alias("anomaly_union"),

    ).first().asDict()

    result["anomaly_jaccard"] = (
        result["anomaly_intersection"]
        / result["anomaly_union"]
        if result["anomaly_union"] else 1.0
    )

    result["label_agreement_pct"] = (
        100.0
        * (
            result["compared_rows"]
            - result["changed_labels"]
        )
        / result["compared_rows"]
    )

    print(json.dumps(result, indent=2))

    detectors_equal = (
        a["detector_counts"] == b["detector_counts"]
    )

    dq_score_equal = (
        a["summary"]["dq_score_pct"]
        == b["summary"]["dq_score_pct"]
    )

    print("DETECTOR COUNTS EQUIVALENCE:", detectors_equal)
    print("DQ SCORE EQUIVALENCE:", dq_score_equal)

    passed = (
        features_equal
        and parameters_equal
        and count_a == count_b == summary_a["current_n"]
        and result["missing_predictions"] == 0
        and result["invalid_scores"] == 0
        and result["changed_labels"] == 0
        and result["max_score_diff"] <= 1e-9
        and detectors_equal
        and dq_score_equal
    )

    print(
        "CROSS-RUN REPRODUCIBILITY:",
        "PASS" if passed else "FAIL",
    )

    if not passed:
        raise AssertionError(
            "Cross-run reproducibility mismatch"
        )

finally:
    finish_spark_session(spark)
