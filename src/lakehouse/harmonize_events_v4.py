"""Multi-dataset condition, measurement and drug harmonization."""

import json

from functools import reduce
from pathlib import Path

from pyspark import StorageLevel
from pyspark.sql import functions as F
from pyspark.sql.window import Window

from spark_mapping_v4 import (
    executable_datasets,
    read_mapped_dataset,
)


EVENT_TABLES = (
    "condition_occurrence",
    "measurement",
    "drug_exposure",
)

SCHEMA = json.loads(
    Path(__file__).with_name("omop_schema.json").read_text()
)

TYPE_MAP = {
    "integer": "int",
    "character varying": "string",
    "double precision": "double",
    "date": "date",
    "timestamp without time zone": "timestamp",
}


def text(df, name):

    if not name or name not in df.columns:
        return F.lit(None).cast("string")

    value = F.trim(F.col(name).cast("string"))

    return F.when(F.length(value) > 0, value)


def number(df, name):

    if not name or name not in df.columns:
        return F.lit(None).cast("double")

    value = F.expr(f"try_cast(`{name}` AS DOUBLE)")

    return F.when(
        ~F.isnan(value) &
        (F.abs(value) != F.lit(float("inf"))),
        value,
    )


def integer(df, name):

    if not name or name not in df.columns:
        return F.lit(None).cast("int")

    return F.when(
        text(df, name).rlike(r"^[+-]?[0-9]+(\.0+)?$"),
        F.expr(
            f"try_cast(regexp_replace("
            f"trim(cast(`{name}` AS STRING)), "
            f"'[.]0+$', '') AS INT)"
        ),
    )


def parse_date(df, dataset, name):

    value = text(df, name)

    fmt = dataset["date_formats"].get(name, "AUTO")

    patterns = {
        "YYYY-MM-DD": "yyyy-MM-dd",
        "DD/MM/YYYY": "dd/MM/yyyy",
        "MM/DD/YYYY": "MM/dd/yyyy",
    }

    def parsed(pattern):
        return F.try_to_timestamp(
            value, F.lit(pattern)
        ).cast("date")

    if fmt in patterns:
        return parsed(patterns[fmt])

    if fmt != "AUTO":
        raise ValueError(f"Unsupported date format: {fmt}")

    iso = parsed("yyyy-MM-dd")
    dmy = parsed("dd/MM/yyyy")
    mdy = parsed("MM/dd/yyyy")

    slash = (
        F.when(dmy.isNull(), mdy)
        .when(mdy.isNull(), dmy)
        .when(dmy == mdy, dmy)
    )

    return F.coalesce(iso, slash)


def complete_schema(df, table):

    return df.select(*[
        F.col(name).cast(TYPE_MAP[spec[0]]).alias(name)
        if name in df.columns
        else F.lit(None).cast(TYPE_MAP[spec[0]]).alias(name)
        for name, spec in SCHEMA[table]["columns"].items()
    ])


def prepare_event_base(raw, dataset, person_map):

    base = (
        raw
        .withColumn("_dataset_id", F.lit(dataset["dataset_id"]))
        .withColumn("_person_key", text(raw, "person_source_value"))
        .withColumn("_record_key", text(raw, "source_record_id"))
    )

    # Missing record IDs are already invalid.
    # Exclude them from the duplicate detection window.
    with_id = (
        base.filter(F.col("_record_key").isNotNull())
        .withColumn(
            "_record_count",
            F.count("*").over(
                Window.partitionBy("_record_key")
            ),
        )
    )

    without_id = (
        base.filter(F.col("_record_key").isNull())
        .withColumn(
            "_record_count",
            F.lit(0).cast("long"),
        )
    )

    # The stage has already verified person_map uniqueness.
    # Count duplicate source keys before the single person join.
    base = with_id.unionByName(without_id).join(
        person_map, "_person_key", "left"
    )

    return base.withColumn(
        "_common_error",
        F.when(
            F.col("_record_key").isNull(),
            "MISSING_SOURCE_RECORD_ID",
        )
        .when(
            F.col("_record_count") > 1,
            "DUPLICATE_SOURCE_RECORD_ID",
        )
        .when(
            F.col("person_id").isNull(),
            "PERSON_NOT_AVAILABLE",
        ),
    )


