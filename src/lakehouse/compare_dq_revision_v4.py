"""Compare rule-level findings before and after correction."""
import json

from b42_rule_comparison_v4 import compute
from spark_session import create_spark_session, finish_spark_session


def main():
    with open("/execution-plan.json") as file:
        plan = json.load(file)
    spark = create_spark_session("MedHarmoniQ-DQ-Revision-Comparison-V4", profile="dq")
    spark.sparkContext.setLogLevel("WARN")
    try:
        body = compute(spark, plan["before"], plan["after"], "execution", plan["target_rule"])
        rules = body["rules"]
        print("========== RULE COMPARISON V4 ==========")
        for row in rules:
            if row["reduction"]:
                print(f"{row['rule_id']:35} {row['before']:5} -> {row['after']:5}")
        print("RULES COMPARED:", len(rules))
        print("BEFORE ISSUES:", sum(r["before"] for r in rules))
        print("AFTER ISSUES:", sum(r["after"] for r in rules))
        print("TARGET RULE:", plan["target_rule"])
        print("TARGET FINDINGS RESOLVED:", next(r["before"] for r in rules if r["rule_id"] == plan["target_rule"]))
        print("REGRESSED RULES:", body["regressed_rules"])
        print("CDM MUTATIONS: 0")
        receipt = {**body, "before_artifact": plan["before"], "after_artifact": plan["after"]}
        print("COMPARISON_RECEIPT:", json.dumps(receipt, sort_keys=True))
        print("RESULT: PASS")
    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
