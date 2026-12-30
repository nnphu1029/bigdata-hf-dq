"""Grouped execution of independent row-level DQ rules."""

from pyspark.sql import functions as F


def build_row_findings(
    df, table_name, pk, date_col, rules, catalog,
    batch_id, dq_run_id, publication_sha256,
):
    event_time = (F.col(date_col).cast("timestamp") if date_col
                  else F.lit(None).cast("timestamp"))

    if table_name == "measurement":
        event_time = F.coalesce(
            F.col("measurement_datetime"),
            event_time,
        )

    entries = []

    for entry in rules:
        rule_id, predicate, evidence = entry[:3]
        timestamp = entry[3] if len(entry) == 4 else None
        rule = catalog[rule_id]

        entries.append(
            F.when(
                predicate,
                F.struct(
                    F.lit(rule_id).alias("rule_id"),
                    F.lit(rule["category"]).alias("category"),
                    F.lit(rule["severity"]).alias("severity"),
                    F.lit(rule["scope"]).alias("scope"),
                    (event_time if timestamp is None else timestamp.cast("timestamp"))
                    .alias("event_timestamp"),
                    F.to_json(
                        F.struct(*[
                            expr.alias(name)
                            for name, expr in evidence
                        ]),
                        {"ignoreNullFields": "false"},
                    ).alias("evidence_json"),
                ),
            )
        )

    findings = df.select(
        F.col(pk).cast("string").alias("record_id"),
        "person_id",
        F.explode(
            F.filter(
                F.array(*entries),
                lambda item: item.isNotNull(),
            )
        ).alias("_finding"),
    )

    return findings.select(
        F.lit(batch_id).alias("batch_id"),
        F.lit(dq_run_id).alias("dq_run_id"),
        F.lit(publication_sha256).alias("publication_sha256"),
        F.lit("SPARK_SQL").alias("engine"),
        F.col("_finding.rule_id").alias("rule_id"),
        F.col("_finding.category").alias("category"),
        F.col("_finding.severity").alias("severity"),
        F.col("_finding.scope").alias("scope"),
        F.lit(table_name.upper()).alias("table_name"),
        "record_id",
        "person_id",
        F.col("_finding.event_timestamp").alias("event_timestamp"),
        F.col("_finding.evidence_json").alias("evidence_json"),
        F.current_timestamp().alias("detected_at"),
    )


def shuffle_partitions(rows, parallelism):
    """Initial DQ rule partitions; AQE coalesces smaller exchanges."""
    if rows < 0 or parallelism < 1:
        raise ValueError("Invalid shuffle sizing inputs")
    base = max(2, min(8, parallelism))
    return max(base, min(512, (rows + 99999) // 100000))
