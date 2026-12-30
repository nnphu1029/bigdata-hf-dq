from functools import reduce
from pyspark.sql import functions as F


def any_of(conditions):
    return reduce(lambda a, b: a | b, conditions)


def run_remaining_rules(tables, definitions, emit,
                        minimum_birth_year=1850, *, emit_row=None, emit_joined=None):

    p = tables["person"]
    m = tables["measurement"]
    d = tables["drug_exposure"]

    def report(rule, table, df, fields, timestamp=None):

        if timestamp is not None:
            df = df.withColumn(
                "_dq_event_timestamp",
                timestamp.cast("timestamp")
            )

        emit(rule, table, df, fields)

    def row(rule, table, predicate, evidence, timestamp=None):
        if emit_row is not None:
            emit_row(rule, table, predicate, evidence, timestamp)
        else:
            df = tables[table].filter(predicate)
            for name, expr in evidence:
                df = df.withColumn(name, expr)
            report(rule, table, df, [name for name, _ in evidence], timestamp)

    def columns(names):
        return [(name, F.col(name)) for name in names]

    year = F.col("year_of_birth")
    month = F.col("month_of_birth")
    day = F.col("day_of_birth")
    valid_year = year.between(1, 9999)
    valid_month = month.between(1, 12)
    safe_year = F.when(valid_year, year)
    safe_month = F.when(valid_month, month)
    current_year = F.year(F.current_date())
    days = F.dayofmonth(F.last_day(F.make_date(safe_year, safe_month, F.lit(1))))
    birth_datetime = F.col("birth_datetime")

    row("PERSON_BIRTH_YEAR_RANGE", "person",
        (year < minimum_birth_year) | (year > current_year),
        [("year_of_birth", year), ("current_year", current_year)])
    row("PERSON_BIRTH_COMPONENTS_INVALID", "person",
        (~month.between(1, 12)) | (~day.between(1, 31))
        | (day.isNotNull() & month.isNull()) | (day > days),
        columns(["month_of_birth", "day_of_birth"]) + [("days_in_birth_month", days)])
    row("PERSON_BIRTH_DATETIME_MISMATCH", "person",
        birth_datetime.isNotNull() & (
            (F.year(birth_datetime) != year) | (F.month(birth_datetime) != month)
            | (F.dayofmonth(birth_datetime) != day)),
        columns(["birth_datetime", "year_of_birth", "month_of_birth", "day_of_birth"]),
        birth_datetime)

    # Conservative earliest possible birth date
    birth_info = p.select(
        "person_id",
        "year_of_birth",
        "month_of_birth",
        "birth_datetime"
    ).withColumn(
        "_earliest_birth_date",
        F.coalesce(
            F.to_date("birth_datetime"),
            F.make_date(
                safe_year,
                F.when(valid_month, month).otherwise(F.lit(1)),
                F.lit(1)
            )
        )
    )

    event_specs = [
        {
            "prefix": "CONDITION",
            "table": "condition_occurrence",
            "concept": "condition_concept_id",
            "dates": [
                "condition_start_date",
                "condition_end_date"
            ],
            "datetimes": [
                "condition_start_datetime",
                "condition_end_datetime"
            ],
            "birth_dates": [
                "condition_start_date",
                "condition_end_date"
            ]
        },
        {
            "prefix": "MEASUREMENT",
            "table": "measurement",
            "concept": "measurement_concept_id",
            "dates": ["measurement_date"],
            "datetimes": ["measurement_datetime"],
            "birth_dates": ["measurement_date"]
        },
        {
            "prefix": "DRUG",
            "table": "drug_exposure",
            "concept": "drug_concept_id",
            "dates": [
                "drug_exposure_start_date",
                "drug_exposure_end_date"
            ],
            "datetimes": [
                "drug_exposure_start_datetime",
                "drug_exposure_end_datetime"
            ],
            "birth_dates": ["drug_exposure_start_date"]
        }
    ]

    # 4-15. Relationship, datetime and temporal rules
    for spec in event_specs:

        prefix = spec["prefix"]
        table = spec["table"]
        dates = spec["dates"]
        datetimes = spec["datetimes"]

        df = tables[table]

        start_date = F.col(dates[0])
        start_datetime = F.col(datetimes[0])

        reference_timestamp = (
            F.coalesce(
                start_datetime,
                start_date.cast("timestamp")
            )
            if prefix == "MEASUREMENT"
            else start_date.cast("timestamp")
        )

        # Both relational checks use the same join. A presence marker
        # distinguishes a missing person from a person with null birth date.
        before = any_of([
            F.col(date) < F.col("_earliest_birth_date")
            for date in spec["birth_dates"]
        ])
        ref_fields = ["person_id", spec["concept"]]
        birth_fields = spec["birth_dates"] + [
            "year_of_birth", "month_of_birth", "birth_datetime"
        ]
        if emit_joined is not None:
            joined = df.join(
                birth_info.withColumn("_dq_person_present", F.lit(True)),
                "person_id", "left",
            )
            emit_joined(table, joined, [
                (f"{prefix}_PERSON_REFERENCE", F.col("_dq_person_present").isNull(),
                 columns(ref_fields), reference_timestamp),
                (f"{prefix}_BEFORE_BIRTH", F.col("_dq_person_present").isNotNull() & before,
                 columns(birth_fields), start_date),
            ])
        else:
            report(f"{prefix}_PERSON_REFERENCE", table,
                   df.join(p.select("person_id"), "person_id", "left_anti"),
                   ref_fields, reference_timestamp)
            report(f"{prefix}_BEFORE_BIRTH", table,
                   df.join(birth_info, "person_id", "inner").filter(before),
                   birth_fields, start_date)

        mismatch = any_of([
            F.to_date(F.col(dt)) != F.col(date)
            for date, dt in zip(dates, datetimes)
        ])
        if prefix == "DRUG":
            mismatch_fields = list(zip(
                ["start_date", "start_datetime", "end_date", "end_datetime"],
                map(F.col, [dates[0], datetimes[0], dates[1], datetimes[1]]),
            ))
        else:
            mismatch_fields = columns(dates + datetimes)
        row(f"{prefix}_DATETIME_MISMATCH", table, mismatch, mismatch_fields, start_datetime)
        row(f"{prefix}_FUTURE_DATE", table,
            any_of([F.col(date) > F.current_date() for date in dates]),
            columns(dates) + [("current_date", F.current_date())], start_date)

    # 16. MEASUREMENT_DEFINITION_UNMAPPED
    definition_match = (
        (
            F.col("cfg.measurement_concept_id").cast("int")
            == F.col("m.measurement_concept_id")
        )
        |
        (
            F.lower(F.trim(F.col("cfg.measurement_source_value")))
            ==
            F.lower(F.trim(F.col("m.measurement_source_value")))
        )
    )

    unmapped = (
        m.filter(F.col("value_as_number").isNotNull())
        .alias("m")
        .join(
            F.broadcast(definitions).alias("cfg"),
            definition_match,
            "left_anti"
        )
    )

    report(
        "MEASUREMENT_DEFINITION_UNMAPPED",
        "measurement",
        unmapped,
        [
            "measurement_concept_id",
            "measurement_source_value",
            "unit_source_value"
        ],
        F.coalesce(
            F.col("measurement_datetime"),
            F.col("measurement_date").cast("timestamp")
        )
    )

    row("DRUG_NEGATIVE_QUANTITY", "drug_exposure",
        F.col("quantity") < 0, columns(["quantity"]))
    inclusive = F.datediff("drug_exposure_end_date", "drug_exposure_start_date") + 1
    difference = F.abs(F.col("days_supply") - inclusive)
    row("DRUG_DURATION_MISMATCH", "drug_exposure",
        F.col("days_supply").isNotNull()
        & (F.col("drug_exposure_end_date") >= F.col("drug_exposure_start_date"))
        & (difference > 1),
        columns(["days_supply"]) + [
            ("inclusive_interval_days", inclusive), ("difference_days", difference)
        ])
