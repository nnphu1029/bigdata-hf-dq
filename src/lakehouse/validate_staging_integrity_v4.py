"""Read-only structural integrity validation for OMOP staging."""

from pyspark import StorageLevel
from pyspark.sql import functions as F

from validation_contract_v4 import SCHEMA
from vocabulary_resolver import DEFAULT_PATH


def count_if(condition):

    return F.count(
        F.when(condition, F.lit(1))
    )


def profile_table(frame, table, expected_rows, person_keys=None):

    schema = SCHEMA[table]
    pk = schema["primary_key"]
    columns = schema["columns"]

    required = [
        name
        for name, spec in columns.items()
        if spec[2] is False
    ]

    bounded_strings = {
        name: spec[1]
        for name, spec in columns.items()
        if spec[0] == "character varying"
        and spec[1] is not None
    }

    expressions = [
        F.count(F.lit(1)).alias("rows"),

        F.countDistinct(
            F.col(pk)
        ).alias("distinct_pk"),

        count_if(
            F.col(pk).isNull()
        ).alias("null_pk"),

        count_if(
            F.col(pk) <= 0
        ).alias("nonpositive_pk"),

        # Reference every column to prevent a count-only
        # metadata query or unnecessary column pruning.
        F.min(
            F.xxhash64(
                *[F.col(name) for name in columns]
            )
        ).alias("_read_probe"),
    ]

    for name in required:

        expressions.append(
            count_if(
                F.col(name).isNull()
            ).alias(f"null__{name}")
        )

    for name, limit in bounded_strings.items():

        expressions.append(
            count_if(
                F.length(F.col(name)) > limit
            ).alias(f"length__{name}")
        )

    if person_keys is not None:
        # validate_integrity supplies the distinct person keys.
        frame = frame.join(
            person_keys.withColumn("_fk_found", F.lit(1)),
            "person_id", "left",
        )
        expressions.append(
            count_if(F.col("_fk_found").isNull()).alias("orphan_fk")
        )

    stats = frame.agg(
        *expressions
    ).first().asDict()

    rows = stats["rows"]

    duplicate_pk_rows = (
        rows
        - stats["null_pk"]
        - stats["distinct_pk"]
    )

    required_nulls = {
        name: stats[f"null__{name}"]
        for name in required
    }

    length_violations = {
        name: stats[f"length__{name}"]
        for name in bounded_strings
    }

    checks = {
        "row_count": rows == expected_rows,
        "primary_key_not_null": stats["null_pk"] == 0,
        "primary_key_unique": duplicate_pk_rows == 0,
        "primary_key_positive": stats["nonpositive_pk"] == 0,
        "required_fields_not_null": (
            not any(required_nulls.values())
        ),
        "string_lengths": (
            not any(length_violations.values())
        ),
    }

    result = {
        "expected_rows": expected_rows,
        "actual_rows": rows,
        "distinct_primary_keys": stats["distinct_pk"],
        "null_primary_keys": stats["null_pk"],
        "duplicate_primary_key_rows": duplicate_pk_rows,
        "nonpositive_primary_keys": stats["nonpositive_pk"],
        "required_nulls": required_nulls,
        "length_violations": length_violations,
        "data_scan_completed": True,
        "checks": checks,
    }

    if person_keys is not None:
        result["orphan_person_fk"] = stats["orphan_fk"]
        result["checks"]["person_fk"] = stats["orphan_fk"] == 0

    return result


def validate_foreign_keys(frame, person_keys):

    return (
        frame.select("person_id")
        .join(
            person_keys,
            on="person_id",
            how="left_anti",
        )
        .count()
    )


