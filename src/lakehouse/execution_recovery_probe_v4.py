"""Read-only verification of a registered execution's base snapshots."""

import json

from validation_contract_v4 import digest

from delete_preflight_v4 import (
    require,
    verify_base_versions,
)

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def main():

    with open("/execution-plan.json") as file:
        envelope = json.load(file)

    require(
        envelope["mode"] == "READ_ONLY_RECOVERY",
        "Invalid recovery verification mode",
    )

    spark = create_spark_session(
        "MedHarmoniQ-ExecutionRecovery-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    try:

        rows = spark.read.text(
            "s3a://silver/" + envelope["plan_key"]
        ).take(2)

        require(len(rows) == 1, "Invalid execution plan")

        plan = json.loads(rows[0]["value"])

        require(
            digest(plan) == envelope["plan_sha256"]
            and plan["execution_id"] == envelope["execution_id"]
            and plan["status"] == "PLANNED",
            "Execution plan identity mismatch",
        )

        require(
            plan["execution_mode"] == "NEW_SNAPSHOT_REVISION"
            and plan["base_mutations_allowed"] is False,
            "Unsafe execution plan",
        )

        print("[PASS] Execution plan integrity")

        contract = plan["contract"]

        verify_base_versions(spark, contract)

        print("[PASS] All parent Silver versions preserved")

        print("EXECUTION ID:", plan["execution_id"])
        print("ARTIFACTS VERIFIED:",
              len(contract["silver_artifacts"]))
        print("REVISION WRITES: 0")
        print("RESULT: PASS")

    finally:

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
