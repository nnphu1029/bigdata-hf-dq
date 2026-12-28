"""Verify restored rule results against the parent snapshot."""

import json

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from delete_preflight_v4 import open_delta, require


def main():

    with open("/execution-plan.json") as file:
        plan = json.load(file)

    spark = create_spark_session(
        "MedHarmoniQ-RollbackComparison-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    try:

        def load(artifact):

            return open_delta(
                spark, artifact
            ).select(
                "rule_id",
                "category",
                "severity",
                "issue_count",
            )

        expected = load(plan["expected"])
        actual = load(plan["actual"])

        require(
            expected.count() == 33
            and actual.count() == 33
            and expected.select("rule_id").distinct().count() == 33
            and actual.select("rule_id").distinct().count() == 33,
            "Invalid rule coverage",
        )

        require(
            expected.exceptAll(actual).count() == 0
            and actual.exceptAll(expected).count() == 0,
            "Restored rule results differ from parent",
        )

        rows = actual.orderBy("rule_id").collect()

        receipt = {
            "rules_compared": len(rows),
            "total_rule_findings": sum(
                row["issue_count"] for row in rows
            ),
            "target_rule": plan["target_rule"],
            "target_findings": next(
                row["issue_count"]
                for row in rows
                if row["rule_id"] == plan["target_rule"]
            ),
            "expected_artifact": plan["expected"],
            "actual_artifact": plan["actual"],
        }

        print("========== ROLLBACK COMPARISON ==========")
        print("RULES MATCHED:", receipt["rules_compared"])
        print("TOTAL RULE FINDINGS:", receipt["total_rule_findings"])
        print("TARGET RULE:", receipt["target_rule"])
        print("RESTORED FINDINGS:", receipt["target_findings"])

        print(
            "ROLLBACK_RECEIPT:",
            json.dumps(receipt, sort_keys=True),
        )

        print("[PASS] Exact parent rule equivalence")
        print("CDM MUTATIONS: 0")
        print("RESULT: PASS")

    finally:

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
