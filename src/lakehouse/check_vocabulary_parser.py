"""Check vocabulary text preservation."""

import json

from pyspark.sql import functions as F

from spark_session import create_spark_session
from vocabulary_schema import CSV_OPTIONS, spark_schema


VERSION = (
    "2db3d55b4402e14492360084d50a01bb35"
    "cc7e80d876bc164212461e8e22bb14"
)

ATTEMPT = "966b6f45761b446c8433fc0282fc7ad6"

RAW = (
    "s3a://reference/omop/vocabulary/"
    f"raw/version={VERSION}/tables/CONCEPT.csv"
)

DELTA = (
    "s3a://reference/omop/vocabulary/"
    f"delta/version={VERSION}/"
    f"attempt={ATTEMPT}/concept"
)

CONCEPT_ID = 45883849
EXPECTED = '"Sick" headaches'


def inspect(label, frame):
    rows = (
        frame
        .filter(F.col("concept_id") == CONCEPT_ID)
        .collect()
    )

    if len(rows) != 1:
        raise RuntimeError(
            f"{label}: expected one record, got {len(rows)}"
        )

    record = rows[0].asDict()
    actual = record["concept_name"]

    print(json.dumps({
        "source": label,
        "concept_id": CONCEPT_ID,
        "expected": EXPECTED,
        "actual": actual,
        "matches": actual == EXPECTED,
    }, ensure_ascii=False, default=str), flush=True)

    return actual


spark = create_spark_session(
    "VocabularyParserCheck"
)

try:
    spark.conf.set(
        "spark.sql.csv.parser.columnPruning.enabled",
        "false",
    )

    print(
        "CSV_OPTIONS:",
        json.dumps(CSV_OPTIONS),
        flush=True,
    )

    delta = (
        spark.read
        .format("delta")
        .option("versionAsOf", 0)
        .load(DELTA)
    )

    current = (
        spark.read
        .options(**CSV_OPTIONS)
        .schema(spark_schema("CONCEPT"))
        .csv(RAW)
    )

    literal_options = {
        **CSV_OPTIONS,
        "quote": "",
    }

    literal = (
        spark.read
        .options(**literal_options)
        .schema(spark_schema("CONCEPT"))
        .csv(RAW)
    )

    results = {
        "delta": inspect("DELTA", delta),
        "current_parser": inspect(
            "CURRENT_PARSER", current
        ),
        "literal_parser": inspect(
            "LITERAL_PARSER", literal
        ),
    }

    print(
        "\n===== PARSER CHECK SUMMARY =====",
        flush=True,
    )

    print(json.dumps({
        "results": results,
        "delta_matches_expected":
            results["delta"] == EXPECTED,
        "current_parser_matches_expected":
            results["current_parser"] == EXPECTED,
        "literal_parser_matches_expected":
            results["literal_parser"] == EXPECTED,
        "publication_ready": False,
    }, indent=2), flush=True)

finally:
    spark.stop()
