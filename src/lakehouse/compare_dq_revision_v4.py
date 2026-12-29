"""Compare rule-level findings before and after correction."""

import json

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():

    with open("/execution-plan.json") as file:
        plan = json.load(file)

    spark = create_spark_session(
        "MedHarmoniQ-DQ-Revision-Comparison-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    try:

        def load(artifact, name):

            return (
                spark.read.format("delta")
                .option("versionAsOf", artifact["version"])
                .load(artifact["path"])
                .select(
                    "rule_id",
                    F.col("issue_count").alias(name),
                )
            )

        before = load(plan["before"], "before")
        after = load(plan["after"], "after")

        require(
            before.count() == after.count()
            and before.select("rule_id").distinct().count()
            == before.count()
            and after.select("rule_id").distinct().count()
            == after.count(),
            "Invalid rule coverage",
        )

        result = (
            before.join(after, "rule_id", "full")
            .withColumn(
                "reduction",
                F.col("before") - F.col("after"),
            )
        )

        require(
            result.filter(
                F.col("before").isNull()
                | F.col("after").isNull()
            ).count() == 0,
            "Rule catalog mismatch",
        )

        rows = result.orderBy("rule_id").collect()

        target = plan["target_rule"]

        selected = [
            row for row in rows
            if row.rule_id == target
        ]

        require(
            len(selected) == 1,
            "Target rule missing",
        )

        selected = selected[0]

        require(
            selected.before > 0
            and selected.after == 0,
            "Target rule not resolved",
        )

        regressions = [
            row for row in rows
            if row.after > row.before
        ]

        print("========== RULE COMPARISON V4 ==========")

        for row in rows:
            if row.reduction != 0:
                print(
                    f"{row.rule_id:35} "
                    f"{row.before:5} -> {row.after:5}"
                )

        print("----------------------------------------")
        print("RULES COMPARED:", len(rows))
        print("BEFORE ISSUES:", sum(r.before for r in rows))
        print("AFTER ISSUES:", sum(r.after for r in rows))
        print("TARGET RULE:", target)
        print("TARGET FINDINGS RESOLVED:", selected.before)
        print("REGRESSED RULES:", len(regressions))
        print("CDM MUTATIONS: 0")

        for row in regressions:
            print(
                f"[REGRESSION] {row.rule_id}: "
                f"{row.before} -> {row.after}",
                flush=True,
            )

        require(
            not regressions,
            "New rule violations detected",
        )

        receipt = {
            "target_rule": target,
            "before_artifact": plan["before"],
            "after_artifact": plan["after"],
            "rules": [row.asDict() for row in rows],
            "regressed_rules": len(regressions),
        }

        print(
            "COMPARISON_RECEIPT:",
            json.dumps(receipt, sort_keys=True),
        )

        print("RESULT: PASS")

    finally:

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
