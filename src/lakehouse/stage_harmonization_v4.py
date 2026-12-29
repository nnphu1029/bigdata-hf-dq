"""Write isolated, attempt-scoped harmonization staging data."""

import argparse
import json
import re

from pyspark import StorageLevel
from pyspark.sql import functions as F
from vocabulary_resolver import VocabularyResolver

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from spark_mapping_v4 import (
    load_execution_plan,
    MappedDatasetCache,
    executable_datasets,
)

from harmonize_person_v4 import (
    load_person_candidates,
    build_person,
)

from harmonize_events_v4 import (
    build_events,
    SCHEMA,
)


def staging_path(plan, attempt_id):

    if not re.fullmatch(r"[A-Za-z0-9_-]+", plan["source"]):
        raise ValueError("Invalid source")

    for identifier in (
        plan["batch_id"],
        plan["approval_id"],
        attempt_id,
    ):
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise ValueError("Invalid staging identity")

    return (
        "s3a://silver/harmonization_staging_v4/"
        f"source={plan['source']}/"
        f"batch_id={plan['batch_id']}/"
        f"approval_id={plan['approval_id']}/"
        f"attempt_id={attempt_id}"
    )


def write_delta(df, base, name):

    df.write.format("delta").mode(
        "errorifexists"
    ).save(f"{base}/{name}")

    print("[PASS] Staged:", name)


def verify_cdm(df, table, person_map=None):

    pk = SCHEMA[table]["primary_key"]

    required = [
        name
        for name, spec in SCHEMA[table]["columns"].items()
        if spec[2] is False
    ]

    invalid = F.lit(False)

    for name in required:
        invalid = invalid | F.col(name).isNull()

    stats = df.agg(
        F.count("*").alias("rows"),
        F.countDistinct(pk).alias("unique_keys"),
        F.count(F.when(invalid, 1)).alias("invalid"),
    ).first()

    if stats["rows"] != stats["unique_keys"]:
        raise RuntimeError(f"{table}: invalid primary key")

    if stats["invalid"]:
        raise RuntimeError(f"{table}: missing required values")

    if person_map is not None:

        orphan = df.join(
            person_map.select("person_id"),
            "person_id",
            "left_anti",
        ).limit(1).count()

        if orphan:
            raise RuntimeError(f"{table}: orphan person ID")

    return stats["rows"]


