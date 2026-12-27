"""Functional regression tests for event identity handling."""

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from harmonize_events_v4 import prepare_event_base


def main():

    spark = create_spark_session(
        "MedHarmoniQ-Event-Identity-Test-V4"
    )

    spark.sparkContext.setLogLevel("WARN")

    try:
        person_map = spark.createDataFrame(
            [("P001", 1), ("P002", 2)],
            "_person_key STRING, person_id INT",
        )

        raw = spark.createDataFrame(
            [
                ("TC01", "R001", "P001", None),
                ("TC02", None, "P001",
                 "MISSING_SOURCE_RECORD_ID"),
                ("TC03", "", "P001",
                 "MISSING_SOURCE_RECORD_ID"),
                ("TC04", "   ", "P001",
                 "MISSING_SOURCE_RECORD_ID"),
                ("TC05-A", "R002", "P001",
                 "DUPLICATE_SOURCE_RECORD_ID"),
                ("TC05-B", "R002", "P002",
                 "DUPLICATE_SOURCE_RECORD_ID"),
                ("TC06", "R003", "UNKNOWN",
                 "PERSON_NOT_AVAILABLE"),
                ("TC08-A", "R004", "UNKNOWN",
                 "DUPLICATE_SOURCE_RECORD_ID"),
                ("TC08-B", "R004", "P001",
                 "DUPLICATE_SOURCE_RECORD_ID"),
            ],
            """
            test_case STRING,
            source_record_id STRING,
            person_source_value STRING,
            expected STRING
            """,
        )

        dataset = {"dataset_id": "file-0000"}

        result = prepare_event_base(
            raw, dataset, person_map
        )

        rows = result.select(
            "test_case",
            "expected",
            "_common_error",
        ).orderBy("test_case").collect()

        assert len(rows) == 9

        for row in rows:

            assert row["expected"] == row["_common_error"], (
                f"{row['test_case']}: unexpected result"
            )

            print("[PASS]", row["test_case"])

        # Functional test for a large null-key group.
        missing = spark.range(10000).select(
            F.lit(None).cast("string").alias(
                "source_record_id"
            ),
            F.lit("P001").alias(
                "person_source_value"
            ),
        )

        result = prepare_event_base(
            missing, dataset, person_map
        )

        stats = result.agg(
            F.count("*").alias("total"),
            F.count(
                F.when(
                    F.col("_common_error") ==
                    "MISSING_SOURCE_RECORD_ID",
                    1,
                )
            ).alias("quarantined"),
            F.count(
                F.when(
                    F.col("_record_count") == 0,
                    1,
                )
            ).alias("excluded_from_window"),
        ).first()

        assert stats["total"] == 10000
        assert stats["quarantined"] == 10000
        assert stats["excluded_from_window"] == 10000

        print("[PASS] TC07: 10000 missing IDs")
        print("[PASS] Error classification")
        print("[PASS] Error priority")
        print("[PASS] Count reconciliation")

        print(
            "===== EVENT IDENTITY TEST PASSED ====="
        )

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
