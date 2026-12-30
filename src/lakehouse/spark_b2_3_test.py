"""Compare baseline and optimized validation on the same Spark input."""
import argparse
import contextlib
import importlib.util
import io
from datetime import date
from pathlib import Path
from time import monotonic

from spark_session import create_spark_session, finish_spark_session
from spark_integrity_test_v4 import make_frame, person, measurement
import validate_staging_integrity_v4 as optimized
from validate_staging_schema_v4 import validation_shuffle_partitions


def check(condition, message):
    if not condition:
        raise RuntimeError(message)
    print("PASS:", message, flush=True)


def fixture(spark, invalid):
    tables = ["person", "condition_occurrence", "measurement", "drug_exposure"]
    records = [person(person_source_value="p1"), person(person_id=2, person_source_value="p2")]
    if invalid:
        records = [records[0], records[0], person(person_id=None, year_of_birth=None, person_source_value=None)]
    frames = {"person": make_frame(spark, "person", records)}
    pmap = [(1, "p1"), (2, "p2")]
    pline = [("d", "r1", "p1", 1), ("d", "r2", "p2", 2)]
    if invalid:
        pmap = [(1, "p1"), (1, "p1"), (2, ""), (99, "missing"), (None, None), (None, None)]
        pline = [("d", "r1", "p1", 1), ("d", "r9", "missing", 99), (None, None, None, None)]
    frames["_person_key_map"] = spark.createDataFrame(pmap, "person_id INT, _person_key STRING")
    frames["_person_lineage"] = spark.createDataFrame(pline, "dataset_id STRING, source_record_id STRING, _person_key STRING, person_id INT")
    day = date(2026, 1, 1)
    base = {
        "condition_occurrence": {"condition_concept_id": 0, "condition_type_concept_id": 0, "condition_start_date": day},
        "measurement": measurement(),
        "drug_exposure": {"drug_concept_id": 0, "drug_type_concept_id": 0, "drug_exposure_start_date": day, "drug_exposure_end_date": day},
    }
    counts = {"person": len(records)}
    for table in tables[1:]:
        pk = optimized.SCHEMA[table]["primary_key"]
        keys = [(1, 1), (2, 2)]
        if table == "drug_exposure" and not invalid:
            keys = []
        if invalid:
            keys = [(1, 1), (1, 1), (None, None), (3, 999), (4, 2)]
        data = [dict(base[table], **{pk: event_id, "person_id": pid}) for event_id, pid in keys]
        frames[table] = make_frame(spark, table, data)
        counts[table] = len(data)
        lineage = [("d", str(event_id), "slot", event_id) for event_id, _ in keys]
        if invalid:
            lineage = [("d", "r1", "slot", 1), ("d", "r1", "slot", 1),
                       ("d", "", "slot", 3), ("d", "r9", "slot", 99),
                       (None, None, None, None), (None, None, None, None)]
        frames[f"_{table}_lineage"] = spark.createDataFrame(
            lineage, f"_dataset_id STRING, _record_key STRING, _slot STRING, {pk} INT")
    q = [("d", None, "person", "person", "MISSING_PERSON_KEY"),
         ("d", "r1", "slot", "measurement", "TEST_REASON")]
    if invalid:
        q += [(None, None, "", None, None), ("", "", None, "INVALID", "")]
    frames["_quarantine"] = spark.createDataFrame(
        q, "dataset_id STRING, source_record_id STRING, semantic_slot STRING, target_table STRING, reason_code STRING")
    return frames, {"tables": counts, "record_quarantine_count": len(q) + int(invalid)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True)
    args = parser.parse_args()
    path = Path(__file__).resolve().parent / args.baseline
    spec = importlib.util.spec_from_file_location("b23_baseline", path)
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    spark = create_spark_session("MedHarmoniQ-B2.3-Equivalence")
    spark.sparkContext.setLogLevel("WARN")
    try:
        contract = {"tables": {"person": 1}, "record_quarantine_count": 0,
                    "details": {"person": {"accepted_observations": 1}}}
        check(validation_shuffle_partitions(contract, 8) == 8, "small shuffle")
        contract["details"]["person"]["accepted_observations"] = 10000000
        check(validation_shuffle_partitions(contract, 8) == 100, "large lineage shuffle")
        for invalid in (False, True):
            frames, contract = fixture(spark, invalid)
            name = "INVALID" if invalid else "VALID"
            expected = "FAIL" if invalid else "PASS"
            for method in ("validate_integrity", "validate_lineage", "validate_quarantine"):
                results, times = [], []
                for module in (baseline, optimized):
                    started = monotonic()
                    with contextlib.redirect_stdout(io.StringIO()):
                        result = getattr(module, method)(frames, contract)
                    times.append(monotonic() - started)
                    results.append(result)
                check(results[0] == results[1], f"{name} {method} report equivalence")
                check(results[1]["status"] == expected, f"{name} {method} status")
                print(f"RESULT: {name} {method} baseline={times[0]:.3f}s optimized={times[1]:.3f}s", flush=True)
                if invalid and method == "validate_integrity":
                    report = results[1]
                    check(report["tables"]["measurement"]["actual_rows"] == 5, "duplicate FK does not multiply rows")
                    check(report["tables"]["measurement"]["orphan_person_fk"] == 3, "null and missing FK counted")
        frames, _ = fixture(spark, False)
        frames["_quarantine"] = frames["_quarantine"].limit(0)
        contract = {"record_quarantine_count": 0}
        check(baseline.validate_quarantine(frames, contract) ==
              optimized.validate_quarantine(frames, contract), "empty quarantine equivalence")
        print("PASS: B2.3 SPARK REGRESSION", flush=True)
    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
