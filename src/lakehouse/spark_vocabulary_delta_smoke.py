"""Verify Delta Lake write capability in the reference bucket."""

import uuid

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def main():
    spark = create_spark_session(
        "MedHarmoniQ-Vocabulary-Delta-Smoke"
    )

    path = (
        "s3a://reference/omop/vocabulary/delta/"
        f"_tests/{uuid.uuid4().hex}/concept"
    )

    print("Test path:", path, flush=True)

    try:
        spark.sparkContext.setLogLevel("WARN")

        frame = spark.createDataFrame(
            [
                (1, "001"),
                (2, "002"),
                (3, "003"),
            ],
            "concept_id INT, concept_code STRING",
        ).coalesce(1)

        (
            frame.write
            .format("delta")
            .mode("errorifexists")
            .option("compression", "snappy")
            .save(path)
        )

        print(
            "[PASS] TC01_DELTA_WRITE",
            flush=True,
        )

        loaded = (
            spark.read
            .format("delta")
            .option("versionAsOf", 0)
            .load(path)
        )

        assert loaded.count() == 3

        print(
            "[PASS] TC02_SNAPSHOT_READ",
            flush=True,
        )

        rows = (
            loaded
            .orderBy("concept_id")
            .collect()
        )

        assert [
            row["concept_code"] for row in rows
        ] == ["001", "002", "003"]

        assert (
            loaded.schema["concept_id"]
            .dataType.simpleString() == "int"
        )

        assert (
            loaded.schema["concept_code"]
            .dataType.simpleString() == "string"
        )

        print(
            "[PASS] TC03_SCHEMA_AND_VALUES",
            flush=True,
        )

        try:
            (
                frame.write
                .format("delta")
                .mode("errorifexists")
                .save(path)
            )

        except Exception as exc:
            get_error_class = getattr(
                exc, "getErrorClass", None
            )

            error_class = (
                get_error_class()
                if callable(get_error_class)
                else None
            )

            if error_class != "DELTA_PATH_EXISTS":
                raise

            print(
                "[PASS] TC04_OVERWRITE_REJECTED",
                flush=True,
            )

        else:
            raise AssertionError(
                "Existing Delta table was accepted"
            )

        current = (
            spark.read
            .format("delta")
            .load(path)
        )

        assert current.count() == 3

        assert (
            current.exceptAll(frame).count() == 0
        )

        assert (
            frame.exceptAll(current).count() == 0
        )

        print(
            "[PASS] TC05_ORIGINAL_PRESERVED",
            flush=True,
        )

        print(
            "===== VOCABULARY DELTA SMOKE: "
            "5/5 PASSED =====",
            flush=True,
        )

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
