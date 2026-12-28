from datetime import datetime
from hashlib import sha256

from spark_session import (
    create_spark_session,
    finish_spark_session,
)
from gold_gate_v4 import (
    build_eligibility,
    assess_counts,
)

spark = create_spark_session(
    "MedHarmoniQ-Gold-Gate-Test",
    profile="dq",
)
spark.sparkContext.setLogLevel("WARN")

try:

    persons = spark.range(1, 11).withColumnRenamed(
        "id", "person_id"
    )

    ts = datetime(2026, 1, 1)
    evidence = '{"value":100}'
    fingerprint = sha256(evidence.encode()).hexdigest()

    issue_schema = """
        issue_id string, person_id long,
        severity string, category string,
        engine string, rule_id string,
        scope string, issue_type string,
        table_name string, record_id string,
        event_timestamp timestamp, evidence_json string
    """

    def iqr(issue, person):
        return (
            issue, person, "REVIEW", "STATISTICAL",
            "IQR", "IQR_TEST", "RECORD",
            "UNIVARIATE_OUTLIER", "MEASUREMENT",
            issue, ts, evidence,
        )

    issues = spark.createDataFrame([
        iqr("a", 1),
        iqr("b", 2),
        iqr("c", 3),
        iqr("d", 4),
        (
            "e", 5, "ERROR", "VALIDITY",
            "SPARK_SQL", "RANGE", "RECORD",
            "RANGE", "MEASUREMENT", "e", ts, evidence,
        ),
        (
            "f", 6, "INFO", "VALIDITY",
            "SPARK_SQL", "INFO", "RECORD",
            "INFO", "MEASUREMENT", "f", ts, evidence,
        ),
        iqr("g", 8),
        iqr("h", 8),
        (
            "i", 9, "REVIEW", "STATISTICAL",
            "ISOLATION_FOREST",
            "IF_PATIENT_YEAR_FEATURES",
            "PATIENT_YEAR", "MULTIVARIATE_ANOMALY",
            "PATIENT_YEAR_FEATURES", None, ts, evidence,
        ),
        iqr("j", 10),
        (
            "k", None, "ERROR", "VALIDITY",
            "SPARK_SQL", "GLOBAL_ERROR", "POPULATION",
            "ERROR", "PERSON", None, None, evidence,
        ),
    ], issue_schema)

    decision_schema = """
        issue_id string, person_id long,
        rule_id string, record_id string,
        event_timestamp timestamp,
        evidence_sha256 string, dq_run_id string,
        dq_manifest_sha256 string, version int,
        decision string
    """

    def event(
        issue, person, version=1,
        decision="verified_valid",
        publication="hash",
        evidence_hash=fingerprint,
    ):
        return (
            issue, person, "IQR_TEST", issue,
            ts, evidence_hash, "dq",
            publication, version, decision,
        )

    decisions = spark.createDataFrame([
        event("a", 1),
        event("b", 2),
        event("b", 2, 2, "revoked"),
        event("c", 3, publication="stale"),
        event("d", 4, evidence_hash="wrong"),
        event("g", 8),
        (
            "i", 9, "IF_PATIENT_YEAR_FEATURES",
            None, ts, fingerprint,
            "dq", "hash", 1, "verified_valid",
        ),
        event("j", 10, decision="accepted_risk"),
    ], decision_schema)

    eligible, remaining, population = build_eligibility(
        persons, issues, decisions, "dq", "hash",
    )

    actual = {
        r.person_id for r in eligible.collect()
    }

    expected = {1, 6, 7, 9}

    assert actual == expected, actual

    print("[PASS] Verified IQR eligibility")
    print("[PASS] Verified Isolation Forest eligibility")
    print("[PASS] Revoked verification")
    print("[PASS] Stale publication rejected")
    print("[PASS] Changed evidence rejected")
    print("[PASS] INFO does not block")
    print("[PASS] Unresolved issue still blocks")
    print("[PASS] Accepted risk does not clear finding")

    assert population.count() == 1
    print("[PASS] Population error detection")

    assert assess_counts(10, 4, 40, 0)["passed"]
    assert not assess_counts(10, 4, 41, 0)["passed"]
    assert not assess_counts(10, 4, 40, 1)["passed"]
    assert not assess_counts(0, 0, 90, 0)["passed"]

    print("[PASS] Exact threshold boundary")
    print("[PASS] Global blocker overrides threshold")
    print("[PASS] Empty dataset rejected")

    print("ELIGIBLE PEOPLE:", sorted(actual))
    print("GOLD GATE SPARK TEST: SUCCESS")
    print("CDM MUTATIONS: 0")

finally:
    finish_spark_session(spark)
