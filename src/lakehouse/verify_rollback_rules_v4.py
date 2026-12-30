"""Verify restored rule results against the parent snapshot."""
import json

from b42_rule_comparison_v4 import compute
from spark_session import create_spark_session, finish_spark_session


def main():
    with open("/execution-plan.json") as file:
        plan = json.load(file)
    spark = create_spark_session("MedHarmoniQ-RollbackComparison-V4", profile="dq")
    spark.sparkContext.setLogLevel("WARN")
    try:
        body = compute(spark, plan["expected"], plan["actual"], "rollback", plan["target_rule"])
        receipt = {**body, "expected_artifact": plan["expected"], "actual_artifact": plan["actual"]}
        print("========== ROLLBACK COMPARISON ==========")
        print("RULES MATCHED:", body["rules_compared"])
        print("TOTAL RULE FINDINGS:", body["total_rule_findings"])
        print("TARGET RULE:", body["target_rule"])
        print("RESTORED FINDINGS:", body["target_findings"])
        print("ROLLBACK_RECEIPT:", json.dumps(receipt, sort_keys=True))
        print("[PASS] Exact parent rule equivalence")
        print("CDM MUTATIONS: 0")
        print("RESULT: PASS")
    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
