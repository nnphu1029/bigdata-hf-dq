"""Copy-on-write DELETE execution on an isolated Silver revision."""

import hashlib
import json

from pyspark import StorageLevel
from pyspark.sql import functions as F

from validation_contract_v4 import digest
from row_rule_groups import shuffle_partitions
from source_verification_v4 import frame_stats

from delete_preflight_v4 import (
    require,
    latest_version,
    open_delta,
    verify_base_versions,
    validate_delete,
    build_lineage_v4,
    RULES,
)

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def assert_equal(left, right, message):
    require(left.dtypes == right.dtypes, message)

    keys = [
        f"_value_{i}"
        for i in range(len(left.columns))
    ]

    # One exact multiset aggregation proves both equality and persisted
    # row counts. NULL values remain grouping keys, not dropped join keys.
    positive = left.toDF(*keys).withColumn("_left", F.lit(1)).withColumn("_right", F.lit(0))
    negative = right.toDF(*keys).withColumn("_left", F.lit(0)).withColumn("_right", F.lit(1))
    grouped = positive.union(negative).groupBy(*keys).agg(
        F.sum("_left").alias("_left"), F.sum("_right").alias("_right")
    )
    stats = grouped.agg(
        F.count(F.when(F.col("_left") != F.col("_right"), 1)).alias("mismatch"),
        F.coalesce(F.sum("_right"), F.lit(0)).alias("rows"),
    ).first()
    require(stats["mismatch"] == 0, message)
    return stats["rows"]


def check_delete_membership(spark, result, pk, deleted, keepers):
    members = spark.createDataFrame(
        [(rid, True) for rid in sorted(deleted)] +
        [(rid, False) for rid in sorted(keepers)],
        f"{pk} INT, _deleted BOOLEAN",
    )
    stats = result.join(members, pk, "inner").agg(
        F.count(F.when(F.col("_deleted"), 1)).alias("deleted"),
        F.count(F.when(~F.col("_deleted"), 1)).alias("keepers"),
    ).first()
    require(stats["deleted"] == 0, "Deleted targets still present")
    require(stats["keepers"] == len(keepers), "Keeper preservation failure")


