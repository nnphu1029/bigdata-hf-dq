"""Read-only DELETE validation against published Silver."""

import json

from pyspark import StorageLevel
from pyspark.sql import functions as F

from validation_contract_v4 import digest
from row_rule_groups import shuffle_partitions
from source_verification_v4 import frame_stats

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


RULES = {
    "CONDITION_DUPLICATE_CANDIDATE":
        "condition_occurrence",

    "MEASUREMENT_DUPLICATE_CANDIDATE":
        "measurement",

    "DRUG_DUPLICATE_CANDIDATE":
        "drug_exposure",
}


def require(condition, message):

    if not condition:
        raise RuntimeError(message)


def latest_version(spark, path):

    require(
        path.startswith("s3a://silver/")
        and "`" not in path,
        "Invalid Delta path",
    )

    return int(
        spark.sql(
            f"DESCRIBE HISTORY delta.`{path}` LIMIT 1"
        ).select("version").first()["version"]
    )


def open_delta(spark, artifact):

    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


def verify_base_versions(spark, contract):

    for artifact in contract[
        "silver_artifacts"
    ].values():

        require(
            latest_version(
                spark, artifact["path"]
            ) == artifact["version"],
            "Published Silver version changed",
        )


def read_delete_proposal(spark, plan):

    rows = spark.read.text(
        plan["proposals_path"]
    ).filter(
        F.get_json_object("value", "$.group_id")
        == plan["group_id"]
    ).take(2)

    require(
        len(rows) == 1,
        "Proposal not unique",
    )

    proposal = json.loads(rows[0]["value"])

    require(
        digest(proposal) == plan["proposal_sha256"],
        "Proposal checksum mismatch",
    )

    require(
        digest(proposal["ops"])
        == plan["operations_sha256"],
        "Operations checksum mismatch",
    )

    require(
        proposal["rule_id"] == plan["rule_id"]
        and proposal["table"] == plan["table"]
        and proposal["correction_run_id"]
        == plan["correction_run_id"],
        "Proposal identity mismatch",
    )

    require(
        0 < len(proposal["ops"]) <= 100000
        and len(proposal["ops"])
        == plan["operation_count"],
        "Invalid operation count",
    )

    return proposal


def validate_delete(spark, plan, proposal, base):

    table = plan["table"]
    pk = table + "_id"

    require(
        RULES.get(plan["rule_id"]) == table,
        "Unsupported DELETE rule",
    )

    snapshots = {}
    deleted = set()
    keepers = set()
    pairs = []

    def register(rid, snapshot):

        require(
            isinstance(snapshot, dict)
            and set(snapshot) == set(base.columns),
            "Snapshot schema mismatch",
        )

        require(
            snapshot[pk] == rid,
            "Snapshot primary key mismatch",
        )

        if rid in snapshots:

            require(
                snapshots[rid] == snapshot,
                "Conflicting snapshots",
            )

        snapshots[rid] = snapshot

    for op in proposal["ops"]:

        require(
            op["kind"] == "delete"
            and op["table"] == table
            and op["column"] is None
            and op["old"] is None,
            "Invalid DELETE operation",
        )

        rid = int(op["record_id"])
        keeper = int(op["new"])

        require(
            0 < rid < 2**31
            and 0 < keeper < 2**31
            and rid != keeper,
            "Invalid DELETE identity",
        )

        require(
            rid not in deleted,
            "Duplicate DELETE operation",
        )

        target_row = op["expected_row"]
        keeper_row = op["keeper_row"]

        register(rid, target_row)
        register(keeper, keeper_row)

        require(
            {
                key: value
                for key, value in target_row.items()
                if key != pk
            }
            ==
            {
                key: value
                for key, value in keeper_row.items()
                if key != pk
            },
            "Records are not exact duplicates",
        )

        deleted.add(rid)
        keepers.add(keeper)
        pairs.append((rid, keeper))

    require(
        not deleted.intersection(keepers),
        "Keeper scheduled for deletion",
    )

    ids = spark.createDataFrame(
        [(rid,) for rid in sorted(snapshots)],
        f"{pk} INT",
    )

    current = base.join(
        ids, pk, "inner"
    ).select(
        pk,
        F.to_json(
            F.struct(*base.columns),
            {"ignoreNullFields": "false"},
        ).alias("snapshot"),
    ).collect()

    require(
        len(current) == len(snapshots),
        "Missing target or keeper snapshots",
    )

    require(
        len({row[pk] for row in current})
        == len(snapshots),
        "Duplicate target identities",
    )

    for row in current:

        require(
            json.loads(row["snapshot"])
            == snapshots[row[pk]],
            "Stale target or keeper snapshot",
        )

    print("[PASS] Target snapshots")
    print("[PASS] Keeper snapshots")
    print("[PASS] Exact duplicate check")

    return deleted, keepers, pairs


