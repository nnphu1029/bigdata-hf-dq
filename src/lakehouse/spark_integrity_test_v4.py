"""Synthetic structural integrity tests without storage writes."""

from pyspark.sql import SparkSession
from pyspark.sql import types as T

from validation_contract_v4 import SCHEMA

from validate_staging_integrity_v4 import (
    profile_table,
    validate_foreign_keys,
)


TYPE_MAP = {
    "integer": T.IntegerType(),
    "character varying": T.StringType(),
    "double precision": T.DoubleType(),
    "date": T.DateType(),
    "timestamp without time zone": T.TimestampType(),
}


def make_frame(spark, table, records):

    columns = SCHEMA[table]["columns"]

    schema = T.StructType([
        T.StructField(
            name,
            TYPE_MAP[spec[0]],
            True,
        )
        for name, spec in columns.items()
    ])

    rows = [
        tuple(record.get(name) for name in columns)
        for record in records
    ]

    return spark.createDataFrame(rows, schema)


def person(**changes):

    record = {
        "person_id": 1,
        "gender_concept_id": 8507,
        "year_of_birth": 1960,
        "race_concept_id": 0,
        "ethnicity_concept_id": 0,
        "person_source_value": "SYNTHETIC-001",
    }

    record.update(changes)

    return record


def measurement(**changes):

    from datetime import date

    record = {
        "measurement_id": 1,
        "person_id": 1,
        "measurement_concept_id": 0,
        "measurement_type_concept_id": 0,
        "measurement_date": date(2026, 1, 1),
        "value_as_number": 45.0,
    }

    record.update(changes)

    return record


def execute(spark):

    passed = 0

    cases = [
        (
            "TC01_VALID_PERSON",
            [person()],
            1,
            set(),
        ),
        (
            "TC02_NULL_PK",
            [person(person_id=None)],
            1,
            {
                "primary_key_not_null",
                "required_fields_not_null",
            },
        ),
        (
            "TC03_DUPLICATE_PK",
            [person(), person()],
            2,
            {"primary_key_unique"},
        ),
        (
            "TC04_ZERO_PK",
            [person(person_id=0)],
            1,
            {"primary_key_positive"},
        ),
        (
            "TC05_NEGATIVE_PK",
            [person(person_id=-1)],
            1,
            {"primary_key_positive"},
        ),
        (
            "TC06_REQUIRED_NULL",
            [person(year_of_birth=None)],
            1,
            {"required_fields_not_null"},
        ),
        (
            "TC07_OPTIONAL_NULL",
            [person(month_of_birth=None)],
            1,
            set(),
        ),
        (
            "TC08_STRING_BOUNDARY",
            [person(person_source_value="x" * 50)],
            1,
            set(),
        ),
        (
            "TC09_STRING_OVERFLOW",
            [person(person_source_value="x" * 51)],
            1,
            {"string_lengths"},
        ),
        (
            "TC10_MISSING_ROWS",
            [person()],
            2,
            {"row_count"},
        ),
        (
            "TC11_EXTRA_ROWS",
            [person(), person(person_id=2)],
            1,
            {"row_count"},
        ),
    ]

    for name, records, expected_rows, expected_failures in cases:

        frame = make_frame(
            spark,
            "person",
            records,
        )

        result = profile_table(
            frame,
            "person",
            expected_rows,
        )

        actual_failures = {
            check
            for check, ok in result["checks"].items()
            if not ok
        }

        assert actual_failures == expected_failures, (
            name,
            expected_failures,
            actual_failures,
        )

        passed += 1
        print(f"[PASS] {name}", flush=True)

    person_keys = make_frame(
        spark,
        "person",
        [person()],
    ).select("person_id").cache()

    try:

        fk_cases = [
            ("TC12_VALID_FK", 1, 0),
            ("TC13_ORPHAN_FK", 999, 1),
            ("TC14_NULL_FK", None, 1),
        ]

        for name, person_id, expected in fk_cases:

            frame = make_frame(
                spark,
                "measurement",
                [measurement(person_id=person_id)],
            )

            actual = validate_foreign_keys(
                frame,
                person_keys,
            )

            assert actual == expected, (
                name,
                expected,
                actual,
            )

            passed += 1
            print(f"[PASS] {name}", flush=True)

        empty = make_frame(
            spark,
            "measurement",
            [],
        )

        result = profile_table(
            empty,
            "measurement",
            0,
        )

        assert all(result["checks"].values())

        assert validate_foreign_keys(
            empty,
            person_keys,
        ) == 0

        passed += 1
        print("[PASS] TC15_EMPTY_EVENT_TABLE", flush=True)

    finally:
        person_keys.unpersist()

    frame = make_frame(
        spark,
        "person",
        [
            person(
                person_id=-1,
                year_of_birth=None,
                person_source_value="x" * 51,
            ),
            person(person_id=-1),
        ],
    )

    result = profile_table(
        frame,
        "person",
        3,
    )

    expected_failures = {
        "row_count",
        "primary_key_unique",
        "primary_key_positive",
        "required_fields_not_null",
        "string_lengths",
    }

    actual_failures = {
        check
        for check, ok in result["checks"].items()
        if not ok
    }

    assert actual_failures == expected_failures

    assert result["duplicate_primary_key_rows"] == 1
    assert result["nonpositive_primary_keys"] == 2
    assert result["required_nulls"]["year_of_birth"] == 1
    assert result["length_violations"]["person_source_value"] == 1

    passed += 1
    print("[PASS] TC16_MULTIPLE_VIOLATIONS", flush=True)

    assert passed == 16

    print(
        f"===== INTEGRITY SYNTHETIC TEST: {passed}/16 PASSED =====",
        flush=True,
    )


def main():

    spark = (
        SparkSession.builder
        .appName("MedHarmoniQ-Integrity-Test-V4")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.sql.adaptive.enabled", "true")
        .getOrCreate()
    )

    spark.sparkContext.setLogLevel("WARN")

    try:
        execute(spark)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
