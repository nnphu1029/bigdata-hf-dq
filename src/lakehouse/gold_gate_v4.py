"""Distributed Gold eligibility policy."""

from pyspark.sql import functions as F
from pyspark.sql import Window


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reviewable():
    return (
        (F.col("severity") == "REVIEW")
        & (F.col("category") == "STATISTICAL")
        & F.col("person_id").isNotNull()
        & (
            (
                (F.col("engine") == "IQR")
                & F.col("rule_id").startswith("IQR_")
                & (F.col("scope") == "RECORD")
                & (
                    F.col("issue_type")
                    == "UNIVARIATE_OUTLIER"
                )
                & (F.col("table_name") == "MEASUREMENT")
                & F.col("record_id").isNotNull()
            )
            | (
                (F.col("engine") == "ISOLATION_FOREST")
                & (
                    F.col("rule_id")
                    == "IF_PATIENT_YEAR_FEATURES"
                )
                & (F.col("scope") == "PATIENT_YEAR")
                & (
                    F.col("table_name")
                    == "PATIENT_YEAR_FEATURES"
                )
                & (
                    F.col("issue_type")
                    == "MULTIVARIATE_ANOMALY"
                )
            )
        )
    )


def build_remaining_issues(
    issues, decisions, dq_run_id, dq_manifest_sha256,
    *, decisions_empty=False,
):
    blockers = issues.filter(
        ~F.col("severity").eqNullSafe(F.lit("INFO"))
    )
    if decisions_empty:
        return blockers

    window = Window.partitionBy(
        "issue_id"
    ).orderBy(F.desc("version"))

    latest = (
        decisions
        .filter(F.col("dq_run_id") == dq_run_id)
        .withColumn("_rank", F.row_number().over(window))
        .filter(F.col("_rank") == 1)
        .filter(F.col("decision") == "verified_valid")
        .filter(
            F.col("dq_manifest_sha256")
            == dq_manifest_sha256
        )
    )

    i = issues.filter(reviewable()).alias("i")
    v = latest.alias("v")

    match = (
        (F.col("i.issue_id") == F.col("v.issue_id"))
        & (F.col("i.person_id") == F.col("v.person_id"))
        & (F.col("i.rule_id") == F.col("v.rule_id"))
        & F.col("i.record_id").eqNullSafe(
            F.col("v.record_id")
        )
        & F.col("i.event_timestamp").eqNullSafe(
            F.col("v.event_timestamp")
        )
        & (
            F.sha2(F.col("i.evidence_json"), 256)
            == F.col("v.evidence_sha256")
        )
    )

    cleared = i.join(
        v, match, "left_semi"
    ).select("issue_id")

    return blockers.join(cleared, "issue_id", "left_anti")


def eligibility_from_remaining(persons, remaining):
    population_errors = remaining.filter(
        F.col("person_id").isNull()
        & F.col("severity").isin("ERROR", "CRITICAL")
    )

    affected = (
        remaining
        .filter(F.col("person_id").isNotNull())
        .select("person_id")
        .distinct()
    )

    eligible = (
        persons.select("person_id")
        .join(affected, "person_id", "left_anti")
    )

    return eligible, population_errors


def build_eligibility(persons, issues, decisions, dq_run_id,
                      dq_manifest_sha256):
    remaining = build_remaining_issues(
        issues, decisions, dq_run_id, dq_manifest_sha256
    )
    eligible, errors = eligibility_from_remaining(persons, remaining)
    return eligible, remaining, errors


def eligibility_counts(eligible, population_errors):
    return eligible.agg(F.count("*").alias("eligible")).crossJoin(
        population_errors.agg(F.count("*").alias("errors"))
    ).first()


def assess_counts(total, eligible, threshold, population_errors):

    require(
        type(threshold) is int and 1 <= threshold <= 100,
        "Invalid Gold threshold",
    )

    require(
        0 <= eligible <= total and population_errors >= 0,
        "Invalid eligibility counts",
    )

    return {
        "total_people": total,
        "eligible_people": eligible,
        "excluded_people": total - eligible,
        "population_errors": population_errors,
        "threshold": threshold,
        "percent": 100 * eligible / total if total else 0,
        "passed": (
            population_errors == 0
            and eligible > 0
            and 100 * eligible >= threshold * total
        ),
    }
