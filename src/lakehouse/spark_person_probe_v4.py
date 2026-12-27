"""Read-only person harmonization acceptance test."""

import argparse
from time import perf_counter

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from spark_mapping_v4 import load_execution_plan

from harmonize_person_v4 import (
    prepare_candidates,
    load_person_candidates,
    build_person,
)


def verify_result(candidates, result):

    source_rows = candidates.count()

    person_rows = result["person"].count()
    map_rows = result["person_map"].count()

    quarantine_rows = result["quarantine"].count()

    accepted_rows = (
        result["accepted"]
        .agg(F.sum("_observations").alias("total"))
        .first()["total"]
        or 0
    )

    assert source_rows == accepted_rows + quarantine_rows

    assert person_rows == map_rows

    assert person_rows == (
        result["person"].select("person_id").distinct().count()
    )

    assert person_rows == (
        result["person_map"]
        .select("_person_key")
        .distinct()
        .count()
    )

    assert person_rows <= accepted_rows

    print("Source observations:", source_rows)
    print("Accepted observations:", accepted_rows)
    print("Unique persons:", person_rows)
    print("Quarantined observations:", quarantine_rows)
    print("[PASS] Person identity and reconciliation")

    for row in (
        result["quarantine"]
        .groupBy("reason_code")
        .count()
        .collect()
    ):
        print("Quarantine:", row["reason_code"], row["count"])

    return person_rows, quarantine_rows


def synthetic_test(spark):

    schema = (
        "person_source_value STRING, "
        "gender STRING, "
        "year_of_birth STRING"
    )

    left = spark.createDataFrame([
        ("SYN-A", "M", "1980"),
        ("SYN-B", "F", "1990"),
        ("SYN-C", "M", None),
    ], schema)

    right = spark.createDataFrame([
        ("SYN-A", "M", "1980"),
        ("SYN-B", "F", "1991"),
        ("SYN-D", "F", "1970"),
    ], schema)

    candidates = prepare_candidates(
        left,
        {"dataset_id": "synthetic-a", "gender_map": "M_F"},
    ).unionByName(
        prepare_candidates(
            right,
            {"dataset_id": "synthetic-b", "gender_map": "M_F"},
        )
    )

    result = build_person(spark, candidates)

    try:
        persons, quarantine = verify_result(
            candidates, result
        )

        assert persons == 2
        assert quarantine == 3

        print("[PASS] Cross-dataset synthetic test")

    finally:
        result["grouped"].unpersist()
        result["person_map"].unpersist()


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()

    plan = load_execution_plan(args.plan)

    spark = create_spark_session(
        "MedHarmoniQ-Person-V4-Probe"
    )

    spark.sparkContext.setLogLevel("WARN")

    start = perf_counter()

    try:
        candidates = load_person_candidates(spark, plan)
        result = build_person(spark, candidates)

        print("===== REAL PERSON HARMONIZATION =====")

        verify_result(candidates, result)

        candidates.unpersist()
        result["grouped"].unpersist()
        result["person_map"].unpersist()

        if plan["status"] == "PARTIAL_READY":
            print("\n===== SYNTHETIC CROSS-DATASET TEST =====")
            synthetic_test(spark)

        print("Elapsed:", round(perf_counter() - start, 2), "s")
        print("===== PERSON V4 ACCEPTANCE PASSED =====")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
