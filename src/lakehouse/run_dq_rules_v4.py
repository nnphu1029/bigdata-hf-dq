import json
import csv
import argparse
from pathlib import Path
from functools import reduce

from spark_session import create_spark_session, finish_spark_session
from pyspark.sql import functions as F
from pyspark import StorageLevel

parser = argparse.ArgumentParser()
parser.add_argument("--plan", default="/execution-plan.json")
parser.add_argument("--disabled-rules", default="")
args = parser.parse_args()

with open(args.plan, encoding="utf-8") as f:
    contract = json.load(f)

batch_id = contract["batch_id"]
dq_run_id = contract["dq_run_id"]
publication_sha256 = contract["publication_sha256"]

output_path = "s3a://silver/" + contract["output_prefix"]

config_dir = Path(__file__).parent / "dq_config"

spark = create_spark_session("MedHarmoniQ-DataQuality", profile="dq")

try:
    spark.sparkContext.setLogLevel("WARN")
    spark.conf.set("spark.sql.adaptive.enabled", "true")
    spark.conf.set("spark.sql.adaptive.coalescePartitions.enabled", "true")
    spark.conf.set("spark.sql.adaptive.skewJoin.enabled", "true")

    # Load rule catalog
    with open(config_dir / "rule_catalog.csv", encoding="utf-8") as f:
        catalog = {
            row["rule_id"]: row
            for row in csv.DictReader(f)
        }

    disabled = set(filter(None, args.disabled_rules.split(",")))
    if not disabled <= set(catalog):
        raise ValueError("Unknown disabled rule")
    for rid in disabled:
        catalog[rid]["enabled"] = "false"

    table_spec = {
        "person": ("person_id", None),
        "condition_occurrence": (
            "condition_occurrence_id", "condition_start_date"
        ),
        "measurement": (
            "measurement_id", "measurement_date"
        ),
        "drug_exposure": (
            "drug_exposure_id", "drug_exposure_start_date"
        )
    }

    tables = {
        name: (
            spark.read.format("delta")
            .option("versionAsOf", contract["artifacts"][name]["version"])
            .load(contract["artifacts"][name]["path"])
            .persist(StorageLevel.MEMORY_AND_DISK)
        )
        for name in table_spec
    }

    issues = []
    executed_rules = set()
    row_batches = {}


    def emit(rule_id, table_name, df, evidence_cols):
        rule = catalog[rule_id]

        if rule["enabled"].strip().lower() not in {
            "true", "1", "yes", "y"
        }:
            return

        pk, date_col = table_spec[table_name]

        event_time = (
            F.col(date_col).cast("timestamp")
            if date_col
            else F.lit(None).cast("timestamp")
        )

        if table_name == "measurement" and rule_id != "CONCEPT_ID_NEGATIVE":
            event_time = F.coalesce(
                F.col("measurement_datetime"),
                event_time
            )


        if rule_id == "CONDITION_DUPLICATE_CANDIDATE":
            event_time = F.coalesce(
                F.col("condition_start_datetime"), event_time
            )

        if rule_id == "DRUG_DUPLICATE_CANDIDATE":
            event_time = F.coalesce(
                F.col("drug_exposure_start_datetime"), event_time
            )


        if "_dq_event_timestamp" in df.columns:
            event_time = F.col("_dq_event_timestamp")

        result = df.select(
            F.lit(batch_id).alias("batch_id"),
            F.lit(dq_run_id).alias("dq_run_id"),
            F.lit(publication_sha256).alias("publication_sha256"),
            F.lit("SPARK_SQL").alias("engine"),
            F.lit(rule_id).alias("rule_id"),
            F.lit(rule["category"]).alias("category"),
            F.lit(rule["severity"]).alias("severity"),
            F.lit(rule["scope"]).alias("scope"),
            F.lit(table_name.upper()).alias("table_name"),
            F.col(pk).cast("string").alias("record_id"),
            F.col("person_id"),
            event_time.alias("event_timestamp"),
            F.to_json(
                F.struct(*[F.col(c) for c in evidence_cols]),
                {"ignoreNullFields": "false"}
            ).alias("evidence_json"),
            F.current_timestamp().alias("detected_at")
        )

        executed_rules.add(rule_id)
        issues.append(result)


    def emit_row(rule_id, table_name, predicate, evidence):

        rule = catalog[rule_id]

        if rule["enabled"].strip().lower() not in {
            "true", "1", "yes", "y"
        }:
            return

        executed_rules.add(rule_id)

        row_batches.setdefault(table_name, []).append(
            (rule_id, predicate, evidence)
        )


    # 1. CONCEPT_ID_NEGATIVE
    for table_name, df in tables.items():

        concept_cols = [
            c for c in df.columns
            if c.endswith("_concept_id")
        ]

        expanded = (
            df.withColumn(
                "_concept",
                F.explode(
                    F.filter(
                        F.array(*[
                            F.struct(
                                F.lit(c).alias("field_name"),
                                F.col(c).alias("concept_id")
                            )
                            for c in concept_cols
                        ]),
                        lambda entry: entry["concept_id"] < 0,
                    )
                )
            )
            .withColumn(
                "field_name", F.col("_concept.field_name")
            )
            .withColumn(
                "concept_id", F.col("_concept.concept_id")
            )
            .filter(F.col("concept_id") < 0)
        )

        emit(
            "CONCEPT_ID_NEGATIVE",
            table_name,
            expanded,
            ["field_name", "concept_id"]
        )


    # 2. CONDITION_DATE_ORDER
    c = tables["condition_occurrence"]

    emit(
        "CONDITION_DATE_ORDER",
        "condition_occurrence",
        c.filter(
            (F.col("condition_end_date") < F.col("condition_start_date"))
            |
            (F.col("condition_end_datetime") <
             F.col("condition_start_datetime"))
        ),
        [
            "condition_start_date",
            "condition_end_date",
            "condition_start_datetime",
            "condition_end_datetime"
        ]
    )


    # 3. DRUG_DATE_ORDER
    d = tables["drug_exposure"]

    emit_row(
        'DRUG_DATE_ORDER',
        'drug_exposure',
        (F.col('drug_exposure_end_date') < F.col('drug_exposure_start_date')) | (F.col('drug_exposure_end_datetime') < F.col('drug_exposure_start_datetime')),
        [(name, F.col(name)) for name in ['drug_exposure_start_date', 'drug_exposure_end_date', 'drug_exposure_start_datetime', 'drug_exposure_end_datetime']],
    )


    # Load measurement configuration on driver
    def load_config(filename):

        with open(config_dir / filename, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            columns = reader.fieldnames

            rows = [
                tuple(row[c] or None for c in columns)
                for row in reader
            ]

        schema = ", ".join(f"`{c}` STRING" for c in columns)

        return spark.createDataFrame(rows, schema)


    definitions = load_config("measurement_definitions.csv")
    unit_map = load_config("unit_mapping.csv")

    definitions = definitions.filter(
        F.lower(F.trim(F.col("is_active"))) == "true"
    )


    def normalize(column):
        return F.lower(F.trim(column))


    def definition_match():
        return (
            (
                F.col("cfg.measurement_concept_id").cast("int")
                == F.col("m.measurement_concept_id")
            )
            |
            (
                normalize(F.col("cfg.measurement_source_value"))
                == normalize(F.col("m.measurement_source_value"))
            )
        )


    m = tables["measurement"]


    # 4. MEASUREMENT_RESULT_MISSING
    numeric_required = definitions.filter(
        F.lower(F.trim(F.col("requires_numeric"))) == "true"
    )

    missing = (
        m.alias("m")
        .join(
            F.broadcast(numeric_required).alias("cfg"),
            definition_match(),
            "left_semi"
        )
        .filter(F.col("value_as_number").isNull())
    )

    emit(
        "MEASUREMENT_RESULT_MISSING",
        "measurement",
        missing,
        [
            "measurement_concept_id",
            "measurement_source_value",
            "value_as_number",
            "value_as_concept_id"
        ]
    )


    # 5. MEASUREMENT_UNIT_UNMAPPED
    unit_required = definitions.filter(
        F.lower(F.trim(F.col("requires_unit"))) == "true"
    )

    if "is_active" in unit_map.columns:
        unit_map = unit_map.filter(
            F.lower(F.trim(F.col("is_active"))) == "true"
        )

    required = (
        m.alias("m")
        .join(
            F.broadcast(unit_required).alias("cfg"),
            definition_match(),
            "left_semi"
        )
        .filter(F.col("value_as_number").isNotNull())
    )

    unit_match = (
        (
            (
                F.col("u.measurement_concept_id").cast("int")
                == F.col("m.measurement_concept_id")
            )
            &
            (
                F.col("u.unit_concept_id").cast("int")
                == F.col("m.unit_concept_id")
            )
        )
        |
        (
            (
                normalize(F.col("u.measurement_source_value"))
                == normalize(F.col("m.measurement_source_value"))
            )
            &
            (
                normalize(F.col("u.source_unit"))
                == normalize(F.col("m.unit_source_value"))
            )
        )
    )

    unmapped = required.alias("m").join(
        F.broadcast(unit_map).alias("u"),
        unit_match,
        "left_anti"
    )

    emit(
        "MEASUREMENT_UNIT_UNMAPPED",
        "measurement",
        unmapped,
        [
            "measurement_concept_id",
            "measurement_source_value",
            "unit_concept_id",
            "unit_source_value"
        ]
    )


    # 6. MEASUREMENT_OUTSIDE_RECORDED_RANGE
    outside_range = m.filter(
        F.col("value_as_number").isNotNull()
        &
        (
            (F.col("value_as_number") < F.col("range_low"))
            |
            (F.col("value_as_number") > F.col("range_high"))
        )
    )

    emit_row(
        'MEASUREMENT_OUTSIDE_RECORDED_RANGE',
        'measurement',
        F.col('value_as_number').isNotNull() & ((F.col('value_as_number') < F.col('range_low')) | (F.col('value_as_number') > F.col('range_high'))),
        [(name, F.col(name)) for name in ['measurement_source_value', 'value_as_number', 'range_low', 'range_high', 'unit_source_value']],
    )



    # Duplicate detection rules
    from duplicate_rules import run_duplicate_rules

    run_duplicate_rules(tables, emit)


    # Validity and consistency rules
    from validity_rules import run_validity_rules

    run_validity_rules(tables, emit, emit_row=emit_row)


    # Remaining OMOP rules
    from remaining_rules import run_remaining_rules

    run_remaining_rules(tables, definitions, emit)

    from row_rule_groups import build_row_findings

    for table_name, rules in row_batches.items():

        pk, date_col = table_spec[table_name]

        findings = build_row_findings(
            tables[table_name],
            table_name,
            pk,
            date_col,
            rules,
            catalog,
            batch_id,
            dq_run_id,
            publication_sha256,
        )

        issues.append(findings)

        print(
            f"GROUPED RULES: {table_name} {len(rules)}"
        )


    # Validate rule coverage against catalog
    expected_rules = {
        rid for rid, rule in catalog.items()
        if rule["enabled"].strip().lower() in {
            "true", "1", "yes", "y"
        }
    }

    missing_rules = expected_rules - executed_rules

    if missing_rules:
        raise RuntimeError(
            f"Missing rules: {sorted(missing_rules)}"
        )

    print(f"RULE COVERAGE: {len(executed_rules)}/{len(expected_rules)}")

    # Combine issues
    if not issues:
        raise RuntimeError("No enabled rules were executed")

    all_issues = reduce(
        lambda a, b: a.unionByName(b),
        issues
    )

    # Persist issues to Delta Lake
    issues_path = f"{output_path}/rule_issues"

    all_issues.write.format("delta").mode("errorifexists").save(
        issues_path
    )

    for df in tables.values():
        df.unpersist()

    saved_issues = spark.read.format("delta").load(issues_path)

    # Include rules with zero violations
    rule_metadata = spark.createDataFrame(
        [
            (
                rid,
                catalog[rid]["category"],
                catalog[rid]["severity"]
            )
            for rid in sorted(executed_rules)
        ],
        "rule_id STRING, category STRING, severity STRING"
    )

    issue_counts = (
        saved_issues.groupBy("rule_id")
        .agg(F.count("*").alias("issue_count"))
    )

    summary = (
        rule_metadata
        .join(F.broadcast(issue_counts), "rule_id", "left")
        .fillna(0, subset=["issue_count"])
        .withColumn("batch_id", F.lit(batch_id))
        .withColumn("dq_run_id", F.lit(dq_run_id))
        .withColumn("publication_sha256", F.lit(publication_sha256))
    )

    summary = summary.persist(StorageLevel.MEMORY_AND_DISK)

    summary.write.format("delta").mode("errorifexists").save(
        f"{output_path}/rule_summary"
    )

    total_issues = summary.agg(
        F.sum("issue_count").alias("total")
    ).first()["total"] or 0

    print(f"RULES EXECUTED: {len(executed_rules)}")
    print(f"TOTAL ISSUES: {total_issues}")
    print("DATA QUALITY RULE ENGINE: SUCCESS")
finally:
    for df in locals().get("tables", {}).values():
        df.unpersist()

    if "summary" in locals():
        summary.unpersist()

    finish_spark_session(spark)
