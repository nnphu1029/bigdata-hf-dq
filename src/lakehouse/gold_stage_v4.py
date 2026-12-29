"""Distributed Gold staging and integrity checks."""

from pyspark import StorageLevel

from gold_gate_v4 import require
from validation_contract_v4 import (
    SCHEMA,
    compare_schema,
    expected_schema,
)
from validate_staging_integrity_v4 import profile_table


TABLES = (
    "person",
    "condition_occurrence",
    "measurement",
    "drug_exposure",
)


def write_verified(spark, frame, path, table=None, *,
                   required_keys=None, key=None):

    frame = frame.persist(StorageLevel.MEMORY_AND_DISK)

    try:

        if required_keys is not None:
            require(
                required_keys.join(
                    frame.select(key), key, "left_anti"
                ).limit(1).count() == 0,
                f"Missing Gold lineage: {key}",
            )

        count = frame.count()

        frame.write.format("delta").mode(
            "errorifexists"
        ).save(path)

        saved = (
            spark.read.format("delta")
            .option("versionAsOf", 0)
            .load(path)
        )

        require(
            saved.schema.simpleString()
            == frame.schema.simpleString(),
            "Gold schema changed",
        )

        if table is not None:

            fields = [
                (f.name, f.dataType.simpleString())
                for f in saved.schema.fields
            ]

            require(
                not any(compare_schema(
                    fields, expected_schema(table)
                ).values()),
                f"Invalid OMOP schema: {table}",
            )

            report = profile_table(saved, table, count)

            require(
                all(report["checks"].values()),
                f"Gold table integrity failed: {table}",
            )

        else:

            require(
                saved.count() == count,
                "Gold lineage count mismatch",
            )

        # Equal counts + one-direction multiset comparison
        # establish equality without two exceptAll operations.
        require(
            saved.exceptAll(frame).limit(1).count() == 0,
            "Gold data content mismatch",
        )

        return saved, {
            "path": path,
            "version": 0,
            "rows": count,
        }

    finally:
        frame.unpersist()


def stage_gold(spark, frames, eligible, output, *, eligible_count=None):
    owns_cache = eligible_count is None
    if owns_cache:
        eligible = eligible.select("person_id").persist(
            StorageLevel.MEMORY_AND_DISK
        )
    else:
        require(
            eligible.columns == ["person_id"] and eligible.is_cached
            and type(eligible_count) is int,
            "Expected assessed and cached Gold population",
        )

    artifacts = {}
    counts = {}

    try:

        if owns_cache:
            eligible_count = eligible.count()

        require(
            eligible_count > 0,
            "Cannot stage empty Gold population",
        )

        for table in TABLES:

            pk = SCHEMA[table]["primary_key"]

            result = frames[table].join(
                eligible,
                "person_id",
                "left_semi",
            )

            saved, receipt = write_verified(
                spark,
                result,
                f"{output}/tables/{table}",
                table=table,
            )

            counts[table] = receipt["rows"]
            artifacts[table] = receipt

            if table == "person":
                require(
                    counts[table] == eligible_count,
                    "Gold membership mismatch",
                )

            lineage_name = f"_{table}_lineage"

            keys = saved.select(pk)

            lineage = frames[lineage_name].join(
                keys,
                pk,
                "left_semi",
            )

            _, lineage_receipt = write_verified(
                spark,
                lineage,
                f"{output}/lineage/{lineage_name}",
                required_keys=keys, key=pk,
            )

            if table != "person":

                require(
                    lineage_receipt["rows"] == counts[table],
                    f"Event lineage mismatch: {table}",
                )

            artifacts[lineage_name] = lineage_receipt

            print(
                f"[PASS] {table}: {counts[table]} rows",
                flush=True,
            )

        return {
            "eligible_people": eligible_count,
            "gold_counts": counts,
            "artifacts": artifacts,
            "total_gold_rows": sum(counts.values()),
            "silver_mutations": 0,
        }

    finally:
        if owns_cache:
            eligible.unpersist()
