"""Batch-scoped multi-dataset OMOP person harmonization."""

from functools import reduce

from pyspark import StorageLevel
from pyspark.sql import functions as F

from spark_mapping_v4 import (
    executable_datasets,
    read_mapped_dataset,
)


def gender_concept(column, preset):

    value = F.lower(F.trim(column.cast("string")))

    if preset == "NUM_0_1":
        male = ["1", "1.0"]
        female = ["0", "0.0"]

    elif preset == "NUM_1_2":
        male = ["1", "1.0"]
        female = ["2", "2.0"]

    elif preset == "M_F":
        male = ["m", "male"]
        female = ["f", "female"]

    elif preset == "NAM_NU":
        male = ["nam"]
        female = ["nu", "nữ"]

    elif preset == "AUTO":
        male = ["nam", "m", "male", "1", "1.0"]
        female = ["nu", "nữ", "f", "female", "2", "2.0"]

    else:
        raise ValueError(f"Unsupported gender preset: {preset}")

    return (
        F.when(value.isin(*male), 8507)
        .when(value.isin(*female), 8532)
        .otherwise(0)
        .cast("int")
    )


def prepare_candidates(raw, dataset):

    required = {
        "person_source_value",
        "gender",
        "year_of_birth",
    }

    if not required.issubset(raw.columns):
        raise ValueError("Person mapping is incomplete")

    record_key = (
        F.col("source_record_id").cast("string")
        if "source_record_id" in raw.columns
        else F.lit(None).cast("string")
    )

    result = raw.select(
        F.lit(dataset["dataset_id"]).alias("dataset_id"),

        record_key.alias("source_record_id"),

        F.trim(
            F.col("person_source_value").cast("string")
        ).alias("_person_key"),

        F.trim(
            F.col("year_of_birth").cast("string")
        ).alias("_year_text"),

        F.col("gender").cast("string").alias("_gender_raw"),

        gender_concept(
            F.col("gender"),
            dataset["gender_map"],
        ).alias("_gender_id"),
    )

    result = result.withColumn(
        "_year",
        F.when(
            F.col("_year_text").rlike(r"^[0-9]+(\.0+)?$"),
            F.expr(
                "try_cast(regexp_replace("
                "_year_text, '[.]0+$', '') AS INT)"
            ),
        ),
    )

    return result.withColumn(
        "reason_code",
        F.when(
            F.col("_person_key").isNull() |
            (F.length("_person_key") == 0),
            F.lit("MISSING_PERSON_KEY"),
        )
        .when(
            F.length("_person_key") > 50,
            F.lit("PERSON_KEY_TOO_LONG"),
        )
        .when(
            F.col("_year").isNull() |
            (F.col("_year") <= 0),
            F.lit("INVALID_YEAR_OF_BIRTH"),
        ),
    )


