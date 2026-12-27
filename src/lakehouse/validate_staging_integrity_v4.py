"""Read-only structural integrity validation for OMOP staging."""

from pyspark import StorageLevel
from pyspark.sql import functions as F

from validation_contract_v4 import SCHEMA


def count_if(condition):

    return F.count(
        F.when(condition, F.lit(1))
    )


def profile_table(frame, table, expected_rows):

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

    return {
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
        .select("person_id")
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
            )

            if table != "person":

                orphan_count = validate_foreign_keys(
                    frames[table],
                    person_keys,
                )

                result["orphan_person_fk"] = orphan_count

                result["checks"]["person_fk"] = (
                    orphan_count == 0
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
