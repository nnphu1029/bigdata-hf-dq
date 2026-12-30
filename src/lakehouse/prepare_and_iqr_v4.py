import json
from datetime import date
import csv
import argparse
from pathlib import Path
from functools import reduce

from spark_session import create_spark_session, finish_spark_session
from pyspark.sql import functions as F
from pyspark import StorageLevel
from row_rule_groups import shuffle_partitions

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

config_dir = Path(__file__).parent / "dq_config"

spark = create_spark_session("MedHarmoniQ-IQR", profile="dq")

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
        contract["tables"]["measurement"], spark.sparkContext.defaultParallelism
    )))

    # Feature configuration
    REFERENCE_START = args.reference_start
    REFERENCE_END = args.reference_end
    CURRENT_START = args.current_start
    CURRENT_END = args.current_end

    periods = [
        date.fromisoformat(v)
        for v in (
            REFERENCE_START,
            REFERENCE_END,
            CURRENT_START,
            CURRENT_END,
        )
    ]

    if not periods[0] <= periods[1] < periods[2] <= periods[3]:
        raise ValueError("Invalid or overlapping analysis periods")

    IQR_MULTIPLIER = 1.5
    MIN_REFERENCE = 20
    MIN_CURRENT = 10


    def normalize(value):
        return (value or "").strip().lower()


    # Load existing feature definitions
    with open(
        config_dir / "measurement_definitions.csv",
        encoding="utf-8"
    ) as f:
        definition_rows = [
            row for row in csv.DictReader(f)
            if normalize(row["is_active"]) == "true"
        ]

    with open(
        config_dir / "unit_mapping.csv",
        encoding="utf-8"
    ) as f:
        mapping_rows = [
            row for row in csv.DictReader(f)
            if normalize(row.get("is_active", "true")) == "true"
        ]

    # Current prototype uses source-text mappings.
    # Fail explicitly if concept-based mappings are introduced.
    if (
        any(r.get("measurement_concept_id") for r in definition_rows)
        or
        any(
            r.get("measurement_concept_id") or r.get("unit_concept_id")
            for r in mapping_rows
        )
    ):
        raise ValueError(
            "Concept-based mappings require extended join logic"
        )

    definitions = [
        (
            normalize(r["measurement_source_value"]),
            r["feature_name"],
            normalize(r["requires_unit"]) == "true",
            normalize(r["enable_iqr"]) == "true",
            normalize(r["enable_psi"]) == "true",
            normalize(r["enable_model"]) == "true"
        )
        for r in definition_rows
    ]

    unit_mappings = [
        (
            normalize(r["measurement_source_value"]),
            normalize(r["source_unit"]),
            r["canonical_unit"],
            float(r["multiplier"]),
            float(r["conversion_offset"])
        )
        for r in mapping_rows
    ]

    assert len({r[0] for r in definitions}) == len(definitions)
    assert len({r[:2] for r in unit_mappings}) == len(unit_mappings)

    definition_df = spark.createDataFrame(
        definitions,
        """
        _measurement_key STRING,
        feature_name STRING,
        requires_unit BOOLEAN,
        enable_iqr BOOLEAN,
        enable_psi BOOLEAN,
        enable_model BOOLEAN
        """
    )

    mapping_df = spark.createDataFrame(
        unit_mappings,
        """
        _measurement_key STRING,
        _unit_key STRING,
        canonical_unit STRING,
        multiplier DOUBLE,
        conversion_offset DOUBLE
        """
    )

    # Read measurement Delta Table
    artifact = contract["artifacts"]["measurement"]

    measurements = (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )

    # Normalize measurement names and units
    analysis = (
        measurements
        .withColumn(
            "_measurement_key",
            F.lower(F.trim("measurement_source_value"))
        )
        .withColumn(
            "_unit_key",
            F.lower(F.trim("unit_source_value"))
        )
        .join(
            F.broadcast(definition_df),
            "_measurement_key",
            "left"
        )
        .join(
            F.broadcast(mapping_df),
            ["_measurement_key", "_unit_key"],
            "left"
        )
        .withColumn(
            "canonical_unit",
            F.when(
                F.col("requires_unit") == False,
                F.lit("NOT_REQUIRED")
            ).otherwise(F.col("canonical_unit"))
        )
        .withColumn(
            "multiplier",
            F.when(
                F.col("requires_unit") == False,
                F.lit(1.0)
            ).otherwise(F.col("multiplier"))
        )
        .withColumn(
            "conversion_offset",
            F.when(
                F.col("requires_unit") == False,
                F.lit(0.0)
            ).otherwise(F.col("conversion_offset"))
        )
    )

    # Preserve original values
    for source, target in [
        ("value_as_number", "canonical_value"),
        ("range_low", "canonical_range_low"),
        ("range_high", "canonical_range_high")
    ]:
        analysis = analysis.withColumn(
            target,
            F.col(source) * F.col("multiplier")
            + F.col("conversion_offset")
        )


    def finite(name):
        value = F.col(name)

        return (
            value.isNotNull()
            & ~F.isnan(value)
            & (value != float("inf"))
            & (value != float("-inf"))
        )


    # Select records eligible for statistical analysis
    analysis = (
        analysis
        .withColumn(
            "analysis_eligible",
            F.coalesce(
                finite("value_as_number")
                & finite("canonical_value")
                & F.col("feature_name").isNotNull()
                & F.col("canonical_unit").isNotNull(),
                F.lit(False)
            )
        )
        .withColumn(
            "canonical_unit",
            F.coalesce(
                F.col("canonical_unit"),
                F.lit("UNMAPPED")
            )
        )
        .withColumn(
            "measurement_year",
            F.year("measurement_date")
        )
        .withColumn(
            "analysis_period",
            F.when(
                F.col("measurement_date").between(
                    REFERENCE_START, REFERENCE_END
                ),
                F.lit("reference")
            ).when(
                F.col("measurement_date").between(
                    CURRENT_START, CURRENT_END
                ),
                F.lit("current")
            ).otherwise(F.lit("outside"))
        )
        .withColumn("batch_id", F.lit(batch_id))
        .withColumn("dq_run_id", F.lit(dq_run_id))
        .withColumn("publication_sha256", F.lit(publication_sha256))
        .drop("_measurement_key", "_unit_key")
    )

    # Save canonical measurements
    analysis_path = (
        f"{features_uri}"
        "/measurement_analysis"
    )

    analysis = analysis.persist(StorageLevel.MEMORY_AND_DISK)

    analysis.write.format("delta").mode("errorifexists").save(
        analysis_path
    )

    valid = (
        analysis.filter(
            F.col("analysis_eligible")
            & F.col("enable_iqr")
            & F.col("analysis_period").isin("reference", "current")
        )
    )

    is_reference = F.col("analysis_period") == "reference"
    is_current = F.col("analysis_period") == "current"
    current = valid.filter(is_current)
    keys = ["measurement_concept_id", "feature_name", "canonical_unit"]

    # Original equality join excluded null keys; preserve that contract.
    bounds = (
        valid.dropna(subset=keys).groupBy(*keys).agg(
            F.count(F.when(is_reference, 1)).alias("reference_n"),
            F.count(F.when(is_current, 1)).alias("current_n"),
            F.percentile_approx(
                F.when(is_reference, F.col("canonical_value")),
                [0.25, 0.75], 10000
            ).alias("quartiles"),
        )
        .filter((F.col("reference_n") >= MIN_REFERENCE)
                & (F.col("current_n") >= MIN_CURRENT))
        .withColumn("q1", F.col("quartiles")[0])
        .withColumn("q3", F.col("quartiles")[1])
        .withColumn("iqr", F.col("q3") - F.col("q1"))
        .withColumn("lower_bound", F.col("q1") - IQR_MULTIPLIER * F.col("iqr"))
        .withColumn("upper_bound", F.col("q3") + IQR_MULTIPLIER * F.col("iqr"))
        .select(*keys, "reference_n", "q1", "q3", "iqr",
                "lower_bound", "upper_bound", "current_n")
        .persist(StorageLevel.MEMORY_AND_DISK)
    )

    scored = current.join(
        F.broadcast(bounds),
        keys,
        "inner"
    )

    outliers = scored.filter(
        (F.col("canonical_value") < F.col("lower_bound"))
        |
        (F.col("canonical_value") > F.col("upper_bound"))
    ).select(
        *keys, "canonical_value", "reference_n", "lower_bound", "upper_bound",
        "batch_id", "dq_run_id", "publication_sha256",
        "measurement_id", "person_id", "measurement_datetime", "measurement_date"
    ).persist(StorageLevel.MEMORY_AND_DISK)

    # Store anomaly evidence separately from SQL rule issues
    iqr_issues = outliers.select(
        "batch_id",
        "dq_run_id",
        "publication_sha256",
        F.lit("IQR").alias("engine"),
        F.concat(
            F.lit("IQR_"),
            F.col("feature_name")
        ).alias("rule_id"),
        F.lit("STATISTICAL").alias("category"),
        F.lit("UNIVARIATE_OUTLIER").alias("issue_type"),
        F.lit("REVIEW").alias("severity"),
        F.lit("RECORD").alias("scope"),
        F.lit("MEASUREMENT").alias("table_name"),
        F.col("measurement_id").cast("string").alias("record_id"),
        "person_id",
        F.coalesce(
            F.col("measurement_datetime"),
            F.col("measurement_date").cast("timestamp")
        ).alias("event_timestamp"),
        F.to_json(
            F.struct(
                "feature_name",
                "canonical_value",
                "canonical_unit",
                "reference_n",
                F.col("lower_bound").alias("iqr_lower_bound"),
                F.col("upper_bound").alias("iqr_upper_bound")
            )
        ).alias("evidence_json"),
        F.current_timestamp().alias("detected_at")
    )

    iqr_counts = (
        outliers.groupBy(*keys)
        .agg(F.count("*").alias("outlier_count"))
    )

    summary = (
        bounds.join(iqr_counts, keys, "left")
        .fillna(0, subset=["outlier_count"])
        .withColumn("batch_id", F.lit(batch_id))
        .withColumn("dq_run_id", F.lit(dq_run_id))
        .withColumn("publication_sha256", F.lit(publication_sha256))
    )

    # Persist IQR outputs
    iqr_issues.write.format("delta").mode("errorifexists").save(
        f"{output_path}/iqr_issues"
    )

    summary = summary.persist(StorageLevel.MEMORY_AND_DISK)

    summary.write.format("delta").mode("errorifexists").save(
        f"{output_path}/iqr_summary"
    )

    metrics = summary.agg(
        F.count("*").alias("groups"),
        F.sum("outlier_count").alias("outliers")
    ).first()

    print(f"IQR GROUPS: {metrics.groups}")
    print(f"IQR OUTLIERS: {metrics.outliers or 0}")

    if metrics.groups == 0:
        raise RuntimeError("No eligible IQR comparison groups")

    print("FEATURE PREPARATION: SUCCESS")
    print("IQR DETECTION: SUCCESS")
finally:
    for name in ("summary", "outliers", "bounds", "analysis"):
        df = locals().get(name)
        if df is not None:
            df.unpersist()

    finish_spark_session(spark)