def main():

    with open(
        "/execution-plan.json",
        encoding="utf-8",
    ) as handle:
        envelope = json.load(handle)

    spark = create_spark_session(
        "MedHarmoniQ-DeleteExecutor-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    cached = []

    def persist(df):
        df = df.persist(StorageLevel.MEMORY_AND_DISK)
        cached.append(df)
        return df

    def write_verified(df, path):

        df.write.format("delta").mode(
            "errorifexists"
        ).save(path)

        require(
            latest_version(spark, path) == 0,
            "Invalid revision version",
        )

        saved = open_delta(
            spark,
            {"path": path, "version": 0},
        )

        count = assert_equal(df, saved, "Revision persistence mismatch")
        return saved, count

    try:

        require(
            envelope["mode"] == "REGISTERED_EXECUTION",
            "Registered execution required",
        )

        rows = spark.read.text(
            "s3a://silver/" + envelope["plan_key"]
        ).take(2)

        require(
            len(rows) == 1,
            "Invalid registered execution plan",
        )

        payload = rows[0]["value"]

        require(
            hashlib.sha256(
                payload.encode("utf-8")
            ).hexdigest() == envelope["plan_sha256"],
            "Execution plan checksum mismatch",
        )

        plan = json.loads(payload)

        require(
            plan["execution_id"] == envelope["execution_id"]
            and plan["status"] == "PLANNED"
            and plan["operation"] == "delete"
            and plan["execution_mode"]
            == "NEW_SNAPSHOT_REVISION"
            and plan["base_mutations_allowed"] is False,
            "Unsafe execution plan",
        )

        require(
            digest(plan["ops"])
            == plan["operations_sha256"]
            and len(plan["ops"])
            == plan["operation_count"],
            "Approved operations changed",
        )

        table = plan["table"]
        pk = table + "_id"

        require(
            RULES.get(plan["rule_id"]) == table,
            "Unsupported DELETE rule",
        )

        contract = plan["contract"]

        verify_base_versions(
            spark, contract
        )

        artifact = contract[
            "silver_artifacts"
        ][table]

        require(
            artifact == plan["base_snapshot"],
            "Base snapshot identity mismatch",
        )

        spark.conf.set("spark.sql.shuffle.partitions", str(shuffle_partitions(
            contract["tables"][table], spark.sparkContext.defaultParallelism
        )))
        base = persist(open_delta(spark, artifact))

        stats = frame_stats(
            base,
            invalid=F.col(pk).isNull(),
            key=pk,
        )
        source_count = stats["rows"]

        require(
            source_count == contract["tables"][table]
            and stats["unique"] == source_count
            and stats["invalid"] == 0,
            "Invalid base table identity",
        )

        deleted, keepers, pairs = validate_delete(
            spark,
            plan,
            {"ops": plan["ops"]},
            base,
        )

        targets = spark.createDataFrame(
            [(rid,) for rid in sorted(deleted)],
            f"{pk} INT",
        )

        expected = persist(
            base.join(
                targets, pk, "left_anti"
            )
        )

        require(
            expected.count()
            == source_count - len(deleted),
            "Unexpected revision row count",
        )

        lineage_name = f"_{table}_lineage"
        original_lineage = open_delta(
            spark, contract["silver_artifacts"][lineage_name],
        )
        redirects = persist(
            build_lineage_v4(
                spark, plan, pairs, source=original_lineage
            ).withColumn(
                "execution_id",
                F.lit(plan["execution_id"]),
            ).withColumn(
                "correction_run_id",
                F.lit(plan["correction_run_id"]),
            ).withColumn(
                "table_name",
                F.lit(table),
            )
        )

        active_lineage = persist(
            original_lineage.join(
                targets,
                pk,
                "left_anti",
            )
        )

        require(
            active_lineage.count()
            == original_lineage.count() - len(deleted),
            "Incorrect active lineage count",
        )

        prefix = plan["revision_prefix"]

        require(
            prefix.startswith(
                "silver_correction_revision_v4/"
            )
            and prefix.endswith(
                "/execution_id=" + plan["execution_id"]
            ),
            "Invalid revision namespace",
        )

        root = "s3a://silver/" + prefix

        table_path = root + "/tables/" + table
        lineage_path = root + "/lineage/" + lineage_name
        redirect_path = root + "/delete_lineage"

        result, result_count = write_verified(expected, table_path)
        _, lineage_count = write_verified(active_lineage, lineage_path)
        _, redirect_count = write_verified(redirects, redirect_path)

        check_delete_membership(spark, result, pk, deleted, keepers)

        verify_base_versions(
            spark, contract
        )

        receipt = {
            "execution_id": plan["execution_id"],
            "plan_sha256": envelope["plan_sha256"],
            "table": table,

            "source_rows": source_count,
            "result_rows": result_count,

            "deleted_records": len(deleted),
            "preserved_keepers": len(keepers),

            "active_lineage_rows": lineage_count,
            "redirect_rows": redirect_count,

            "base_mutations": 0,
            "result_version": 0,
        }

        spark.createDataFrame(
            [receipt]
        ).coalesce(1).write.mode(
            "errorifexists"
        ).json(root + "/receipt")

        print("[PASS] Revision table persisted")
        print("[PASS] Active lineage persisted")
        print("[PASS] Correction redirects persisted")
        print("[PASS] Exact result verification")
        print("[PASS] Original Silver preserved")

        print("\n========== DELETE EXECUTOR V4 ==========")
        print("SOURCE RECORDS:", source_count)
        print("DELETED RECORDS:", len(deleted))
        print("PRESERVED KEEPERS:", len(keepers))
        print("REVISION RECORDS:", receipt["result_rows"])
        print("CORRECTION REDIRECTS:", receipt["redirect_rows"])
        print("ORIGINAL SILVER MUTATIONS: 0")
        print("RESULT: PASS")
        print("========================================")

    finally:

        for df in reversed(cached):
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