def validate_integrity(frames, contract):

    results = {}
    failures = []

    person_keys = (
        frames["person"]
        .select("person_id").distinct()
        .persist(StorageLevel.MEMORY_AND_DISK)
    )

    try:

        # Validate person before dependent event tables.
        tables = ["person"] + sorted(
            set(contract["tables"]) - {"person"}
        )

        for table in tables:

            result = profile_table(
                frames[table],
                table,
                contract["tables"][table],
                person_keys=person_keys if table != "person" else None,
            )

            passed = all(
                result["checks"].values()
            )

            result["status"] = (
                "PASS" if passed else "FAIL"
            )

            results[table] = result

            if not passed:
                failures.append(table)

            print(
                f"[{result['status']}] Integrity: "
                f"{table}, "
                f"rows={result['actual_rows']}, "
                f"duplicate_pk="
                f"{result['duplicate_primary_key_rows']}, "
                f"orphan_fk="
                f"{result.get('orphan_person_fk', 0)}",
                flush=True,
            )

    finally:
        person_keys.unpersist()

    return {
        "status": "FAIL" if failures else "PASS",
        "tables_verified": len(results),
        "total_rows": sum(
            item["actual_rows"]
            for item in results.values()
        ),
        "failed_tables": failures,
        "tables": results,
    }


# Standard concept fields and their expected OMOP domains.
CONCEPT_DOMAINS = {
    "person": {
        "gender_concept_id": "Gender",
        "race_concept_id": "Race",
        "ethnicity_concept_id": "Ethnicity",
    },
    "condition_occurrence": {
        "condition_concept_id": "Condition",
        "condition_type_concept_id": "Type Concept",
        "condition_status_concept_id": "Condition Status",
    },
    "measurement": {
        "measurement_concept_id": "Measurement",
        "measurement_type_concept_id": "Type Concept",
        "unit_concept_id": "Unit",
        "operator_concept_id": "Meas Value Operator",
    },
    "drug_exposure": {
        "drug_concept_id": "Drug",
        "drug_type_concept_id": "Type Concept",
        "route_concept_id": "Route",
        "dose_unit_concept_id": "Unit",
    },
}


def validate_concepts(spark, frames, contract):

    from functools import reduce

    profiles = []
    expected_fields = {}

    for table in sorted(contract["tables"]):

        frame = frames[table]

        fields = [
            name for name in frame.columns
            if name.endswith("_concept_id")
        ]

        expected_fields[table] = fields

        entries = []

        for name in fields:

            domain = CONCEPT_DOMAINS.get(
                table, {}
            ).get(name)

            source = name.endswith(
                "_source_concept_id"
            )

            entries.append(
                F.struct(
                    F.lit(name).alias("field"),
                    F.col(name).cast("int").alias("id"),
                    F.lit(domain).cast("string").alias("domain"),
                    F.lit(source).alias("source"),
                )
            )

        if not entries:
            continue

        profile = (
            frame.select(
                F.explode(F.array(*entries)).alias("c")
            )
            .select("c.*")
            .groupBy(
                "field", "id", "domain", "source"
            )
            .count()
            .withColumn("table", F.lit(table))
        )

        profiles.append(profile)

    if not profiles:
        raise RuntimeError("No concept fields to validate")

    usage = reduce(
        lambda a, b: a.unionByName(b),
        profiles,
    )

    vocabulary = (
        spark.read.format("delta")
        .option("versionAsOf", 0)
        .load(f"{DEFAULT_PATH}/concept")
        .select(
            F.col("concept_id").alias("_vocab_id"),
            F.col("domain_id").alias("_vocab_domain"),
            "standard_concept",
            "invalid_reason",
            "valid_start_date",
            "valid_end_date",
        )
    )

    joined = usage.join(
        vocabulary,
        usage["id"] == vocabulary["_vocab_id"],
        "left",
    )

    active = (
        F.col("invalid_reason").isNull()
        & (F.col("valid_start_date") <= F.current_date())
        & (F.col("valid_end_date") >= F.current_date())
    )

    correct_domain = (
        F.col("domain").isNull()
        | (
            F.col("domain")
            == F.col("_vocab_domain")
        )
    )

    valid_standard = (
        active
        & (F.col("standard_concept") == "S")
        & correct_domain
    )

    classified = joined.withColumn(
        "classification",
        F.when(F.col("id").isNull(), "null")
        .when(F.col("id") == 0, "unmapped")
        .when(F.col("id") < 0, "negative")
        .when(
            F.col("_vocab_id").isNull(),
            "not_found",
        )
        .when(F.col("source"), "valid")
        .when(valid_standard, "valid")
        .otherwise("invalid_standard"),
    )

    counts = (
        classified
        .groupBy("table", "field", "classification")
        .agg(F.sum("count").alias("rows"))
        .collect()
    )

    categories = (
        "null",
        "unmapped",
        "valid",
        "negative",
        "not_found",
        "invalid_standard",
    )

    results = {
        table: {
            name: {
                category: 0
                for category in categories
            }
            for name in fields
        }
        for table, fields in expected_fields.items()
    }

    for row in counts:
        results[row["table"]][row["field"]][
            row["classification"]
        ] = row["rows"]

    invalid_total = 0

    for table, fields in results.items():

        for name, stats in fields.items():

            total = sum(stats.values())

            if total != contract["tables"][table]:
                raise RuntimeError(
                    f"Concept reconciliation failed: "
                    f"{table}.{name}"
                )

            invalid = (
                stats["negative"]
                + stats["not_found"]
                + stats["invalid_standard"]
            )

            populated = total - stats["null"]

            stats["total_rows"] = total
            stats["invalid_rows"] = invalid

            stats["mapped_pct"] = (
                round(100 * stats["valid"] / populated, 2)
                if populated else None
            )

            stats["status"] = (
                "FAIL" if invalid else "PASS"
            )

            invalid_total += invalid

            print(
                f"[{stats['status']}] Concept: "
                f"{table}.{name}, "
                f"valid={stats['valid']}, "
                f"unmapped={stats['unmapped']}, "
                f"null={stats['null']}, "
                f"invalid={invalid}, "
                f"mapped_pct={stats['mapped_pct']}",
                flush=True,
            )

    return {
        "status": "FAIL" if invalid_total else "PASS",
        "vocabulary_path": DEFAULT_PATH,
        "vocabulary_snapshot_version": 0,
        "invalid_concept_occurrences": invalid_total,
        "tables": results,
    }



