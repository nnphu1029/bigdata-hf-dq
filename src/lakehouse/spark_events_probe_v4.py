"""Read-only end-to-end OMOP event harmonization probe."""

import argparse
from time import perf_counter

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from spark_mapping_v4 import load_execution_plan

from harmonize_person_v4 import (
    load_person_candidates,
    build_person,
)

from harmonize_events_v4 import (
    build_events,
    SCHEMA,
)


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()

    plan = load_execution_plan(args.plan)

    spark = create_spark_session(
        "MedHarmoniQ-Events-V4-Probe"
    )

    spark.sparkContext.setLogLevel("WARN")

    spark.conf.set(
        "spark.sql.legacy.timeParserPolicy",
        "CORRECTED",
    )

    start = perf_counter()

    try:
        candidates = load_person_candidates(spark, plan)

        persons = build_person(spark, candidates)

        print("===== PERSON =====")
        print("Rows:", persons["person"].count())

        results, bases = build_events(
            spark,
            plan,
            persons["person_map"],
        )

        for table, result in results.items():

            cdm = result["cdm"]
            pk = SCHEMA[table]["primary_key"]

            output_count = cdm.count()
            quarantine_count = result["quarantine"].count()

            assert output_count == result["accepted_count"]

            assert result["candidate_count"] == (
                output_count + quarantine_count
            )

            assert output_count == (
                cdm.select(pk).distinct().count()
            )

            assert cdm.filter(
                F.col(pk).isNull()
            ).count() == 0

            assert cdm.join(
                persons["person_map"].select("person_id"),
                "person_id",
                "left_anti",
            ).count() == 0

            required = [
                name
                for name, spec in SCHEMA[table]["columns"].items()
                if spec[2] is False
            ]

            missing_required = F.lit(False)

            for name in required:
                missing_required = (
                    missing_required | F.col(name).isNull()
                )

            assert cdm.filter(missing_required).count() == 0

            print(f"\n===== {table.upper()} =====")
            print("Candidates:", result["candidate_count"])
            print("Valid records:", output_count)
            print("Quarantined:", quarantine_count)
            print("[PASS] Primary key")
            print("[PASS] Person foreign key")
            print("[PASS] Required fields")
            print("[PASS] Count reconciliation")

            for row in (
                result["quarantine"]
                .groupBy("reason_code")
                .count()
                .collect()
            ):
                print("Quarantine:", row["reason_code"], row["count"])

        expected = set(plan["tables"]) - {"person"}

        assert set(results) == expected

        print("\n===== EVENTS V4 SUMMARY =====")
        print("Tables verified:", len(results))
        print("Elapsed:", round(perf_counter() - start, 2), "s")
        print("===== EVENTS V4 ACCEPTANCE PASSED =====")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
