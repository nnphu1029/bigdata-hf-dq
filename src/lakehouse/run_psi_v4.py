"""Distributed PSI detection for DQ V4."""

import argparse
import json
from fractions import Fraction

from pyspark import StorageLevel
from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

parser = argparse.ArgumentParser()
parser.add_argument("--plan", default="/execution-plan.json")
args = parser.parse_args()

with open(args.plan, encoding="utf-8") as f:
    contract = json.load(f)

batch_id = contract["batch_id"]
dq_run_id = contract["dq_run_id"]
publication_sha256 = contract["publication_sha256"]

output_path = "s3a://silver/" + contract["output_prefix"]
features_uri = f"{output_path}/features"

spark = create_spark_session(
    "MedHarmoniQ-PSI-V4",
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

    PSEUDOCOUNT = 0.5
    MIN_OBS_PER_BIN = 10
    MAX_BINS = 10
    MIN_REFERENCE = 20
    MIN_CURRENT = 10

    analysis_path = (
        f"{features_uri}"
        "/measurement_analysis"
    )

    df = (
        spark.read.format("delta")
        .option("versionAsOf", 0)
        .load(analysis_path)
        .filter(
            F.col("analysis_eligible")
            & F.col("enable_psi")
            & F.col("analysis_period").isin(
                "reference", "current"
            )
        )
    )

    keys = [
        "measurement_concept_id",
        "feature_name",
        "canonical_unit"
    ]

    df = df.select(
        *keys,
        "canonical_value",
        "analysis_period",
    ).persist(StorageLevel.MEMORY_AND_DISK)

    reference = df.filter(
        F.col("analysis_period") == "reference"
    )

    current = df.filter(
        F.col("analysis_period") == "current"
    )

    # Shared quantile grid for adaptive bin counts (2..10).
    quantile_grid = sorted({
        Fraction(i, k)
        for k in range(2, MAX_BINS + 1)
        for i in range(k + 1)
    })

    quantile_index = {
        q: i for i, q in enumerate(quantile_grid)
    }

    def selected_quantiles(k):
        return F.array(*[
            F.col("quantiles")[quantile_index[Fraction(i, k)]]
            for i in range(k + 1)
        ])

    # Reference quantiles
    bounds = (
        reference.groupBy(*keys)
        .agg(
            F.count("*").alias("reference_n"),
            F.min("canonical_value").alias("min_value"),
            F.max("canonical_value").alias("max_value"),
            F.percentile_approx(
                "canonical_value",
                [float(q) for q in quantile_grid],
                10000
            ).alias("quantiles")
        )
        .filter(F.col("reference_n") >= MIN_REFERENCE)
    )

    current_counts = (
        current.groupBy(*keys)
        .agg(F.count("*").alias("current_n"))
        .filter(F.col("current_n") >= MIN_CURRENT)
    )

    bounds = bounds.join(
        current_counts,
        keys,
        "inner"
    )

    # Select the bin count according to available observations.
    bounds = bounds.withColumn(
        "requested_bins",
        F.least(
            F.lit(MAX_BINS),
            F.greatest(
                F.lit(2),
                F.floor(
                    F.least("reference_n", "current_n")
                    / MIN_OBS_PER_BIN
                ).cast("int")
            )
        )
    )

    active_quantiles = selected_quantiles(2)

    for k in range(3, MAX_BINS + 1):
        active_quantiles = F.when(
            F.col("requested_bins") == k,
            selected_quantiles(k)
        ).otherwise(active_quantiles)

    bounds = bounds.withColumn(
        "edges",
        F.sort_array(F.array_distinct(active_quantiles))
    ).drop("quantiles")

    # Handle constant or low-cardinality distributions
    constant = F.col("min_value") == F.col("max_value")

    fallback_cuts = F.array(
        (F.col("min_value") + F.col("max_value")) / 2.0
    )

    bounds = (
        bounds
        .withColumn("constant_reference", constant)
        .withColumn(
            "cuts",
            F.when(
                constant,
                F.array(F.col("min_value"))
            ).when(
                F.size("edges") < 3,
                fallback_cuts
            ).otherwise(
                F.slice(
                    "edges",
                    2,
                    F.size("edges") - 2
                )
            )
        )
        .withColumn(
            "bin_count",
            F.when(
                F.col("constant_reference"), F.lit(3)
            ).otherwise(
                F.size("cuts") + 1
            )
        )
    )

    bounds = bounds.persist(StorageLevel.MEMORY_AND_DISK)

    # Assign both periods to fixed reference bins
    assigned = (
        df.join(
            F.broadcast(
                bounds.select(
                    *keys,
                    "cuts",
                    "min_value",
                    "constant_reference"
                )
            ),
            keys,
            "inner"
        )
        .withColumn(
            "bin_id",
            F.when(
                F.col("constant_reference"),
                F.when(
                    F.col("canonical_value") < F.col("min_value"), 0
                ).when(
                    F.col("canonical_value") == F.col("min_value"), 1
                ).otherwise(2)
            ).otherwise(
                F.expr(
                    "size(filter(cuts, x -> canonical_value >= x))"
                )
            )
        )
    )

    # Distributed histogram calculation
    counts = (
        assigned.groupBy(*keys, "bin_id")
        .agg(
            F.sum(
                F.when(
                    F.col("analysis_period") == "reference", 1
                ).otherwise(0)
            ).alias("reference_count"),
            F.sum(
                F.when(
                    F.col("analysis_period") == "current", 1
                ).otherwise(0)
            ).alias("current_count")
        )
    )

    # Include empty histogram bins
    all_bins = (
        bounds.select(
            *keys,
            "bin_count",
            "reference_n",
            "current_n",
            "cuts"
        )
        .withColumn(
            "bin_id",
            F.explode(
                F.sequence(
                    F.lit(0),
                    F.col("bin_count") - 1
                )
            )
        )
        .join(counts, keys + ["bin_id"], "left")
        .fillna(
            0,
            subset=["reference_count", "current_count"]
        )
    )

    # Smoothed proportions and PSI contributions
    psi_bins = (
        all_bins
        .withColumn(
            "reference_share",
            (F.col("reference_count") + PSEUDOCOUNT)
            /
            (
                F.col("reference_n")
                + PSEUDOCOUNT * F.col("bin_count")
            )
        )
        .withColumn(
            "current_share",
            (F.col("current_count") + PSEUDOCOUNT)
            /
            (
                F.col("current_n")
                + PSEUDOCOUNT * F.col("bin_count")
            )
        )
        .withColumn(
            "psi_component",
            (
                F.col("current_share")
                - F.col("reference_share")
            )
            *
            F.log(
                F.col("current_share")
                / F.col("reference_share")
            )
        )
        .withColumn("batch_id", F.lit(batch_id))
        .withColumn("dq_run_id", F.lit(dq_run_id))
        .withColumn(
            "publication_sha256",
            F.lit(publication_sha256)
        )
    )

    psi_bins = psi_bins.persist(
        StorageLevel.MEMORY_AND_DISK
    )

    psi_bins.write.format("delta").mode("errorifexists").save(
        f"{output_path}/psi_bins"
    )

    summary = (
        psi_bins.groupBy(
            *keys,
            "reference_n",
            "current_n",
            "batch_id",
            "dq_run_id",
            "publication_sha256"
        )
        .agg(
            F.sum("psi_component").alias("psi")
        )
        .withColumn(
            "drift_level",
            F.when(F.col("psi") >= 0.25, "HIGH")
            .when(F.col("psi") >= 0.10, "MODERATE")
            .otherwise("LOW")
        )
    )

    summary = summary.persist(
        StorageLevel.MEMORY_AND_DISK
    )

    # Population-level anomaly issues
    issues = summary.filter(
        F.col("psi") >= 0.10
    ).select(
        "batch_id",
        "dq_run_id",
        "publication_sha256",
        F.lit("PSI").alias("engine"),
        F.concat(
            F.lit("PSI_"),
            F.col("feature_name")
        ).alias("rule_id"),
        F.lit("STATISTICAL").alias("category"),
        F.lit("DISTRIBUTION_DRIFT").alias("issue_type"),
        F.when(
            F.col("drift_level") == "HIGH",
            "WARNING"
        ).otherwise("REVIEW").alias("severity"),
        F.lit("POPULATION").alias("scope"),
        F.lit("MEASUREMENT").alias("table_name"),
        F.lit(None).cast("string").alias("record_id"),
        F.lit(None).cast("int").alias("person_id"),
        F.lit(None).cast("timestamp").alias("event_timestamp"),
        F.to_json(
            F.struct(
                "feature_name",
                "canonical_unit",
                "psi",
                "drift_level",
                "reference_n",
                "current_n",
                F.lit("ADAPTIVE_QUANTILES_V1").alias("binning_method"),
                F.lit(PSEUDOCOUNT).alias("pseudocount"),
                F.lit("2024-01-01..2025-12-31").alias(
                    "reference_period"
                ),
                F.lit("2026-01-01..2026-12-31").alias(
                    "current_period"
                )
            )
        ).alias("evidence_json"),
        F.current_timestamp().alias("detected_at")
    )

    summary.write.format("delta").mode("errorifexists").save(
        f"{output_path}/psi_summary"
    )

    issues.write.format("delta").mode("errorifexists").save(
        f"{output_path}/psi_issues"
    )

    metrics = summary.agg(
        F.count("*").alias("groups"),
        F.sum(
            F.when(F.col("psi") >= 0.10, 1)
            .otherwise(0)
        ).alias("issues")
    ).first()

    if metrics.groups == 0:
        raise RuntimeError("No eligible PSI comparison groups")

    print(f"PSI GROUPS: {metrics.groups}")
    print(f"PSI DRIFT ISSUES: {metrics.issues or 0}")
    print("PSI DETECTION: SUCCESS")


finally:
    for name in ("summary", "psi_bins", "bounds", "df"):
        frame = locals().get(name)
        if frame is not None:
            frame.unpersist()

    finish_spark_session(spark)
