"""Diagnose Raw-to-Delta differences in CONCEPT."""

import json

from pyspark.sql import functions as F

from spark_session import create_spark_session
from vocabulary_schema import CSV_OPTIONS, spark_schema

VERSION = (
    "2db3d55b4402e14492360084d50a01bb35"
    "cc7e80d876bc164212461e8e22bb14"
)

ATTEMPT = "966b6f45761b446c8433fc0282fc7ad6"

BASE = "s3a://reference/omop/vocabulary"

spark = create_spark_session(
    "VocabularyDifferenceDiagnosis"
)

try:
    settings = {
        "spark.sql.adaptive.enabled": "true",
        "spark.sql.adaptive.coalescePartitions.enabled": "true",
        "spark.sql.shuffle.partitions": "48",
        "spark.sql.autoBroadcastJoinThreshold": "-1",
        "spark.sql.adaptive.autoBroadcastJoinThreshold": "-1",
        "spark.sql.csv.parser.columnPruning.enabled": "false",
        "spark.sql.files.ignoreMissingFiles": "false",
        "spark.sql.files.ignoreCorruptFiles": "false",
        "spark.sql.session.timeZone": "UTC",
    }

    for key, value in settings.items():
        spark.conf.set(key, value)

    raw = (
        spark.read
        .options(**{**CSV_OPTIONS, "quote": ""})
        .schema(spark_schema("CONCEPT"))
        .csv(
            f"{BASE}/raw/version={VERSION}/"
            "tables/CONCEPT.csv"
        )
        .alias("r")
    )

    delta = (
        spark.read
        .format("delta")
        .option("versionAsOf", 0)
        .load(
            f"{BASE}/delta/version={VERSION}/"
            f"attempt={ATTEMPT}/concept"
        )
        .alias("d")
    )

    columns = [
        c for c in raw.columns
        if c != "concept_id"
    ]

    joined = raw.join(
        delta,
        F.col("r.concept_id") == F.col("d.concept_id"),
        "full_outer",
    )

    differences = F.array(*[
        F.when(
            ~F.col(f"r.{c}").eqNullSafe(
                F.col(f"d.{c}")
            ),
            F.struct(
                F.lit(c).alias("column"),
                F.col(f"r.{c}").cast("string").alias("raw"),
                F.col(f"d.{c}").cast("string").alias("delta"),
            ),
        )
        for c in columns
    ])

    result = (
        joined.select(
            F.coalesce(
                F.col("r.concept_id"),
                F.col("d.concept_id"),
            ).alias("concept_id"),

            F.col("r.concept_id").isNotNull()
            .alias("raw_exists"),

            F.col("d.concept_id").isNotNull()
            .alias("delta_exists"),

            F.filter(
                differences,
                lambda x: x.isNotNull()
            ).alias("differences"),
        )
        .filter(
            (~F.col("raw_exists"))
            | (~F.col("delta_exists"))
            | (F.size("differences") > 0)
        )
        .orderBy("concept_id")
        .limit(100)
        .collect()
    )

    print(
        "\n===== CONCEPT DIFFERENCES =====",
        flush=True,
    )

    print(json.dumps({
        "displayed_records": len(result),
        "display_limit": 100,
        "differences": [
            row.asDict(recursive=True)
            for row in result
        ],
        "publication_ready": False,
    }, indent=2, ensure_ascii=False, default=str),
    flush=True)

finally:
    spark.stop()
