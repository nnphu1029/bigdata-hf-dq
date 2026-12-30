"""Read-only validation of deterministic date corrections."""

import json

from collections import defaultdict
from datetime import date

from pyspark.sql import functions as F
from pyspark.sql import types as T

from validation_contract_v4 import digest
from row_rule_groups import shuffle_partitions
from source_verification_v4 import frame_stats

from correction_policy_v4 import (
    DRUG_DURATION_TOLERANCE_DAYS,
)

from delete_preflight_v4 import (
    require,
    open_delta,
    latest_version,
)

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


RULES = {
    "CONDITION_DATE_ORDER": (
        "condition_occurrence",
        "condition_start_date",
        "condition_end_date",
    ),
    "DRUG_DATE_ORDER": (
        "drug_exposure",
        "drug_exposure_start_date",
        "drug_exposure_end_date",
    ),
}


def validate_update(spark, plan, proposal, base, *, return_counts=False):

    spark.conf.set("spark.sql.shuffle.partitions", str(shuffle_partitions(
        plan["source_count"], spark.sparkContext.defaultParallelism
    )))
    rule = plan["rule_id"]

    require(rule in RULES, "Unsupported UPDATE rule")

    table, start_col, end_col = RULES[rule]
    columns = (start_col, end_col)
    pk = f"{table}_id"

    require(
        proposal["rule_id"] == rule,
        "Proposal rule mismatch",
    )

    require(
        isinstance(base.schema[pk].dataType, T.IntegerType),
        "Invalid primary key type",
    )

    require(
        all(
            isinstance(base.schema[c].dataType, T.DateType)
            for c in columns
        ),
        "Invalid date column type",
    )

    grouped = defaultdict(dict)

    for op in proposal["ops"]:

        require(
            op["kind"] == "update"
            and op["table"] == table
            and op["column"] in columns
            and op.get("expected_row") is None
            and op.get("keeper_row") is None,
            "Unsupported UPDATE operation",
        )

        rid = int(op["record_id"])
        col = op["column"]

        require(
            0 < rid < 2**31
            and col not in grouped[rid],
            "Invalid UPDATE target",
        )

        old = date.fromisoformat(str(op["old"]))
        new = date.fromisoformat(str(op["new"]))

        require(old != new, "No-op update")

        grouped[rid][col] = (old, new)

    require(
        0 < len(grouped) <= 50000,
        "Invalid UPDATE size",
    )

    rows = []

    for rid, changes in grouped.items():

        require(
            set(changes) == set(columns),
            "Incomplete date correction",
        )

        start_old, start_new = changes[start_col]
        end_old, end_new = changes[end_col]

        require(
            start_old > end_old
            and start_new == end_old
            and end_new == start_old,
            "Invalid deterministic date swap",
        )

        rows.append((
            rid, start_old, start_new, end_old, end_new
        ))

    patch = spark.createDataFrame(
        rows,
        T.StructType([
            T.StructField("_rid", T.IntegerType(), False),
            T.StructField("old_start", T.DateType(), False),
            T.StructField("new_start", T.DateType(), False),
            T.StructField("old_end", T.DateType(), False),
            T.StructField("new_end", T.DateType(), False),
        ]),
    )

    stats = frame_stats(
        base,
        invalid=F.col(pk).isNull(),
        key=pk,
    )
    source_count = stats["rows"]

    require(
        source_count == plan["source_count"]
        and stats["unique"] == source_count
        and stats["invalid"] == 0,
        "Invalid source table integrity",
    )

    targets = base.alias("t").join(
        F.broadcast(patch).alias("p"),
        F.col(f"t.{pk}") == F.col("p._rid"),
        "inner",
    )

    guard = (
        F.col(f"t.{start_col}").eqNullSafe(
            F.col("p.old_start")
        )
        & F.col(f"t.{end_col}").eqNullSafe(
            F.col("p.old_end")
        )
    )

    stamps = [c.replace("_date", "_datetime") for c in columns
              if c.replace("_date", "_datetime") in base.columns]
    has_stamp = F.lit(False)
    for stamp in stamps:
        has_stamp = has_stamp | F.col(f"t.{stamp}").isNotNull()

    regression = F.lit(False)
    if rule == "DRUG_DATE_ORDER":
        supply = F.col("t.days_supply")
        interval = F.datediff(F.col("p.new_end"), F.col("p.new_start")) + 1
        regression = supply.isNotNull() & (
            F.abs(supply - interval) > DRUG_DURATION_TOLERANCE_DAYS
        )

    stats = targets.agg(
        F.count("*").alias("rows"),
        F.count(F.when(~guard, 1)).alias("stale"),
        F.count(F.when(has_stamp, 1)).alias("datetime"),
        F.count(F.when(regression, 1)).alias("regression"),
    ).first()

    require(stats["rows"] == len(grouped), "Missing UPDATE targets")
    require(stats["stale"] == 0, "Stale original values")
    print("[PASS] Original values verified")
    print("[PASS] Deterministic date swap")
    require(stats["datetime"] == 0, "Datetime alignment requires manual review")
    print("[PASS] Datetime alignment")
    if rule == "DRUG_DATE_ORDER":
        require(stats["regression"] == 0,
                "Correction would introduce DRUG_DURATION_MISMATCH")
        print("[PASS] Drug duration consistency")

    findings = open_delta(
        spark, plan["rule_issues"]
    ).filter(
        (F.col("rule_id") == rule)
        & (F.upper(F.col("table_name")) == table.upper())
    ).select(
        F.col("record_id").cast("int").alias("_rid")
    ).distinct()

    expected_ids = patch.select("_rid")

    unmatched = findings.withColumn("_finding", F.lit(1)).join(
        expected_ids.withColumn("_patch", F.lit(1)), "_rid", "full"
    ).filter(F.col("_finding").isNull() | F.col("_patch").isNull())
    require(unmatched.limit(1).count() == 0,
            "Proposal no longer matches current DQ findings")

    print("[PASS] Current DQ finding coverage")

    lineage = open_delta(
        spark, plan["lineage"]
    )

    lineage_targets = lineage.join(
        expected_ids,
        lineage[pk] == expected_ids["_rid"],
        "inner",
    )

    lineage_stats = lineage_targets.agg(
        F.count("*").alias("rows"), F.countDistinct(pk).alias("unique")
    ).first()
    require(lineage_stats["rows"] == len(grouped)
            and lineage_stats["unique"] == len(grouped),
            "UPDATE source lineage mismatch")

    print("[PASS] Source lineage")

    joined = base.alias("t").join(
        F.broadcast(patch).alias("p"),
        F.col(f"t.{pk}") == F.col("p._rid"),
        "left",
    )

    replacements = {
        start_col: "new_start",
        end_col: "new_end",
    }

    expected = joined.select(*[
        F.when(
            F.col("p._rid").isNotNull(),
            F.col("p." + replacements[c]),
        ).otherwise(F.col("t." + c)).alias(c)
        if c in replacements
        else F.col("t." + c).alias(c)
        for c in base.columns
    ])

    stats = expected.agg(
        F.count("*").alias("rows"),
        F.count(F.when(F.col(start_col) > F.col(end_col), 1)).alias("invalid"),
    ).first()
    require(stats["rows"] == source_count and expected.dtypes == base.dtypes,
            "Unexpected revision structure")
    require(stats["invalid"] == 0, "Date-order violations remain")

    if return_counts:
        return expected, patch, source_count, len(grouped)
    return expected, patch