def write_report(spark, path, report):

    payload = json.dumps(
        report,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    if len(payload) > 16 * 1024 * 1024:
        raise RuntimeError("Stage report exceeds size limit")

    jvm = spark.sparkContext._jvm

    hadoop_path = jvm.org.apache.hadoop.fs.Path(path)

    fs = hadoop_path.getFileSystem(
        spark.sparkContext._jsc.hadoopConfiguration()
    )

    stream = fs.create(hadoop_path, False)

    try:
        stream.write(bytearray(payload), 0, len(payload))
    finally:
        stream.close()


def execute(spark, plan, attempt_id, source_cache):

    base = staging_path(plan, attempt_id)

    print("Staging path:", base)

    candidates = load_person_candidates(
        spark, plan, source_cache=source_cache
    )
    persons = build_person(spark, candidates)

    resolver = VocabularyResolver(spark)

    persons["person"] = resolver.resolve(
        "person", persons["person"]
    ).persist(StorageLevel.MEMORY_AND_DISK)

    # Actual per-dataset counts were verified
    # by load_person_candidates.
    source_rows = sum(
        dataset["source"]["total_rows"]
        for dataset in executable_datasets(plan, "person")
    )

    person_rows = verify_cdm(
        persons["person"],
        "person",
    )

    if person_rows == 0:
        raise RuntimeError("No valid persons to stage")

    accepted_rows = persons["accepted_observations"]

    person_quarantine = persons["quarantine"].count()

    if source_rows != accepted_rows + person_quarantine:
        raise RuntimeError("Person reconciliation failed")

    map_stats = persons["person_map"].agg(
        F.count("*").alias("rows"),
        F.countDistinct("person_id").alias("ids"),
        F.countDistinct("_person_key").alias("keys"),
    ).first()

    if not (
        map_stats["rows"]
        == map_stats["ids"]
        == map_stats["keys"]
        == person_rows
    ):
        raise RuntimeError("Person key map mismatch")

    results, bases = build_events(
        spark,
        plan,
        persons["person_map"],
        source_cache=source_cache,
    )

    for table, result in results.items():
        result["cdm"] = resolver.resolve(
            table, result["cdm"]
        ).persist(StorageLevel.MEMORY_AND_DISK)

    # Person and event candidates have been materialized.
    source_cache.close()

    for event_base in bases:
        event_base.unpersist()

    expected = set(plan["tables"]) - {"person"}

    if set(results) != expected:
        raise RuntimeError("Executable table mismatch")

    tables = {"person": person_rows}

    details = {
        "person": {
            "source_observations": source_rows,
            "accepted_observations": accepted_rows,
            "quarantined_observations": person_quarantine,
            "unique_persons": person_rows,
        }
    }

    for table, result in results.items():

        rows = verify_cdm(
            result["cdm"],
            table,
            persons["person_map"],
        )

        rejected = result["quarantine"].count()

        if rows != result["accepted_count"]:
            raise RuntimeError("Event count mismatch")

        if rows + rejected != result["candidate_count"]:
            raise RuntimeError("Event reconciliation failed")

        if result["key_map"].count() != rows:
            raise RuntimeError("Event lineage mismatch")

        tables[table] = rows

        details[table] = {
            "candidates": result["candidate_count"],
            "accepted": rows,
            "quarantined": rejected,
        }

    # Write only after structural checks have passed.

    artifacts = []

    def save(df, name):
        write_delta(df, base, name)
        artifacts.append(name)

    save(persons["person"], "person")
    persons["person"].unpersist()

    save(
        persons["person_map"],
        "_person_key_map",
    )

    person_lineage = (
        candidates.filter(F.col("reason_code").isNull())
        .join(
            persons["person_map"],
            "_person_key",
            "inner",
        )
        .select(
            "dataset_id",
            "source_record_id",
            "_person_key",
            "person_id",
        )
    )

    if person_lineage.count() != accepted_rows:
        raise RuntimeError("Person lineage count mismatch")

    save(person_lineage, "_person_lineage")

    quarantine = persons["quarantine"].select(
        F.col("dataset_id").alias("dataset_id"),
        F.col("source_record_id"),
        F.col("_person_key"),
        F.lit("person").alias("semantic_slot"),
        F.lit("person").alias("target_table"),
        "reason_code",
    )

    for table, result in results.items():

        save(result["cdm"], table)
        result["cdm"].unpersist()

        save(
            result["key_map"],
            f"_{table}_lineage",
        )

        rejected = result["quarantine"].select(
            F.col("_dataset_id").alias("dataset_id"),
            F.col("_record_key").alias("source_record_id"),
            "_person_key",
            F.col("_slot").alias("semantic_slot"),
            "target_table",
            "reason_code",
        )

        quarantine = quarantine.unionByName(rejected)

    quarantine_counts = [
        row.asDict()
        for row in (
            quarantine
            .groupBy("target_table", "reason_code")
            .count()
            .orderBy("target_table", "reason_code")
            .collect()
        )
    ]

    quarantined_records = sum(
        item["count"] for item in quarantine_counts
    )

    save(quarantine, "_quarantine")

    status = (
        "STAGED_PARTIAL"
        if plan["issues"] or quarantined_records
        else "STAGED_COMPLETE"
    )

    report = {
        "schema_version": 1,
        "source": plan["source"],
        "batch_id": plan["batch_id"],
        "approval_id": plan["approval_id"],
        "attempt_id": attempt_id,
        "plan_sha256": plan["plan_sha256"],
        "plan_status": plan["status"],
        "status": status,
        "tables": tables,
        "details": details,
        "artifacts": sorted(artifacts),
        "record_quarantine_count": quarantined_records,
        "record_quarantine_summary": quarantine_counts,
        "schema_issues": plan["issues"],
        "staging_path": base,
    }

    # Report is not a commit marker.
    # The host commits only after post-execution verification.

    write_report(
        spark,
        base + "/_stage_report.json",
        report,
    )

    print("===== STAGING SUMMARY =====")
    print("Status:", status)
    print("Tables:", tables)
    print("Record quarantine:", quarantined_records)
    print("Schema issues:", len(plan["issues"]))
    print("===== SPARK STAGING COMPLETED =====")


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    parser.add_argument("--attempt-id", required=True)

    args = parser.parse_args()

    plan = load_execution_plan(args.plan)

    spark = create_spark_session(
        "MedHarmoniQ-Staging-V4"
    )

    spark.sparkContext.setLogLevel("WARN")

    spark.conf.set(
        "spark.sql.legacy.timeParserPolicy",
        "CORRECTED",
    )

    spark.conf.set(
        "spark.sql.adaptive.enabled", "true"
    )

    spark.conf.set(
        "spark.sql.adaptive.coalescePartitions.enabled",
        "true",
    )

    spark.conf.set(
        "spark.sql.adaptive.skewJoin.enabled", "true"
    )

    source_cache = MappedDatasetCache(spark)

    try:
        execute(
            spark, plan, args.attempt_id, source_cache
        )
    finally:
        try:
            source_cache.close()
        finally:
            finish_spark_session(spark)


if __name__ == "__main__":
    main()