def condition_candidates(base, dataset):

    code = text(base, "condition_code")
    override_raw = text(base, "condition_concept_id")
    override = integer(base, "condition_concept_id")

    start = parse_date(base, dataset, "event_date")
    end = parse_date(base, dataset, "condition_end_date")

    # Preserve the existing project's local concept mapping.
    concept_map = F.create_map(*[
        F.lit(value) for value in [
            "I500", 2000000111,
            "I501", 2000000112,
            "I509", 2000000113,
            "I110", 2000000114,
            "I130", 2000000115,
        ]
    ])

    normalized = F.regexp_replace(
        F.upper(code), r"\.", ""
    )

    error = F.coalesce(
        F.col("_common_error"),

        F.when(start.isNull(), "INVALID_CONDITION_START_DATE"),

        F.when(
            override_raw.isNotNull() & override.isNull(),
            "INVALID_CONDITION_CONCEPT_ID",
        ),

        F.when(
            text(base, "condition_end_date").isNotNull() &
            end.isNull(),
            "INVALID_CONDITION_END_DATE",
        ),
    )

    return base.filter(
        code.isNotNull() | override_raw.isNotNull()
    ).select(
        "_dataset_id",
        "_record_key",
        "_person_key",
        F.lit("condition").alias("_slot"),
        error.alias("reason_code"),
        "person_id",

        F.coalesce(
            override,
            F.element_at(concept_map, normalized),
            F.lit(0),
        ).alias("condition_concept_id"),

        start.alias("condition_start_date"),
        end.alias("condition_end_date"),

        F.lit(0).alias("condition_type_concept_id"),

        F.substring(
            code, 1, 50
        ).alias("condition_source_value"),
    )


def measurement_candidates(base, dataset):

    entries = []

    for item in dataset["measurements"]:

        slot = item["slot"]

        raw_value = text(base, slot)
        low_text = text(base, item.get("range_low_slot"))
        high_text = text(base, item.get("range_high_slot"))
        unit_text = text(base, item.get("unit_col_slot"))

        entries.append(F.struct(
            F.lit(slot).alias("slot"),
            F.lit(item["label"]).alias("label"),

            raw_value.alias("raw_value"),

            number(base, slot).alias("value"),

            F.coalesce(
                unit_text,
                F.lit(item["unit"]),
            ).alias("unit"),

            number(
                base, item.get("range_low_slot")
            ).alias("range_low"),

            number(
                base, item.get("range_high_slot")
            ).alias("range_high"),

            (
                raw_value.isNotNull() |
                low_text.isNotNull() |
                high_text.isNotNull() |
                unit_text.isNotNull()
            ).alias("present"),
        ))

    if not entries:
        raise RuntimeError("No executable measurement mapping")

    date = parse_date(base, dataset, "event_date")

    return (
        base.select(
            "_dataset_id",
            "_record_key",
            "_person_key",
            "_common_error",
            "person_id",
            date.alias("_measurement_date"),
            F.explode(F.array(*entries)).alias("m"),
        )
        .filter(F.col("m.present"))
        .select(
            "_dataset_id",
            "_record_key",
            "_person_key",

            F.col("m.slot").alias("_slot"),

            F.coalesce(
                F.col("_common_error"),
                F.when(
                    F.col("_measurement_date").isNull(),
                    "INVALID_MEASUREMENT_DATE",
                ),
            ).alias("reason_code"),

            "person_id",

            F.lit(0).alias("measurement_concept_id"),

            F.col("_measurement_date").alias("measurement_date"),

            F.lit(0).alias("measurement_type_concept_id"),

            F.col("m.value").alias("value_as_number"),

            F.col("m.label").alias("measurement_source_value"),

            F.substring(
                F.col("m.unit"), 1, 50
            ).alias("unit_source_value"),

            F.substring(
                F.col("m.raw_value"), 1, 50
            ).alias("value_source_value"),

            F.col("m.range_low").alias("range_low"),
            F.col("m.range_high").alias("range_high"),
        )
    )