def validate_lineage(frames, contract):

    results = {}

    def missing(left, right, keys):
        return left.join(
            right.select(*keys).distinct(),
            keys,
            "left_anti",
        ).count()

    def missing_both(left, right, keys):
        # Preserve row multiplicities, including duplicate and NULL keys.
        lhs = left.groupBy(*keys).agg(F.count("*").alias("_left_n"))
        rhs = right.groupBy(*keys).agg(F.count("*").alias("_right_n"))
        counts = lhs.join(rhs, keys, "full_outer").agg(
            F.coalesce(F.sum(F.when(F.col("_right_n").isNull(), F.col("_left_n"))), F.lit(0)).alias("left_only"),
            F.coalesce(F.sum(F.when(F.col("_left_n").isNull(), F.col("_right_n"))), F.lit(0)).alias("right_only"),
        ).first()
        return counts["left_only"], counts["right_only"]

    def profile_keys(frame, required_keys, unique_keys):

        missing_condition = F.lit(False)

        for key in required_keys:
            missing_condition = (
                missing_condition
                | F.col(key).isNull()
                | (F.trim(F.col(key).cast("string")) == "")
            )

        expressions = [
            F.count("*").alias("rows"),
            count_if(missing_condition).alias("missing_keys"),
        ]

        for name, keys in unique_keys.items():

            expressions.append(
                F.countDistinct(
                    F.struct(*[F.col(key) for key in keys])
                ).alias(name)
            )

        stats = frame.agg(*expressions).first().asDict()

        rows = stats["rows"]

        violations = {
            "missing_keys": stats["missing_keys"],
        }

        for name in unique_keys:
            # Match the previous groupBy/count implementation.
            # Struct distinct includes groups containing null keys.
            violations[name] = rows - stats[name]

        return rows, violations

    def record(name, checks, rows):

        passed = all(value == 0 for value in checks.values())

        results[name] = {
            "status": "PASS" if passed else "FAIL",
            "rows": rows,
            "violations": checks,
        }

        print(
            f"[{results[name]['status']}] "
            f"Lineage: {name}, rows={rows}, "
            f"violations={checks}",
            flush=True,
        )

    person = frames["person"].select(
        "person_id",
        F.col("person_source_value").alias("_person_key"),
    )

    person_map = frames["_person_key_map"]

    pair = ["person_id", "_person_key"]

    # Person mapping: one aggregate instead of four actions.
    rows, violations = profile_keys(
        person_map,
        pair,
        {
            "duplicate_person_ids": ["person_id"],
            "duplicate_source_keys": ["_person_key"],
        },
    )

    orphan, absent = missing_both(person_map, person, pair)
    violations.update({
        "orphan_mappings": orphan,
        "missing_mappings": absent,
    })

    record("_person_key_map", violations, rows)

    # Person lineage: one aggregate instead of two actions.
    lineage = frames["_person_lineage"]

    rows, violations = profile_keys(
        lineage,
        ["dataset_id", "_person_key", "person_id"],
        {},
    )

    violations.update({
        "invalid_person_mapping": missing(
            lineage, person_map, pair
        ),
        "persons_without_lineage": missing(
            person, lineage, ["person_id"]
        ),
    })

    record("_person_lineage", violations, rows)

    # Event lineages: one aggregate per artifact.
    for table in sorted(contract["tables"]):

        if table == "person":
            continue

        pk = SCHEMA[table]["primary_key"]
        name = f"_{table}_lineage"

        lineage = frames[name]
        target = frames[table].select(pk)

        identity = [
            "_dataset_id",
            "_record_key",
            "_slot",
        ]

        rows, violations = profile_keys(
            lineage,
            identity + [pk],
            {
                "duplicate_source_identity": identity,
                "duplicate_target_ids": [pk],
            },
        )

        orphan, absent = missing_both(lineage, target, [pk])
        violations.update({
            "orphan_lineage": orphan,
            "targets_without_lineage": absent,
        })

        record(name, violations, rows)

    failed = [
        name for name, result in results.items()
        if result["status"] != "PASS"
    ]

    return {
        "status": "FAIL" if failed else "PASS",
        "failed_artifacts": failed,
        "artifacts": results,
    }


