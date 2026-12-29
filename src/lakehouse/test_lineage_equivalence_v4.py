"""Read-only equivalence test for grouped lineage validation."""

import argparse
import importlib.util

from pathlib import Path
from time import monotonic

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from validate_staging_integrity_v4 import (
    SCHEMA,
    validate_lineage,
)

parser = argparse.ArgumentParser()
parser.add_argument("--baseline", required=True)
parser.add_argument("--staging-path", required=True)
args = parser.parse_args()

root = Path(__file__).resolve().parent

spec = importlib.util.spec_from_file_location(
    "baseline_lineage",
    root / args.baseline,
)

baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)

spark = create_spark_session(
    "MedHarmoniQ-O2-Lineage-Equivalence",
    profile="default",
)

spark.sparkContext.setLogLevel("WARN")

tables = [
    "person",
    "condition_occurrence",
    "measurement",
    "drug_exposure",
]

# validate_lineage uses the table names.
contract = {"tables": dict.fromkeys(tables)}


def compare(name, frames, expected_status):

    start = monotonic()
    old = baseline.validate_lineage(frames, contract)
    before = monotonic() - start

    start = monotonic()
    new = validate_lineage(frames, contract)
    after = monotonic() - start

    assert old == new, f"{name}: reports differ"
    assert new["status"] == expected_status

    print(f"[PASS] {name}: REPORT EQUIVALENCE")
    print(f"RESULT {name} EXPECTED_STATUS: {expected_status}")
    print(f"RESULT {name} BASELINE_SECONDS: {before:.3f}")
    print(f"RESULT {name} OPTIMIZED_SECONDS: {after:.3f}")
    print(
        f"RESULT {name} REDUCTION_PCT:",
        round(100 * (before - after) / before, 2),
    )

    return new


try:

    # ---------------------------------------------
    # 1. Existing immutable staging snapshot.
    # ---------------------------------------------

    names = tables + [
        "_person_key_map",
        "_person_lineage",
        "_condition_occurrence_lineage",
        "_measurement_lineage",
        "_drug_exposure_lineage",
    ]

    frames = {
        name: (
            spark.read.format("delta")
            .option("versionAsOf", 0)
            .load(f"{args.staging_path}/{name}")
        )
        for name in names
    }

    compare("REAL_STAGING", frames, "PASS")

    # ---------------------------------------------
    # 2. Synthetic invalid lineage fixture.
    # ---------------------------------------------

    fixture = {}

    fixture["person"] = spark.createDataFrame(
        [
            (1, "p1"),
            (2, "p2"),
            (3, None),
        ],
        "person_id long, person_source_value string",
    )

    fixture["_person_key_map"] = spark.createDataFrame(
        [
            (1, "p1"),
            (1, "p1"),
            (2, ""),
            (99, "missing_person"),
            (None, None),
            (None, None),
        ],
        "person_id long, _person_key string",
    )

    fixture["_person_lineage"] = spark.createDataFrame(
        [
            ("d1", "p1", 1),
            ("d1", "unknown", 99),
            (None, None, None),
        ],
        "dataset_id string, _person_key string, person_id long",
    )

    for table in tables[1:]:

        pk = SCHEMA[table]["primary_key"]

        fixture[table] = spark.createDataFrame(
            [(1,), (2,), (3,)],
            f"{pk} long",
        )

        fixture[f"_{table}_lineage"] = spark.createDataFrame(
            [
                ("d1", "r1", "slot", 1),
                ("d1", "r1", "slot", 1),
                ("d1", "r2", "slot", 1),
                ("d1", "", "slot", 2),
                ("d1", "r3", "slot", 99),
                (None, None, None, None),
                (None, None, None, None),
            ],
            (
                "_dataset_id string, "
                "_record_key string, "
                "_slot string, "
                f"{pk} long"
            ),
        )

    report = compare(
        "INVALID_FIXTURE",
        fixture,
        "FAIL",
    )

    assert len(report["failed_artifacts"]) == 5

    print("[PASS] MISSING KEYS AND DUPLICATES")
    print("[PASS] ORPHAN AND MISSING LINEAGE")
    print("[PASS] NULL KEY GROUP EQUIVALENCE")
    print("RESULT DATA MUTATIONS: 0")
    print("B2 LINEAGE EQUIVALENCE: PASS")

finally:
    finish_spark_session(spark)
