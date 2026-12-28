import json

from pyspark.sql import functions as F
from spark_session import (
    create_spark_session,
    finish_spark_session,
)

with open("/execution-plan.json") as f:
    plan = json.load(f)

spark = create_spark_session(
    "MedHarmoniQ-GroundTruth-Audit",
    profile="dq",
)


def read(manifest, name):
    artifact = manifest["artifacts"][name]

    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


try:
    silver = plan["silver"]
    dq = plan["dq"]

    truth = spark.createDataFrame(
        plan["ground_truth"]
    )

    print("\n========== GROUND TRUTH ==========")

    truth.groupBy(
        "error_type", "field"
    ).count().orderBy(
        "error_type", "field"
    ).show(30, truncate=False)

    print("TOTAL LABELS:", truth.count())

    print("\n========== SILVER ARTIFACTS ==========")

    for name in sorted(silver["artifacts"]):
        print(name)

    for table in (
        "condition_occurrence",
        "measurement",
        "drug_exposure",
    ):
        name = f"_{table}_lineage"

        print("\n========== LINEAGE:", name, "==========")

        df = read(silver, name)
        df.printSchema()

        if "_slot" in df.columns:
            df.groupBy("_slot").count().show(
                30, truncate=False
            )

        print("LINEAGE ROWS:", df.count())

        print("\n========== CDM:", table, "==========")

        read(silver, table).printSchema()

    print("\n========== QUARANTINE ==========")

    quarantine = read(silver, "_quarantine")

    quarantine.printSchema()

    quarantine.groupBy(
        "target_table", "reason_code"
    ).count().show(30, truncate=False)

    print("\n========== DQ RULE FINDINGS ==========")

    rules = read(dq, "rule_issues")

    rules.printSchema()

    rules.groupBy(
        "rule_id", "table_name"
    ).count().orderBy(
        "rule_id"
    ).show(50, truncate=False)

    print("\n========== IQR FINDINGS ==========")

    iqr = read(dq, "iqr_issues")

    iqr.printSchema()

    iqr.groupBy(
        "rule_id"
    ).count().show(30, truncate=False)

    print("\n========== MEASUREMENT ANALYSIS ==========")

    read(dq, "measurement_analysis").printSchema()

    print("\nGROUND TRUTH AUDIT: SUCCESS")

finally:
    finish_spark_session(spark)
