"""Read-only distributed Gold assessment."""

import json

from pyspark import StorageLevel
from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session,
)
from gold_gate_v4 import (
    build_remaining_issues,
    eligibility_from_remaining,
    eligibility_counts,
    assess_counts,
    require,
)

with open("/execution-plan.json") as f:
    plan = json.load(f)

contract = plan["contract"]
snapshot = plan["review_snapshot"]

spark = create_spark_session(
    "MedHarmoniQ-Gold-Assessment-V4",
    profile="dq",
)
spark.sparkContext.setLogLevel("WARN")

cached = []


def persist(df):
    df = df.persist(StorageLevel.MEMORY_AND_DISK)
    cached.append(df)
    return df


def read_delta(artifact):
    return (
        spark.read.format("delta")
        .option("versionAsOf", artifact["version"])
        .load(artifact["path"])
    )


try:

    persons = persist(
        read_delta(
            contract["silver_artifacts"]["person"]
        ).select("person_id")
    )

    issues = persist(
        read_delta(
            contract["dq_artifacts"]["issues_detail"]
        ).select(
            "issue_id", "person_id", "severity",
            "category", "engine", "rule_id",
            "scope", "issue_type", "table_name",
            "record_id", "event_timestamp",
            "evidence_json",
        )
    )

    schema = """
        issue_id string, person_id long,
        rule_id string, record_id string,
        event_timestamp timestamp,
        evidence_sha256 string,
        dq_run_id string,
        dq_manifest_sha256 string,
        version int, decision string
    """

    paths = [
        "s3a://silver/" + item["key"]
        for item in snapshot["shards"]
    ]

    decisions = (
        spark.read.schema(schema)
        .option("mode", "FAILFAST")
        .json(paths)
        if paths else
        spark.createDataFrame([], schema)
    )

    stats = persons.agg(
        F.count("*").alias("total"),
        F.countDistinct("person_id").alias("unique"),
    ).first()

    require(
        stats.total == stats.unique
        == contract["tables"]["person"],
        "Invalid person snapshot",
    )

    require(
        issues.count()
        == contract["dq_artifacts"]["issues_detail"]["rows"],
        "DQ findings count mismatch",
    )

    decision_count = decisions.count()
    require(
        decision_count == snapshot["decision_count"],
        "Review snapshot count mismatch",
    )

    remaining = persist(build_remaining_issues(
        issues, decisions, contract["dq_run_id"],
        contract["dq_manifest_sha256"],
        decisions_empty=(decision_count == 0),
    ).select("person_id", "severity"))
    eligible, global_errors = eligibility_from_remaining(persons, remaining)

    if "release_plan" in plan:
        eligible = persist(eligible)

    counts = eligibility_counts(eligible, global_errors)
    gate = assess_counts(
        stats.total, counts.eligible, plan["threshold"], counts.errors,
    )

    remaining.unpersist()
    issues.unpersist()
    persons.unpersist()

    gate.update({
        "dq_run_id": contract["dq_run_id"],
        "dq_manifest_sha256":
            contract["dq_manifest_sha256"],
        "review_sha256":
            snapshot["decisions_sha256"],
        "cdm_mutations": 0,
    })

    if "release_plan" in plan:

        from validation_contract_v4 import digest
        from gold_stage_v4 import stage_gold, TABLES

        release = plan["release_plan"]
        assessment = release["assessment"]

        require(
            release["status"] == "APPROVED"
            and digest(assessment)
                == release["assessment_sha256"]
            and digest(contract)
                == assessment["contract_sha256"]
            and digest(snapshot)
                == assessment["review_snapshot_sha256"],
            "Release input changed",
        )

        require(
            gate["passed"]
            and assessment["release_ready"] is True
            and all(
                gate[key] == assessment[key]
                for key in (
                    "total_people",
                    "eligible_people",
                    "excluded_people",
                    "population_errors",
                    "threshold",
                    "dq_run_id",
                    "dq_manifest_sha256",
                    "review_sha256",
                )
            ),
            "Gold gate differs from approved assessment",
        )

        expected_prefix = (
            "gold_v4/"
            f"source={contract['source']}/"
            f"batch_id={contract['batch_id']}/"
            f"release_id={release['release_id']}"
        )

        require(
            release["output_prefix"] == expected_prefix,
            "Invalid Gold output path",
        )

        frames = {
            name: read_delta(
                contract["silver_artifacts"][name]
            )
            for table in TABLES
            for name in (
                table, f"_{table}_lineage"
            )
        }

        stage = stage_gold(
            spark, frames, eligible,
            "s3a://gold/" + expected_prefix,
            eligible_count=gate["eligible_people"],
        )

        gate["stage"] = stage
        gate["release_plan_sha256"] = digest(release)

    print(
        "GOLD_GATE_RECEIPT:",
        json.dumps(gate),
        flush=True,
    )

    print("GOLD SPARK ASSESSMENT: SUCCESS")

finally:

    for df in reversed(cached):
        df.unpersist()

    finish_spark_session(spark)
