from functools import reduce
from pyspark.sql import functions as F


def source_key(concept_col, source_col, lowercase=True):

    value = F.trim(F.col(source_col))

    if lowercase:
        value = F.lower(value)

    return F.when(
        F.coalesce(F.col(concept_col), F.lit(0)) == 0,
        F.when(value != "", value)
    )


def find_duplicates(df, pk, keys):

    groups = (
        df.groupBy(*keys)
        .agg(
            F.count("*").alias("duplicate_count"),
            F.sort_array(
                F.collect_list(pk)
            ).alias("duplicate_record_ids")
        )
        .filter(F.col("duplicate_count") > 1)
    )

    condition = reduce(
        lambda a, b: a & b,
        [
            F.col(f"r.{key}").eqNullSafe(F.col(f"g.{key}"))
            for key in keys
        ]
    )

    return (
        df.alias("r")
        .join(groups.alias("g"), condition, "inner")
        .select(
            "r.*",
            "g.duplicate_count",
            "g.duplicate_record_ids"
        )
    )


def run_duplicate_rules(tables, emit):

    condition = tables["condition_occurrence"].withColumn(
        "_condition_source_key",
        source_key(
            "condition_concept_id",
            "condition_source_value"
        )
    )

    condition_keys = [
        "person_id",
        "_condition_source_key",
        "condition_concept_id",
        "condition_start_date",
        "condition_start_datetime",
        "condition_end_date",
        "condition_end_datetime",
        "condition_type_concept_id",
        "condition_status_concept_id"
    ]

    emit(
        "CONDITION_DUPLICATE_CANDIDATE",
        "condition_occurrence",
        find_duplicates(
            condition,
            "condition_occurrence_id",
            condition_keys
        ),
        condition_keys + [
            "duplicate_count",
            "duplicate_record_ids"
        ]
    )

    measurement = (
        tables["measurement"]
        .withColumn(
            "_measurement_source_key",
            source_key(
                "measurement_concept_id",
                "measurement_source_value"
            )
        )
        .withColumn(
            "_unit_source_key",
            source_key(
                "unit_concept_id",
                "unit_source_value",
                lowercase=False
            )
        )
    )

    measurement_keys = [
        "person_id",
        "_measurement_source_key",
        "_unit_source_key",
        "measurement_concept_id",
        "measurement_date",
        "measurement_datetime",
        "measurement_type_concept_id",
        "operator_concept_id",
        "value_as_number",
        "value_as_concept_id",
        "unit_concept_id"
    ]

    emit(
        "MEASUREMENT_DUPLICATE_CANDIDATE",
        "measurement",
        find_duplicates(
            measurement,
            "measurement_id",
            measurement_keys
        ),
        measurement_keys + [
            "duplicate_count",
            "duplicate_record_ids"
        ]
    )

    drug = tables["drug_exposure"].withColumn(
        "_drug_source_key",
        source_key(
            "drug_concept_id",
            "drug_source_value"
        )
    )

    drug_keys = [
        "person_id",
        "_drug_source_key",
        "drug_concept_id",
        "drug_exposure_start_date",
        "drug_exposure_start_datetime",
        "drug_exposure_end_date",
        "drug_exposure_end_datetime",
        "drug_type_concept_id",
        "route_concept_id",
        "quantity",
        "days_supply",
        "refills"
    ]

    emit(
        "DRUG_DUPLICATE_CANDIDATE",
        "drug_exposure",
        find_duplicates(
            drug,
            "drug_exposure_id",
            drug_keys
        ),
        drug_keys + [
            "duplicate_count",
            "duplicate_record_ids"
        ]
    )
