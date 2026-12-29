"""Execute approved deterministic UPDATE on a new revision."""

import json

from pyspark.sql import functions as F
from pyspark import StorageLevel

from validation_contract_v4 import digest

from delete_preflight_v4 import (
    require,
    open_delta,
    latest_version,
    verify_base_versions,
)

from delete_executor_v4 import assert_equal
from update_preflight_v4 import RULES, validate_update

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def main():

    with open("/execution-plan.json") as file:
        envelope = json.load(file)

    require(
        envelope["mode"] in (
            "REGISTERED_EXECUTION",
            "VERIFY_ONLY",
        ),
        "Invalid UPDATE execution mode",
    )

    verify_only = envelope["mode"] == "VERIFY_ONLY"

    spark = create_spark_session(
        "MedHarmoniQ-UpdateExecutor-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    cached = []

    def persist(df):

        df = df.persist(StorageLevel.MEMORY_AND_DISK)
        cached.append(df)
        return df

    try:

        rows = spark.read.text(
            "s3a://silver/" + envelope["plan_key"]
        ).take(2)

        require(
            len(rows) == 1,
            "Invalid execution plan",
        )

        plan = json.loads(rows[0]["value"])

        require(
            digest(plan) == envelope["plan_sha256"]
            and plan["execution_id"] == envelope["execution_id"]
            and plan["status"] == "PLANNED"
            and plan["operation"] == "update"
            and plan["execution_mode"] == "NEW_SNAPSHOT_REVISION"
            and plan["base_mutations_allowed"] is False,
            "Invalid approved UPDATE execution",
        )

        require(
            envelope["plan_key"]
            == plan["revision_prefix"] + "/execution_plan.json",
            "Execution plan path mismatch",
        )

        require(
            plan["origin"] == "agent"
            and len(plan["ops"]) == plan["operation_count"]
            and digest(plan["ops"]) == plan["operations_sha256"],
            "Approved operation fingerprint mismatch",
        )

        contract = plan["contract"]
        table = plan["table"]

        rule = plan["rule_id"]

        require(
            rule in RULES,
            "Unsupported UPDATE rule",
        )

        target_table, *update_columns = RULES[rule]

        require(
            table == target_table,
            "UPDATE rule and target table mismatch",
        )

        require(
            plan["identity"]["dq_run_id"]
            == contract["dq_run_id"]
            and plan["silver_publication_sha256"]
            == contract["silver_publication_sha256"]
            and plan["dq_manifest_sha256"]
            == contract["dq_manifest_sha256"],
            "Execution input identity mismatch",
        )

        verify_base_versions(spark, contract)

        artifact = contract["silver_artifacts"][table]

        require(
            artifact == plan["base_snapshot"],
            "Target snapshot mismatch",
        )

        base = persist(open_delta(spark, artifact))

        validation_plan = {
            "rule_id": plan["rule_id"],
            "source_count": contract["tables"][table],
            "rule_issues": contract["dq_artifacts"]["rule_issues"],
            "lineage": contract["silver_artifacts"][
                f"_{table}_lineage"
            ],
        }

        proposal = {
            "rule_id": plan["rule_id"],
            "ops": plan["ops"],
        }

        expected, patch = validate_update(
            spark, validation_plan, proposal, base
        )

        expected = persist(expected)
        affected = patch.count()
        source_count = base.count()

        require(
            affected * len(update_columns)
            == plan["operation_count"],
            "Incomplete UPDATE operations",
        )

        root = "s3a://silver/" + plan["revision_prefix"]
        target_path = f"{root}/tables/{table}"

        if not verify_only:
            expected.write.format("delta").mode(
                "errorifexists"
            ).save(target_path)

        result = persist(
            spark.read.format("delta")
            .option("versionAsOf", 0)
            .load(target_path)
        )

        require(
            latest_version(spark, target_path) == 0
            and result.count() == source_count,
            "Invalid revised table",
        )

        assert_equal(
            expected,
            result.select(*base.columns),
            "Exact UPDATE result mismatch",
        )

        print(
            "[PASS] Existing revision table verified"
            if verify_only
            else "[PASS] Revision table persisted"
        )
        print("[PASS] Exact UPDATE result verification")

        audit = (
            patch.withColumnRenamed("_rid", "record_id")
            .withColumn(
                "execution_id", F.lit(plan["execution_id"])
            )
            .withColumn(
                "correction_run_id",
                F.lit(plan["correction_run_id"]),
            )
            .withColumn("table_name", F.lit(table))
            .withColumn("rule_id", F.lit(plan["rule_id"]))
        )

        audit_path = f"{root}/update_audit"

        if not verify_only:
            audit.write.format("delta").mode(
                "errorifexists"
            ).save(audit_path)

        actual_audit = (
            spark.read.format("delta")
            .option("versionAsOf", 0)
            .load(audit_path)
        )

        assert_equal(
            audit,
            actual_audit,
            "UPDATE audit mismatch",
        )

        require(
            latest_version(spark, audit_path) == 0,
            "Invalid UPDATE audit version",
        )

        print(
            "[PASS] Existing UPDATE audit verified"
            if verify_only
            else "[PASS] UPDATE audit persisted"
        )

        verify_base_versions(spark, contract)

        receipt = {
            "execution_id": plan["execution_id"],
            "plan_sha256": digest(plan),
            "table": table,
            "source_rows": source_count,
            "result_rows": result.count(),
            "updated_records": affected,
            "updated_operations": plan["operation_count"],
            "audit_rows": actual_audit.count(),
            "result_version": 0,
            "base_mutations": 0,
        }

        if verify_only:

            stored = spark.read.json(
                f"{root}/receipt"
            ).take(2)

            require(
                len(stored) == 1
                and stored[0].asDict(recursive=True) == receipt,
                "Existing UPDATE receipt mismatch",
            )

            print("[PASS] Existing UPDATE receipt verified")

        else:

            spark.createDataFrame([receipt]).coalesce(1).write.mode(
                "errorifexists"
            ).json(f"{root}/receipt")

        print("[PASS] Parent Silver revision preserved")

        print("========== UPDATE EXECUTOR V4 ==========")
        print("SOURCE RECORDS:", source_count)
        print("UPDATED RECORDS:", affected)
        print("UPDATE OPERATIONS:", plan["operation_count"])
        print("REVISION RECORDS:", result.count())
        print("AUDIT ROWS:", actual_audit.count())
        print("ORIGINAL SILVER MUTATIONS: 0")
        print("MODE:", envelope["mode"])

        if verify_only:
            print("REVISION WRITES: 0")

        print("RESULT: PASS")

    finally:

        for df in cached:
            df.unpersist()

        finish_spark_session(spark)


if __name__ == "__main__":
    main()