def drug_candidates(base, dataset):

    code = text(base, "drug_code")
    days_raw = text(base, "drug_days_supply")
    days = integer(base, "drug_days_supply")

    start = parse_date(base, dataset, "drug_start_date")

    supplied_end = parse_date(
        base, dataset, "drug_end_date"
    )

    end_raw = text(base, "drug_end_date")

    # Only derive an end date from an explicit, valid duration.
    safe_days = F.when(
        (days > 0) &
        (
            days - 1 <= F.datediff(
                F.lit("9999-12-31").cast("date"), start
            )
        ),
        days - 1,
    )

    end = F.when(
        end_raw.isNull(),
        F.date_add(start, safe_days),
    ).otherwise(supplied_end)

    error = F.coalesce(
        F.col("_common_error"),

        F.when(
            code.isNull(),
            "MISSING_DRUG_CODE",
        ),

        F.when(
            start.isNull(),
            "INVALID_DRUG_START_DATE",
        ),

        F.when(
            days_raw.isNotNull() & days.isNull(),
            "INVALID_DRUG_DAYS_SUPPLY",
        ),

        F.when(
            end.isNull(),
            "INVALID_OR_MISSING_DRUG_END_DATE",
        ),
    )

    present = (
        code.isNotNull() |
        text(base, "drug_start_date").isNotNull() |
        end_raw.isNotNull() |
        days_raw.isNotNull()
    )

    return base.filter(present).select(
        "_dataset_id",
        "_record_key",
        "_person_key",
        F.lit("drug").alias("_slot"),
        error.alias("reason_code"),
        "person_id",

        F.lit(0).alias("drug_concept_id"),

        start.alias("drug_exposure_start_date"),
        end.alias("drug_exposure_end_date"),

        F.lit(0).alias("drug_type_concept_id"),

        days.alias("days_supply"),

        F.substring(
            code, 1, 50
        ).alias("drug_source_value"),
    )


BUILDERS = {
    "condition_occurrence": condition_candidates,
    "measurement": measurement_candidates,
    "drug_exposure": drug_candidates,
}


def split_and_index(spark, candidates, table):

    valid = candidates.filter(
        F.col("reason_code").isNull()
    )

    quarantine = (
        candidates.filter(F.col("reason_code").isNotNull())
        .select(
            "_dataset_id",
            "_record_key",
            "_person_key",
            "_slot",
            "reason_code",
        )
        .withColumn("target_table", F.lit(table))
    )

    keys = [
        "_dataset_id",
        "_record_key",
        "_slot",
    ]

    accepted = F.col("reason_code").isNull()

    stats = candidates.agg(
        F.count("*").alias("candidate_count"),
        F.count(
            F.when(accepted, 1)
        ).alias("accepted_count"),
        F.countDistinct(
            F.when(
                accepted,
                F.struct(*[F.col(key) for key in keys]),
            )
        ).alias("unique_count"),
    ).first()

    count = stats["accepted_count"]

    if count > 2147483647:
        raise RuntimeError("OMOP event ID range exceeded")

    if stats["unique_count"] != count:
        raise RuntimeError("Duplicate event identity")

    # Uniqueness was verified by the aggregation above.
    unique_keys = valid.select(*keys)

    indexed = (
        unique_keys.orderBy(*keys)
        .rdd
        .map(lambda row: tuple(row))
        .zipWithIndex()
        .map(lambda item: (*item[0], item[1] + 1))
    )

    pk = SCHEMA[table]["primary_key"]

    key_map = spark.createDataFrame(
        indexed,
        "_dataset_id STRING, "
        "_record_key STRING, "
        "_slot STRING, "
        f"{pk} INT",
    ).persist(StorageLevel.MEMORY_AND_DISK)

    cdm = complete_schema(
        valid.join(key_map, keys, "inner"),
        table,
    )

    return {
        "cdm": cdm,
        "key_map": key_map,
        "quarantine": quarantine,
        "candidate_count": stats["candidate_count"],
        "accepted_count": count,
    }


def build_events(
    spark, plan, person_map, source_cache=None
):

    frames = {table: [] for table in EVENT_TABLES}

    bases = []

    for dataset in executable_datasets(plan):

        targets = (
            set(dataset["tables"]) & set(EVENT_TABLES)
        )

        if not targets:
            continue

        raw = (
            source_cache.read(dataset)
            if source_cache is not None
            else read_mapped_dataset(spark, dataset)
        )

        base = prepare_event_base(
            raw, dataset, person_map
        ).persist(StorageLevel.MEMORY_AND_DISK)

        bases.append(base)

        if base.count() != dataset["source"]["total_rows"]:
            raise RuntimeError("Event source row count mismatch")

        for table in EVENT_TABLES:

            if table in targets:
                frames[table].append(
                    BUILDERS[table](base, dataset)
                )

    results = {}

    for table in EVENT_TABLES:

        if not frames[table]:
            continue

        candidates = reduce(
            lambda left, right: left.unionByName(right),
            frames[table],
        ).persist(StorageLevel.MEMORY_AND_DISK)

        results[table] = split_and_index(
            spark, candidates, table
        )

        results[table]["candidates"] = candidates

    return results, bases