def build_lineage_v4(spark, plan, pairs, *, source=None):

    table = plan["table"]
    pk = table + "_id"

    artifact = plan["contract"][
        "silver_artifacts"
    ][f"_{table}_lineage"]

    if source is None:
        source = open_delta(spark, artifact)

    redirects = spark.createDataFrame(
        pairs,
        """
        deleted_record_id INT,
        keeper_record_id INT
        """,
    )

    def lineage_side(side):

        return source.select(
            F.col(pk).alias(
                f"{side}_record_id"
            ),

            F.col("_dataset_id").alias(
                f"{side}_dataset_id"
            ),

            F.col("_record_key").alias(
                f"{side}_source_key"
            ),

            F.col("_slot").alias(
                f"{side}_slot"
            ),
        )

    result = (
        redirects
        .join(
            lineage_side("deleted"),
            "deleted_record_id",
            "left",
        )
        .join(
            lineage_side("keeper"),
            "keeper_record_id",
            "left",
        )
    )

    missing = (
        F.col("deleted_dataset_id").isNull()
        | F.col("keeper_dataset_id").isNull()
        | F.col("deleted_source_key").isNull()
        | F.col("keeper_source_key").isNull()
        | F.col("deleted_slot").isNull()
        | F.col("keeper_slot").isNull()
    )
    bad_slot = ~F.col("deleted_slot").eqNullSafe(F.col("keeper_slot"))
    stats = result.agg(
        F.count("*").alias("rows"),
        F.count(F.when(missing, 1)).alias("missing"),
        F.count(F.when(bad_slot, 1)).alias("bad_slot"),
    ).first()
    require(stats["rows"] == len(pairs), "Lineage cardinality mismatch")
    require(stats["missing"] == 0, "Missing source lineage")
    require(stats["bad_slot"] == 0, "Semantic slot mismatch")

    print("[PASS] Published lineage resolution")
    print("[PASS] Semantic slot alignment")
    print("[PASS] Source traceability")

    return result


def main():

    with open(
        "/execution-plan.json",
        encoding="utf-8",
    ) as handle:
        plan = json.load(handle)

    require(
        plan["mode"] == "READ_ONLY_PREFLIGHT",
        "Only read-only preflight allowed",
    )

    spark = create_spark_session(
        "MedHarmoniQ-DeletePreflight-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    cached = []

    def persist(df):

        df = df.persist(
            StorageLevel.MEMORY_AND_DISK
        )

        cached.append(df)

        return df

    try:

        contract = plan["contract"]

        verify_base_versions(
            spark, contract
        )

        print("[PASS] Published Silver versions")

        proposal = read_delete_proposal(
            spark, plan
        )

        table = plan["table"]
        pk = table + "_id"

        artifact = contract[
            "silver_artifacts"
        ][table]

        require(
            proposal["delta_version"]
            == artifact["version"],
            "Proposal snapshot version mismatch",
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

        print("[PASS] Base table integrity")

        deleted, keepers, pairs = validate_delete(
            spark,
            plan,
            proposal,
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

        expected_count = expected.count()

        require(
            expected_count
            == source_count - len(deleted),
            "Unexpected revision row count",
        )

        keeper_df = spark.createDataFrame(
            [(rid,) for rid in sorted(keepers)],
            f"{pk} INT",
        )

        require(
            expected.join(
                keeper_df, pk, "inner"
            ).count() == len(keepers),
            "Keeper preservation failure",
        )

        require(
            expected.schema == base.schema,
            "Revision schema mismatch",
        )

        lineage = build_lineage_v4(
            spark,
            plan,
            pairs,
        )

        verify_base_versions(
            spark, contract
        )

        print("[PASS] Base snapshot preserved")

        print("\n========== DELETE PREFLIGHT V4 ==========")
        print("TABLE:", table)
        print("RULE:", plan["rule_id"])
        print("SOURCE RECORDS:", source_count)
        print("DELETE TARGETS:", len(deleted))
        print("PRESERVED KEEPERS:", len(keepers))
        print("EXPECTED REVISION RECORDS:", expected_count)
        print("LINEAGE ROWS:", len(pairs))
        print("BASE VERSION:", artifact["version"])
        print("REVISION WRITES: 0")
        print("CDM MUTATIONS: 0")
        print("RESULT: PASS")
        print("=========================================")

    finally:

        for df in reversed(cached):
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
