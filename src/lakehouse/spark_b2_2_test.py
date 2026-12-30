"""Distributed B2.2 functional test; no Bronze/Silver writes."""
from collections import Counter
from copy import deepcopy
from time import monotonic
from unittest.mock import patch

from pyspark.sql import functions as F
from spark_session import create_spark_session, finish_spark_session
import stage_harmonization_v4 as stage
from vocabulary_resolver import VocabularyResolver


def check(actual, expected, name):
    if actual != expected:
        raise RuntimeError(f"{name}: expected {expected!r}, got {actual!r}")
    print("PASS:", name)


def main():
    spark = create_spark_session("MedHarmoniQ-B2.2-Regression")
    spark.sparkContext.setLogLevel("WARN")
    started = monotonic()
    try:
        tables = ["person", "condition_occurrence", "measurement", "drug_exposure"]
        raw = spark.createDataFrame([
            ("R002", "P002", "1980", "F"),
            ("R001", "P001", "1970", "M"),
            ("DUP", "P001", "1970", "M"),
            ("DUP", "P002", "1980", "F"),
            (None, "P001", "1970", "M"),
            ("R005", "P003", "bad", "M"),
        ], "source_record_id STRING, person_source_value STRING, year_of_birth STRING, gender STRING")
        for col, value in {
            "condition_code": "I50.0", "event_date": "2026-01-01",
            "heart_rate": "80", "drug_code": "TEST", "drug_start_date": "2026-01-01",
            "drug_days_supply": "3",
        }.items():
            raw = raw.withColumn(col, F.lit(value))
        dataset = {
            "dataset_id": "file-0000", "tables": tables,
            "source": {"total_rows": 6}, "gender_map": "M_F",
            "date_formats": {"event_date": "YYYY-MM-DD", "drug_start_date": "YYYY-MM-DD"},
            "measurements": [{"slot": "heart_rate", "label": "Heart rate", "unit": "bpm"}],
        }
        plan = {
            "source": "b22_test", "batch_id": "a"*32, "approval_id": "b"*32,
            "plan_sha256": "c"*64, "status": "READY", "issues": [],
            "datasets": [dataset], "tables": tables,
        }
        large = deepcopy(plan)
        large["datasets"][0]["source"]["total_rows"] = 10000000
        large["datasets"][0]["measurements"] *= 8
        check(stage.stage_shuffle_partitions(plan, 8), 8, "small shuffle policy")
        check(stage.stage_shuffle_partitions(large, 8), 800, "fan-out shuffle policy")
        class Cache:
            def read(self, dataset):
                return raw
            def close(self):
                pass

        resolver = VocabularyResolver.__new__(VocabularyResolver)
        resolver.spark = spark
        resolver.active = spark.createDataFrame([
            (100, "I50.0", "ICD10", "Condition", None),
            (200, "C", "SNOMED", "Condition", "S"),
            (8507, "M", "Gender", "Gender", "S"),
            (8532, "F", "Gender", "Gender", "S"),
            (300, "8867-4", "LOINC", "Measurement", "S"),
            (400, "/min", "UCUM", "Unit", "S"),
        ], "concept_id INT, concept_code STRING, vocabulary_id STRING, domain_id STRING, standard_concept STRING")
        resolver.standard = resolver.active.filter(F.col("standard_concept") == "S")
        resolver.relationship = (
            spark.createDataFrame([(100, 200, "Maps to")],
                                  "concept_id_1 INT, concept_id_2 INT, relationship_id STRING")
            .withColumn("invalid_reason", F.lit(None).cast("string"))
            .withColumn("valid_start_date", F.lit("2000-01-01").cast("date"))
            .withColumn("valid_end_date", F.lit("2099-12-31").cast("date"))
        )
        saved, schemas, report = {}, {}, {}
        def capture(df, base, name):
            saved[name], schemas[name] = df.collect(), df.schema
        with patch.object(stage, "VocabularyResolver", return_value=resolver), \
             patch.object(stage, "write_delta", side_effect=capture), \
             patch.object(stage, "write_report", side_effect=lambda s, p, r: report.update(r)):
            stage.execute(spark, plan, "d"*32, Cache())
        check(report["tables"], dict.fromkeys(tables, 2), "OMOP row counts")
        check(len(saved), 10, "artifact count")
        check(sorted((r["_person_key"], r["person_id"]) for r in saved["_person_key_map"]),
              [("P001", 1), ("P002", 2)], "deterministic person IDs")
        for table in tables[1:]:
            pk = stage.SCHEMA[table]["primary_key"]
            check(sorted((r["_record_key"], r[pk]) for r in saved[f"_{table}_lineage"]),
                  [("R001", 1), ("R002", 2)], table + " deterministic event IDs")
        check(len(saved["_person_lineage"]), 5, "person lineage")
        check({r["condition_concept_id"] for r in saved["condition_occurrence"]}, {200}, "ICD resolution")
        check({(r["measurement_concept_id"], r["unit_concept_id"]) for r in saved["measurement"]},
              {(300, 400)}, "LOINC and UCUM resolution")
        check({r["drug_concept_id"] for r in saved["drug_exposure"]}, {0}, "unknown drug remains unmapped")
        expected = Counter({("person", "INVALID_YEAR_OF_BIRTH"): 1})
        for table in tables[1:]:
            expected.update({(table, "DUPLICATE_SOURCE_RECORD_ID"): 2,
                             (table, "MISSING_SOURCE_RECORD_ID"): 1,
                             (table, "PERSON_NOT_AVAILABLE"): 1})
        check(Counter((r["target_table"], r["reason_code"]) for r in saved["_quarantine"]),
              expected, "quarantine rows")
        check({(r["target_table"], r["reason_code"]): r["count"]
               for r in report["record_quarantine_summary"]}, dict(expected), "report reconciliation")
        check(report["record_quarantine_count"], 13, "quarantine total")
        check(report["status"], "STAGED_PARTIAL", "stage status")

        pm = spark.createDataFrame(saved["_person_key_map"], schemas["_person_key_map"])
        df = spark.createDataFrame(saved["measurement"], schemas["measurement"])
        for bad, error in [
            (df.unionByName(df), "invalid primary key"),
            (df.withColumn("measurement_date", F.lit(None).cast("date")), "missing required values"),
            (df.withColumn("person_id", F.lit(999)), "orphan person ID"),
        ]:
            try:
                stage.verify_cdm(bad, "measurement", pm)
            except RuntimeError as exc:
                check(str(exc), "measurement: " + error, error + " rejected")
            else:
                raise RuntimeError("Missing rejection: " + error)
        print("RESULT: B2.2_SPARK_SECONDS=", round(monotonic() - started, 3))
        print("PASS: B2.2 SPARK REGRESSION")
    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