def main():

    with open("/execution-plan.json") as file:
        plan = json.load(file)

    require(
        plan["mode"] == "READ_ONLY_UPDATE_PREFLIGHT",
        "Unsafe execution mode",
    )

    spark = create_spark_session(
        "MedHarmoniQ-UpdatePreflight-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    try:

        matches = (
            spark.read.text(plan["proposals_path"])
            .filter(
                F.get_json_object("value", "$.rule_id")
                == plan["rule_id"]
            )
            .take(2)
        )

        require(
            len(matches) == 1,
            "UPDATE proposal not unique",
        )

        proposal = json.loads(matches[0]["value"])

        require(
            digest(proposal) == plan["proposal_digest"],
            "Proposal fingerprint mismatch",
        )

        artifact = plan["base_snapshot"]

        require(
            latest_version(spark, artifact["path"])
            == artifact["version"],
            "Source snapshot version changed",
        )

        base = open_delta(spark, artifact)

        expected, patch, source_count, affected = validate_update(
            spark, plan, proposal, base, return_counts=True
        )

        require(
            latest_version(spark, artifact["path"])
            == artifact["version"],
            "Source snapshot changed",
        )

        print("========== UPDATE PREFLIGHT V4 ==========")
        print("RULE:", plan["rule_id"])
        print("TABLE:", RULES[plan["rule_id"]][0])
        print("SOURCE RECORDS:", plan["source_count"])
        print("UPDATE OPERATIONS:", len(proposal["ops"]))
        print("AFFECTED RECORDS:", affected)
        print("EXPECTED REVISION RECORDS:", source_count)
        print("REMAINING DATE VIOLATIONS: 0")
        print("REVISION WRITES: 0")
        print("CDM MUTATIONS: 0")
        print("RESULT: PASS")

    finally:

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
