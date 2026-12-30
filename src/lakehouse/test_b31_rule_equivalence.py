"""Read-only distributed comparison of the original and B3.1 SQL engines."""

import csv
import json
import re
import sys
import tempfile
import types
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from time import monotonic

from pyspark import StorageLevel
from pyspark.sql.types import (
    StructType, StructField, IntegerType, StringType,
    DoubleType, DateType, TimestampType,
)
from spark_session import begin_group, end_group

ROOT = Path(__file__).resolve().parent


def check(condition, message):
    if not condition:
        raise RuntimeError(message)
    print("PASS:", message, flush=True)


def fixtures(spark):
    schema = json.loads((ROOT / "omop_schema.json").read_text())

    kinds = {
        "integer": IntegerType,
        "character varying": StringType,
        "double precision": DoubleType,
        "date": DateType,
        "timestamp without time zone": TimestampType,
    }

    def frame(table, rows):
        fields = [
            StructField(name, kinds[spec[0]](), True)
            for name, spec in schema[table]["columns"].items()
        ]
        return spark.createDataFrame(
            spark.sparkContext.parallelize(rows, 2),
            StructType(fields),
        )

    d = date.fromisoformat
    t = datetime.fromisoformat

    old = d("2020-01-02")
    earlier = d("2020-01-01")
    future = d("2099-01-01")
    wrong = t("2020-01-03T01:00:00")

    persons = [
        dict(
            person_id=1, year_of_birth=1980,
            month_of_birth=1, day_of_birth=1,
            gender_concept_id=-1,
            birth_datetime=t("1980-01-01T00:00:00"),
        ),
        dict(
            person_id=2, year_of_birth=1840,
            month_of_birth=13, day_of_birth=32,
            birth_datetime=t("1985-01-01T00:00:00"),
        ),
        dict(person_id=3),
        dict(person_id=4, year_of_birth=2024,
             month_of_birth=1, day_of_birth=1),
        dict(person_id=4, year_of_birth=2025,
             month_of_birth=1, day_of_birth=1),
        dict(person_id=None, year_of_birth=2024),
    ]

    cond = dict(
        person_id=4, condition_concept_id=1,
        condition_start_date=old,
        condition_end_date=earlier,
        condition_start_datetime=wrong,
    )

    meas = dict(
        person_id=4, measurement_concept_id=0,
        measurement_date=old,
        measurement_datetime=wrong,
        measurement_source_value="LVEF",
        unit_source_value="bad",
        value_as_number=float("inf"),
        value_as_concept_id=1,
        range_low=80.0, range_high=10.0,
    )

    drug = dict(
        person_id=4, drug_concept_id=1,
        drug_exposure_start_date=old,
        drug_exposure_end_date=earlier,
        drug_exposure_start_datetime=wrong,
        quantity=-1.0, days_supply=-1, refills=-1,
    )

    return {
        "person": frame("person", persons),

        "condition_occurrence": frame("condition_occurrence", [
            dict(cond, condition_occurrence_id=i)
            for i in (1, 2)
        ] + [
            dict(condition_occurrence_id=3, person_id=999,
                 condition_start_date=future),
            dict(condition_occurrence_id=4, person_id=None),
            dict(condition_occurrence_id=5, person_id=3,
                 condition_start_date=old),
        ]),

        "measurement": frame("measurement", [
            dict(meas, measurement_id=i)
            for i in (1, 2)
        ] + [
            dict(measurement_id=3, person_id=999,
                 measurement_date=future,
                 measurement_source_value="LVEF"),
            dict(measurement_id=4, person_id=None,
                 measurement_source_value="unknown",
                 value_as_number=12.0),
            dict(measurement_id=5, person_id=1,
                 value_as_number=float("nan")),
            dict(measurement_id=6, person_id=1,
                 measurement_source_value=" lVeF ",
                 unit_source_value="%",
                 value_as_number=60.0),
        ]),

        "drug_exposure": frame("drug_exposure", [
            dict(drug, drug_exposure_id=i)
            for i in (1, 2)
        ] + [
            dict(drug_exposure_id=3, person_id=999,
                 drug_exposure_start_date=future,
                 drug_exposure_end_date=future,
                 days_supply=10, quantity=float("inf")),
            dict(drug_exposure_id=4, person_id=None,
                 quantity=float("nan")),
        ]),
    }


def transform_for_test(source):
    # Replace only storage I/O, not rule execution logic.

    start = source.index("    tables = {")
    end = source.index("    issues = []", start)

    source = (
        source[:start]
        + "    tables = _fixture(spark)\n\n"
        + source[end:]
    )

    substitutions = [
        (
            r'    all_issues\.write\.format\("delta"\)\.mode\("errorifexists"\)\.save\(\n        issues_path\n    \)',
            '    _capture("rule_issues", all_issues)',
        ),
        (
            r'    saved_issues = spark\.read\.format\("delta"\).*?\.load\(issues_path\)',
            '    saved_issues = _captured["rule_issues"]',
        ),
        (
            r'    summary\.write\.format\("delta"\)\.mode\("errorifexists"\)\.save\(\n        f"\{output_path\}/rule_summary"\n    \)',
            '    _capture("rule_summary", summary)',
        ),
    ]

    for pattern, replacement in substitutions:
        source, n = re.subn(
            pattern, replacement, source, flags=re.DOTALL
        )

        if n != 1:
            raise RuntimeError("Test I/O anchor mismatch")

    return source


