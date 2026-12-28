import json
from pyspark.sql import functions as F
from spark_session import (
    create_spark_session,
    finish_spark_session,
)

with open("/execution-plan.json") as f:
    plan = json.load(f)

spark = create_spark_session(
    "MedHarmoniQ-Detection-Evaluation",
    profile="dq",
)


def read(manifest, name):
    a = manifest["artifacts"][name]
    return (
        spark.read.format("delta")
        .option("versionAsOf", a["version"])
        .load(a["path"])
    )


try:
    silver = plan["silver"]
    dq = plan["dq"]

    truth = spark.createDataFrame(
        plan["ground_truth"]
    ).dropDuplicates()

    assert truth.count() == 85

    rules = read(dq, "rule_issues")
    iqr = read(dq, "iqr_issues")
    analysis = read(dq, "measurement_analysis")

    mappings = [
        ("missing", "lvef", "measurement",
         "meas_lvef", "MEASUREMENT_RESULT_MISSING"),
        ("missing", "nt_probnp", "measurement",
         "meas_nt_probnp", "MEASUREMENT_RESULT_MISSING"),
        ("range", "lvef", "measurement",
         "meas_lvef", "MEASUREMENT_OUTSIDE_RECORDED_RANGE"),
        ("unit", "creatinine", "measurement",
         "meas_creatinine", "MEASUREMENT_UNIT_UNMAPPED"),
        ("temporal", "condition_end_date",
         "condition_occurrence", "",
         "CONDITION_DATE_ORDER"),
        ("temporal", "drug_exposure_end_date",
         "drug_exposure", "", "DRUG_DATE_ORDER"),
        ("coding", "condition_concept_id",
         "condition_occurrence", "",
         "CONCEPT_ID_NEGATIVE"),
        ("outlier", "nt_probnp", "measurement",
         "meas_nt_probnp", "IQR"),
    ]

    mapping = spark.createDataFrame(
        mappings,
        ["error_type", "field", "table_name",
         "slot", "expected_rule"],
    )

    expected = truth.join(
        F.broadcast(mapping),
        ["error_type", "field"],
        "inner",
    )

    lineage = None

    for table in (
        "measurement",
        "condition_occurrence",
        "drug_exposure",
    ):
        df = read(silver, f"_{table}_lineage")

        df = df.select(
            F.col("_record_key").alias("record_id"),
            F.lit(table).alias("table_name"),
            (
                F.col("_slot")
                if table == "measurement"
                else F.lit("")
            ).alias("slot"),
            F.col(f"{table}_id")
            .cast("string").alias("target_id"),
        )

        lineage = (
            df if lineage is None
            else lineage.unionByName(df)
        )

    mapped = expected.join(
        lineage,
        ["record_id", "table_name", "slot"],
        "left",
    )

    predictions = rules.select(
        F.lower("table_name").alias("table_name"),
        F.col("record_id").cast("string")
        .alias("target_id"),
        F.col("rule_id").alias("expected_rule"),
    ).unionByName(
        iqr.select(
            F.lower("table_name").alias("table_name"),
            F.col("record_id").cast("string")
            .alias("target_id"),
            F.lit("IQR").alias("expected_rule"),
        )
    ).dropDuplicates().withColumn(
        "detected", F.lit(True)
    )

    eligibility = analysis.select(
        F.col("measurement_id").cast("string")
        .alias("target_id"),
        "analysis_eligible",
        "analysis_period",
    )

    matched = mapped.join(
        predictions,
        ["table_name", "target_id", "expected_rule"],
        "left",
    ).join(
        eligibility.withColumn(
            "table_name", F.lit("measurement")
        ),
        ["table_name", "target_id"],
        "left",
    )

    detail = matched.withColumn(
        "status",
        F.when(
            F.col("target_id").isNull(),
            "NO_SILVER_TARGET",
        ).when(
            (F.col("expected_rule") == "IQR")
            & (
                ~F.coalesce(
                    F.col("analysis_eligible"),
                    F.lit(False),
                )
                | (
                    F.lower(F.coalesce(
                        F.col("analysis_period"),
                        F.lit(""),
                    )) != "current"
                )
            ),
            "NOT_ELIGIBLE",
        ).when(
            F.col("detected") == True,
            "DETECTED",
        ).otherwise("NOT_DETECTED"),
    )

    # Count once per injected label, not per OMOP row.
    label_keys = ["record_id", "error_type", "field"]

    priority = (
        F.when(F.col("status") == "DETECTED", 4)
        .when(F.col("status") == "NOT_DETECTED", 3)
        .when(F.col("status") == "NOT_ELIGIBLE", 2)
        .otherwise(1)
    )

    result = detail.groupBy(*label_keys).agg(
        F.max(priority).alias("rank")
    ).withColumn(
        "status",
        F.when(F.col("rank") == 4, "DETECTED")
        .when(F.col("rank") == 3, "NOT_DETECTED")
        .when(F.col("rank") == 2, "NOT_ELIGIBLE")
        .otherwise("NO_SILVER_TARGET"),
    ).drop("rank")

    # Duplicate detection at source-event level.
    duplicate_hits = (
        rules.filter(
            F.col("rule_id").isin(
                "MEASUREMENT_DUPLICATE_CANDIDATE",
                "CONDITION_DUPLICATE_CANDIDATE",
                "DRUG_DUPLICATE_CANDIDATE",
            )
        )
        .select(
            F.lower("table_name").alias("table_name"),
            F.col("record_id").cast("string")
            .alias("target_id"),
        )
        .join(lineage, ["table_name", "target_id"])
        .select("record_id").distinct()
        .withColumn("hit", F.lit(True))
    )

    duplicate_result = (
        truth.filter(F.col("error_type") == "duplicate")
        .join(duplicate_hits, "record_id", "left")
        .withColumn(
            "status",
            F.when(F.col("hit"), "DETECTED")
            .otherwise("NOT_DETECTED"),
        )
        .select(*label_keys, "status")
    )

    result = result.unionByName(
        duplicate_result
    ).cache()

    assert result.count() == 85

    print("\n========== DETECTION RESULTS ==========")

    result.groupBy(
        "error_type", "field"
    ).pivot(
        "status",
        [
            "DETECTED",
            "NOT_DETECTED",
            "NOT_ELIGIBLE",
            "NO_SILVER_TARGET",
        ],
    ).count().fillna(0).orderBy(
        "error_type", "field"
    ).show(30, truncate=False)

    print("\n========== UNDETECTED LABELS ==========")

    result.filter(
        F.col("status") != "DETECTED"
    ).orderBy(
        "error_type", "record_id"
    ).show(85, truncate=False)

    print("\n========== INJECTED LABEL COVERAGE ==========")

    result.groupBy("error_type").agg(
        F.count("*").alias("labels"),
        F.sum(
            F.when(
                F.col("status") == "DETECTED", 1
            ).otherwise(0)
        ).alias("detected"),
    ).withColumn(
        "coverage_pct",
        F.round(
            F.col("detected") * 100.0 / F.col("labels"),
            2,
        ),
    ).orderBy("error_type").show(
        20, truncate=False
    )

    result.unpersist()

    print("GROUND TRUTH EVALUATION: SUCCESS")

finally:
    finish_spark_session(spark)
