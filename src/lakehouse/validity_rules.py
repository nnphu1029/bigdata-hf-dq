from pyspark.sql import functions as F


def nonfinite(name):
    return (
        F.isnan(F.col(name))
        | (F.col(name) == float("inf"))
        | (F.col(name) == float("-inf"))
    )


def run_validity_rules(tables, emit, emit_row=None):

    def report(rule, table, predicate, evidence):
        if emit_row is not None:
            emit_row(rule, table, predicate, evidence)
            return

        # Backward-compatible execution.
        df = tables[table].filter(predicate)

        for name, expression in evidence:
            df = df.withColumn(name, expression)

        emit(
            rule,
            table,
            df,
            [name for name, _ in evidence],
        )

    col = F.col

    report(
        "MEASUREMENT_RESULT_CONFLICT",
        "measurement",
        col("value_as_number").isNotNull()
        & col("value_as_concept_id").isNotNull(),
        [
            ("value_as_number", col("value_as_number").cast("string")),
            ("value_as_concept_id", col("value_as_concept_id")),
        ],
    )

    report(
        "MEASUREMENT_RANGE_ORDER",
        "measurement",
        col("range_low") > col("range_high"),
        [
            ("range_low", col("range_low").cast("string")),
            ("range_high", col("range_high").cast("string")),
        ],
    )

    report(
        "MEASUREMENT_NONFINITE_VALUE",
        "measurement",
        nonfinite("value_as_number")
        | nonfinite("range_low")
        | nonfinite("range_high"),
        [
            ("measurement_source_value", col("measurement_source_value")),
            ("value_as_number_text", col("value_as_number").cast("string")),
            ("range_low_text", col("range_low").cast("string")),
            ("range_high_text", col("range_high").cast("string")),
        ],
    )

    report(
        "DRUG_NONFINITE_QUANTITY",
        "drug_exposure",
        nonfinite("quantity"),
        [
            ("quantity_text", col("quantity").cast("string"))
        ],
    )

    report(
        "DRUG_NEGATIVE_DAYS_SUPPLY",
        "drug_exposure",
        col("days_supply") < 0,
        [
            ("days_supply", col("days_supply"))
        ],
    )

    report(
        "DRUG_NEGATIVE_REFILLS",
        "drug_exposure",
        col("refills") < 0,
        [
            ("refills", col("refills"))
        ],
    )