def execute(label, sources, plan):
    captured = {}
    results = {}
    previous = {}

    def capture(name, frame):
        cached = frame.persist(StorageLevel.MEMORY_AND_DISK)
        captured[name] = cached

        columns = [
            c for c in frame.columns if c != "detected_at"
        ]

        rows = cached.select(*columns).collect()

        results[name] = (
            columns,
            Counter(tuple(row) for row in rows),
        )

    def fixture(spark):
        return {
            name: frame.persist(StorageLevel.MEMORY_AND_DISK)
            for name, frame in fixtures(spark).items()
        }

    old_argv = sys.argv
    start = monotonic()

    try:
        for module_name in (
            "remaining_rules", "row_rule_groups"
        ):
            previous[module_name] = sys.modules.get(module_name)

            module = types.ModuleType(module_name)
            sys.modules[module_name] = module

            exec(
                compile(
                    sources[module_name + ".py"],
                    module_name,
                    "exec",
                ),
                module.__dict__,
            )

        sys.argv = [
            "run_dq_rules_v4.py",
            "--plan", str(plan),
        ]

        exec(
            compile(
                transform_for_test(sources["run_dq_rules_v4.py"]),
                label,
                "exec",
            ),
            {
                "__name__": "__main__",
                "__file__": str(ROOT / "run_dq_rules_v4.py"),
                "_capture": capture,
                "_captured": captured,
                "_fixture": fixture,
            },
        )

        check(
            set(results) == {"rule_issues", "rule_summary"},
            label + " both artifacts",
        )

        print(
            f"RESULT: {label}_SECONDS={monotonic() - start:.3f}",
            flush=True,
        )

        return results

    finally:
        sys.argv = old_argv

        for frame in captured.values():
            frame.unpersist()

        for name, module in previous.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def main():
    payload = json.loads(
        Path("/execution-plan.json").read_text()
    )

    names = (
        "remaining_rules.py",
        "row_rule_groups.py",
        "run_dq_rules_v4.py",
    )

    baseline = payload["baseline"]

    optimized = {
        name: (ROOT / name).read_text()
        for name in names
    }

    from row_rule_groups import shuffle_partitions

    check(shuffle_partitions(20, 8) == 8, "small shuffle")
    check(shuffle_partitions(10_000_000, 8) == 100, "large shuffle")
    check(shuffle_partitions(100, 4) == 4, "available parallelism")

    with (ROOT / "dq_config/rule_catalog.csv").open() as handle:
        catalog = {
            r["rule_id"]
            for r in csv.DictReader(handle)
            if r["enabled"].lower() == "true"
        }

    begin_group("MedHarmoniQ-B31-Rule-Equivalence")

    try:
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "fixture.json"

            plan.write_text(json.dumps({
                "batch_id": "a" * 32,
                "dq_run_id": "b" * 32,
                "publication_sha256": "c" * 64,
                "output_prefix": "unused",
                "tables": {
                    "person": 6,
                    "condition_occurrence": 5,
                    "measurement": 6,
                    "drug_exposure": 4,
                },
            }))

            before = execute("BASELINE", baseline, plan)
            after = execute("OPTIMIZED", optimized, plan)

            for name in before:
                check(
                    before[name] == after[name],
                    name + " exact multiset equivalence",
                )

            columns, findings = after["rule_issues"]
            rid = columns.index("rule_id")
            rec = columns.index("record_id")

            observed = {row[rid] for row in findings}

            check(
                len(catalog) == 33 and observed == catalog,
                "all 33 rules triggered; missing="
                + str(sorted(catalog - observed)),
            )

            def count(rule, record):
                return sum(
                    n for row, n in findings.items()
                    if row[rid] == rule and row[rec] == record
                )

            check(
                count("CONDITION_BEFORE_BIRTH", "1") == 2,
                "duplicate parent multiplicity",
            )

            check(
                count("CONDITION_DATE_ORDER", "1") == 1,
                "row rule not multiplied",
            )

            check(
                count("CONDITION_PERSON_REFERENCE", "4") == 1,
                "null FK finding",
            )

            check(
                count("CONDITION_BEFORE_BIRTH", "5") == 0,
                "null birth boundary",
            )

            check(
                count("MEASUREMENT_UNIT_UNMAPPED", "6") == 0,
                "normalized valid unit",
            )

            print("RESULT: FINDINGS=" + str(sum(findings.values())))

    finally:
        end_group()

    print("PASS: B3.1 SPARK REGRESSION", flush=True)


if __name__ == "__main__":
    main()