def validate_quarantine(frames, contract):

    frame = frames["_quarantine"]

    valid_tables = sorted(SCHEMA.keys())

    grouped = frame.groupBy("target_table", "reason_code").agg(
        F.count(F.lit(1)).alias("rows"),

        count_if(
            F.col("dataset_id").isNull()
            | (F.trim(F.col("dataset_id")) == "")
        ).alias("missing_dataset_id"),

        count_if(
            F.col("target_table").isNull()
            | ~F.col("target_table").isin(valid_tables)
        ).alias("invalid_target_table"),

        count_if(
            F.col("reason_code").isNull()
            | (F.trim(F.col("reason_code")) == "")
        ).alias("missing_reason_code"),

        count_if(
            F.col("semantic_slot").isNull()
            | (F.trim(F.col("semantic_slot")) == "")
        ).alias("missing_semantic_slot"),

        count_if(
            F.col("source_record_id").isNull()
            | (F.trim(F.col("source_record_id")) == "")
        ).alias("missing_source_record_id"),

    ).orderBy("target_table", "reason_code").collect()

    metrics = ("rows", "missing_dataset_id", "invalid_target_table",
               "missing_reason_code", "missing_semantic_slot", "missing_source_record_id")
    stats = {name: sum(row[name] for row in grouped) for name in metrics}
    groups = [
        {"target_table": row["target_table"], "reason_code": row["reason_code"],
         "count": row["rows"]}
        for row in grouped
    ]

    expected = contract["record_quarantine_count"]

    checks = {
        "row_count": stats["rows"] == expected,
        "dataset_id": stats["missing_dataset_id"] == 0,
        "target_table": stats["invalid_target_table"] == 0,
        "reason_code": stats["missing_reason_code"] == 0,
        "semantic_slot": stats["missing_semantic_slot"] == 0,
        "group_reconciliation": (
            sum(row["count"] for row in groups)
            == expected
        ),
    }

    status = "PASS" if all(checks.values()) else "FAIL"

    print(
        f"[{status}] Quarantine: "
        f"expected={expected}, actual={stats['rows']}, "
        f"checks={checks}",
        flush=True,
    )

    return {
        "status": status,
        "expected_rows": expected,
        "statistics": stats,
        "checks": checks,
        "groups": groups,
    }