def build_person(spark, candidates):

    valid = candidates.filter(
        F.col("reason_code").isNull()
    )

    invalid = candidates.filter(
        F.col("reason_code").isNotNull()
    )

    known_gender = F.when(
        F.col("_gender_id") != 0,
        F.col("_gender_id"),
    )

    grouped = (
        valid.groupBy("_person_key")
        .agg(
            F.min("_year").alias("_year_min"),
            F.max("_year").alias("_year_max"),
            F.min(known_gender).alias("_gender_min"),
            F.max(known_gender).alias("_gender_max"),
            F.min(
                F.when(
                    F.col("_gender_id") != 0,
                    F.col("_gender_raw"),
                )
            ).alias("_known_gender_raw"),
            F.min("_gender_raw").alias("_any_gender_raw"),
            F.count("*").alias("_observations"),
        )
        .withColumn(
            "_conflict",
            (F.col("_year_min") != F.col("_year_max")) |
            F.coalesce(
                F.col("_gender_min") != F.col("_gender_max"),
                F.lit(False),
            ),
        )
        .persist(StorageLevel.MEMORY_AND_DISK)
    )

    conflicts = grouped.filter(F.col("_conflict"))

    accepted = grouped.filter(~F.col("_conflict"))

    conflict_rows = (
        valid.join(
            conflicts.select("_person_key"),
            "_person_key",
            "inner",
        )
        .withColumn(
            "reason_code",
            F.lit("PERSON_DEMOGRAPHIC_CONFLICT"),
        )
    )

    quarantine_columns = [
        "dataset_id",
        "source_record_id",
        "_person_key",
        "reason_code",
    ]

    quarantine = (
        invalid.select(*quarantine_columns)
        .unionByName(
            conflict_rows.select(*quarantine_columns)
        )
    )

    accepted_stats = accepted.agg(
        F.count("*").alias("persons"),
        F.sum("_observations").alias("observations"),
    ).first()

    accepted_count = accepted_stats["persons"]

    if accepted_count > 2147483647:
        raise RuntimeError("Person ID exceeds OMOP integer range")

    # Distributed sort and indexing, without collecting patient keys
    # into the driver or using an unpartitioned SQL window.
    indexed = (
        accepted.select("_person_key")
        .orderBy("_person_key")
        .rdd
        .map(lambda row: row[0])
        .zipWithIndex()
        .map(lambda item: (item[0], item[1] + 1))
    )

    person_map = spark.createDataFrame(
        indexed,
        "_person_key STRING, person_id INT",
    ).persist(StorageLevel.MEMORY_AND_DISK)

    patients = accepted.join(
        person_map,
        "_person_key",
        "inner",
    )

    person = patients.select(
        "person_id",

        F.coalesce(
            F.col("_gender_min"),
            F.lit(0),
        ).cast("int").alias("gender_concept_id"),

        F.col("_year_min").cast("int").alias("year_of_birth"),

        F.lit(None).cast("int").alias("month_of_birth"),
        F.lit(None).cast("int").alias("day_of_birth"),
        F.lit(None).cast("timestamp").alias("birth_datetime"),

        F.lit(0).cast("int").alias("race_concept_id"),
        F.lit(0).cast("int").alias("ethnicity_concept_id"),

        F.lit(None).cast("int").alias("location_id"),
        F.lit(None).cast("int").alias("provider_id"),
        F.lit(None).cast("int").alias("care_site_id"),

        F.col("_person_key").alias("person_source_value"),

        F.substring(
            F.coalesce(
                F.col("_known_gender_raw"),
                F.col("_any_gender_raw"),
            ),
            1,
            50,
        ).alias("gender_source_value"),

        F.lit(None).cast("int").alias("gender_source_concept_id"),
        F.lit(None).cast("string").alias("race_source_value"),
        F.lit(None).cast("int").alias("race_source_concept_id"),
        F.lit(None).cast("string").alias("ethnicity_source_value"),
        F.lit(None).cast("int").alias("ethnicity_source_concept_id"),
    )

    return {
        "person": person,
        "person_map": person_map,
        "quarantine": quarantine,
        "accepted": accepted,
        "accepted_observations": (
            accepted_stats["observations"] or 0
        ),
        "grouped": grouped,
    }


def load_person_candidates(spark, plan, source_cache=None):

    frames = []
    expected = {}

    for dataset in executable_datasets(plan, "person"):

        raw = (
            source_cache.read(dataset)
            if source_cache is not None
            else read_mapped_dataset(spark, dataset)
        )

        frames.append(
            prepare_candidates(raw, dataset)
        )

        expected[dataset["dataset_id"]] = (
            dataset["source"]["total_rows"]
        )

    if not frames:
        raise RuntimeError("No executable person dataset")

    candidates = reduce(
        lambda left, right: left.unionByName(right),
        frames,
    ).persist(StorageLevel.MEMORY_AND_DISK)

    actual = {
        row["dataset_id"]: row["count"]
        for row in candidates.groupBy("dataset_id").count().collect()
    }

    if actual != expected:
        candidates.unpersist()
        raise RuntimeError("Person source row count mismatch")

    return candidates
