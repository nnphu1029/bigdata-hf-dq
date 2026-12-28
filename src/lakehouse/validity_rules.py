from pyspark.sql import functions as F


def nonfinite(name):
    return (
        F.isnan(F.col(name))
        |
        (F.col(name) == float("inf"))
        |
        (F.col(name) == float("-inf"))
    )


def run_validity_rules(tables, emit):

    m = tables["measurement"]
    d = tables["drug_exposure"]

    # 1. MEASUREMENT_RESULT_CONFLICT
    emit(
        "MEASUREMENT_RESULT_CONFLICT",
        "measurement",
        m.filter(
            F.col("value_as_number").isNotNull()
            &
            F.col("value_as_concept_id").isNotNull()
        ).withColumn(
            "value_as_number",
            F.col("value_as_number").cast("string")
        ),
        [
            "value_as_number",
            "value_as_concept_id"
        ]
    )

    # 2. MEASUREMENT_RANGE_ORDER
    emit(
        "MEASUREMENT_RANGE_ORDER",
        "measurement",
        m.filter(
            F.col("range_low") > F.col("range_high")
        )
        .withColumn("range_low", F.col("range_low").cast("string"))
        .withColumn("range_high", F.col("range_high").cast("string")),
        [
            "range_low",
            "range_high"
        ]
    )

    # 3. MEASUREMENT_NONFINITE_VALUE
    invalid_measurements = (
        m.filter(
            nonfinite("value_as_number")
            |
            nonfinite("range_low")
            |
            nonfinite("range_high")
        )
        .withColumn(
            "value_as_number_text",
            F.col("value_as_number").cast("string")
        )
        .withColumn(
            "range_low_text",
            F.col("range_low").cast("string")
        )
        .withColumn(
            "range_high_text",
            F.col("range_high").cast("string")
        )
    )

    emit(
        "MEASUREMENT_NONFINITE_VALUE",
        "measurement",
        invalid_measurements,
        [
            "measurement_source_value",
            "value_as_number_text",
            "range_low_text",
            "range_high_text"
        ]
    )

    # 4. DRUG_NONFINITE_QUANTITY
    emit(
        "DRUG_NONFINITE_QUANTITY",
        "drug_exposure",
        d.filter(
            nonfinite("quantity")
        ).withColumn(
            "quantity_text",
            F.col("quantity").cast("string")
        ),
        ["quantity_text"]
    )

    # 5. DRUG_NEGATIVE_DAYS_SUPPLY
    emit(
        "DRUG_NEGATIVE_DAYS_SUPPLY",
        "drug_exposure",
        d.filter(F.col("days_supply") < 0),
        ["days_supply"]
    )

    # 6. DRUG_NEGATIVE_REFILLS
    emit(
        "DRUG_NEGATIVE_REFILLS",
        "drug_exposure",
        d.filter(F.col("refills") < 0),
        ["refills"]
    )
