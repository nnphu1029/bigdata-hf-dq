"""Compare baseline and grouped rule engine on the same Silver snapshot."""

import argparse
import importlib.util
import json
import runpy
import sys
import tempfile

from pathlib import Path
from time import monotonic

from spark_session import (
    begin_group,
    end_group,
    create_spark_session,
)

parser = argparse.ArgumentParser()
parser.add_argument("--plan", default="/execution-plan.json")
parser.add_argument("--baseline-engine", required=True)
parser.add_argument("--baseline-validity", required=True)
parser.add_argument("--positive-fixture", action="store_true")
args = parser.parse_args()

root = Path(__file__).resolve().parent

with open(args.plan, encoding="utf-8") as f:
    contract = json.load(f)

prefix = (
    "diagnostics/o2_rule_groups/"
    + contract["dq_run_id"]
)

def execute_engine(filename, variant, directory):

    plan = dict(contract)
    plan["output_prefix"] = f"{prefix}/{variant}"

    plan_path = Path(directory) / f"{variant}.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")

    original_argv = sys.argv
    started = monotonic()

    try:
        path = root / filename
        sys.argv = [
            str(path),
            "--plan", str(plan_path),
        ]

        runpy.run_path(str(path), run_name="__main__")

    finally:
        sys.argv = original_argv

    elapsed = monotonic() - started

    print(f"RESULT {variant.upper()} SECONDS: {elapsed:.3f}")

    return elapsed


def compare(spark, artifact, ignore=()):

    baseline = spark.read.format("delta").load(
        f"s3a://silver/{prefix}/baseline/{artifact}"
    )

    optimized = spark.read.format("delta").load(
        f"s3a://silver/{prefix}/optimized/{artifact}"
    )

    columns = [
        c for c in baseline.columns
        if c not in ignore
    ]

    assert set(baseline.columns) == set(optimized.columns)

    a = baseline.select(*columns)
    b = optimized.select(*columns)

    baseline_only = a.exceptAll(b).count()
    optimized_only = b.exceptAll(a).count()

    print(f"RESULT {artifact} BASELINE_ROWS: {a.count()}")
    print(f"RESULT {artifact} OPTIMIZED_ROWS: {b.count()}")
    print(f"RESULT {artifact} BASELINE_ONLY: {baseline_only}")
    print(f"RESULT {artifact} OPTIMIZED_ONLY: {optimized_only}")

    assert baseline_only == 0
    assert optimized_only == 0

    print(f"[PASS] EQUIVALENCE: {artifact}")

    return optimized


try:

    begin_group("MedHarmoniQ-O2-Rule-Equivalence")

    if args.positive_fixture:

        from pyspark.sql import functions as F

        spark = create_spark_session(
            "MedHarmoniQ-O2-Fixture",
            profile="dq",
        )

        for table in ("measurement", "drug_exposure"):

            artifact = contract["artifacts"][table]

            df = (
                spark.read.format("delta")
                .option("versionAsOf", artifact["version"])
                .load(artifact["path"])
            )

            if table == "measurement":

                sample = df.limit(1)

                assert sample.count() == 1

                fixture = (
                    sample
                    .withColumn("value_as_number", F.lit(float("inf")))
                    .withColumn("value_as_concept_id", F.lit(1))
                    .withColumn("range_low", F.lit(80.0))
                    .withColumn("range_high", F.lit(10.0))
                )

                # Include a null-evidence boundary case.
                boundary = (
                    sample
                    .withColumn(
                        "measurement_id",
                        (F.col("measurement_id") + 1).cast("int"),
                    )
                    .withColumn("value_as_number", F.lit(float("nan")))
                    .withColumn(
                        "value_as_concept_id",
                        F.lit(None).cast("int"),
                    )
                    .withColumn("range_low", F.lit(None).cast("double"))
                    .withColumn("range_high", F.lit(None).cast("double"))
                )

                fixture = fixture.unionByName(boundary)

            else:

                sample = df.filter(
                    F.col("drug_exposure_start_date").isNotNull()
                ).limit(1)

                assert sample.count() == 1

                fixture = (
                    sample
                    .withColumn("quantity", F.lit(float("inf")))
                    .withColumn("days_supply", F.lit(-1))
                    .withColumn("refills", F.lit(-1))
                    .withColumn(
                        "drug_exposure_end_date",
                        F.date_sub("drug_exposure_start_date", 1),
                    )
                )

            path = f"s3a://silver/{prefix}/fixture/{table}"

            fixture.write.format("delta").mode(
                "errorifexists"
            ).save(path)

            contract["artifacts"][table] = {
                **artifact,
                "path": path,
                "version": 0,
            }

            print(f"[PASS] POSITIVE FIXTURE: {table}")


    with tempfile.TemporaryDirectory() as directory:

        # Use the original validity module for baseline.
        spec = importlib.util.spec_from_file_location(
            "validity_rules",
            root / args.baseline_validity,
        )

        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        previous = sys.modules.get("validity_rules")
        sys.modules["validity_rules"] = module

        try:
            before = execute_engine(
                args.baseline_engine,
                "baseline",
                directory,
            )
        finally:
            if previous is None:
                sys.modules.pop("validity_rules", None)
            else:
                sys.modules["validity_rules"] = previous

        after = execute_engine(
            "run_dq_rules_v4.py",
            "optimized",
            directory,
        )

    spark = create_spark_session(
        "MedHarmoniQ-O2-Comparison",
        profile="dq",
    )

    findings = compare(
        spark,
        "rule_issues",
        ignore=("detected_at",),
    )

    compare(spark, "rule_summary")

    grouped_rules = [
        "DRUG_DATE_ORDER",
        "MEASUREMENT_OUTSIDE_RECORDED_RANGE",
        "MEASUREMENT_RESULT_CONFLICT",
        "MEASUREMENT_RANGE_ORDER",
        "MEASUREMENT_NONFINITE_VALUE",
        "DRUG_NONFINITE_QUANTITY",
        "DRUG_NEGATIVE_DAYS_SUPPLY",
        "DRUG_NEGATIVE_REFILLS",
    ]

    observed = {
        r["rule_id"]
        for r in findings.filter(
            findings.rule_id.isin(grouped_rules)
        ).select("rule_id").distinct().collect()
    }

    if args.positive_fixture:
        assert observed == set(grouped_rules), (
            set(grouped_rules) - observed
        )
        print("[PASS] ALL 8 GROUPED RULES TRIGGERED")

    print("RESULT GROUPED RULES WITH FINDINGS:", len(observed))
    print("RESULT GROUPED RULES WITHOUT FINDINGS:",
          sorted(set(grouped_rules) - observed))

    print(
        "RESULT REDUCTION PCT:",
        round(100 * (before - after) / before, 2),
    )

    print("RESULT DIAGNOSTIC PREFIX:", prefix)
    print("RULE ENGINE EQUIVALENCE: PASS")

finally:
    end_group()
