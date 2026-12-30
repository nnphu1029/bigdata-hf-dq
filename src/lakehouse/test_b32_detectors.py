import ast
import json
import math
import sys
import tempfile
import types

from collections import Counter
from datetime import date, datetime
from pathlib import Path
from time import monotonic

from spark_session import begin_group, end_group
import dq_feature_cache_v4

ROOT = Path(__file__).resolve().parent

JOBS = [
    "prepare_and_iqr_v4.py",
    "run_psi_v4.py",
    "build_patient_year_v4.py",
    "run_isolation_forest_v4.py",
]

PREFIX = "s3a://silver/unused_b32_fixture/"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)
    print("PASS:", message, flush=True)


def input_data():
    people = [
        (i, 1950 + i % 35, 8507 if i % 2 else 8532)
        for i in range(1, 41)
    ]

    conditions = [
        (i, 101 + i % 3, date(2024, 2, 1))
        for i in range(1, 41)
    ]

    conditions += [
        (1, 104, date(2026, 12, 31)),
        (2, 105, None),
        (1, 101, date(2024, 1, 1)),
        (3, 0, date(2024, 1, 1)),
    ]

    drugs = [
        (i, date(year, 3, 1))
        for i in range(1, 41)
        for year in (2024, 2026)
        if i % 3
    ]

    measurements = []

    defs = [
        ("LVEF", "%"),
        ("BNP", "pg/mL"),
        ("NT-proBNP", "pg/mL"),
        ("Creatinine", "umol/L"),
        ("Potassium", "mmol/L"),
        ("Heart rate", "bpm"),
        ("Systolic BP", "mmHg"),
        ("Diastolic BP", "mmHg"),
    ]

    def add(person, concept, year, feature, unit, value):
        measurements.append((
            len(measurements) + 1,
            person, concept, date(year, 6, 1),
            datetime(year, 6, 1, 12),
            feature, unit, value, 0.0, 2000.0,
        ))

    for i in range(1, 41):
        for year in (2024, 2026):
            for j, (feature, unit) in enumerate(defs):
                value = float(
                    10 * (j + 1) + (i * (j + 3)) % 17
                )

                if j == 0:
                    value = (
                        50.0 if year == 2024 else 50.0 + i % 7
                    )
                elif year == 2026:
                    value += j * 3

                if year == 2026 and i == 40:
                    value += 500.0

                add(i, 1000 + j, year, feature, unit, value)

                if i % 7 == 0:
                    add(
                        i, 1000 + j, year, feature, unit,
                        value + 2.0 if j else value,
                    )

    add(1, None, 2024, "LVEF", "%", 42.0)
    add(2, 9999, 2024, "LVEF", "%", 30.0)
    add(3, 1001, 2026, "BNP", "bad", 99.0)
    add(4, 1001, 2026, "BNP", "pg/mL", float("nan"))
    add(5, 1001, 2026, "BNP", "pg/mL", float("inf"))
    add(6, 1001, 2026, "BNP", "pg/mL", None)
    add(7, 1001, 2023, "BNP", "pg/mL", 20.0)
    add(8, 1003, 2026, "Creatinine", "mg/dL", 1.2)

    return {
        "fixture/person": (
            people,
            "person_id INT, year_of_birth INT, gender_concept_id INT",
        ),
        "fixture/condition_occurrence": (
            conditions,
            "person_id INT, condition_concept_id INT, condition_start_date DATE",
        ),
        "fixture/drug_exposure": (
            drugs,
            "person_id INT, drug_exposure_start_date DATE",
        ),
        "fixture/measurement": (
            measurements,
            "measurement_id INT, person_id INT, measurement_concept_id INT, "
            "measurement_date DATE, measurement_datetime TIMESTAMP, "
            "measurement_source_value STRING, unit_source_value STRING, "
            "value_as_number DOUBLE, range_low DOUBLE, range_high DOUBLE",
        ),
    }


class StorageOnly(ast.NodeTransformer):

    def __init__(self):
        self.loads = self.saves = self.models = 0

    def visit_Call(self, node):
        self.generic_visit(node)

        if not isinstance(node.func, ast.Attribute):
            return node

        attr = node.func.attr
        base = node.func.value

        if attr == "load" and isinstance(base, ast.Call):
            self.loads += 1
            return ast.copy_location(ast.Call(
                ast.Name("_read", ast.Load()),
                [ast.Name("spark", ast.Load()), node.args[0]],
                [],
            ), node)

        if attr != "save":
            return node

        while isinstance(base, ast.Call) and isinstance(
            base.func, ast.Attribute
        ):
            if base.func.attr == "write":
                self.models += 1
                return ast.copy_location(ast.Call(
                    ast.Name("_model", ast.Load()),
                    node.args, [],
                ), node)

            base = base.func.value

        if not isinstance(base, ast.Attribute) or base.attr != "write":
            raise RuntimeError("Unexpected save call")

        self.saves += 1

        return ast.copy_location(ast.Call(
            ast.Name("_capture", ast.Load()),
            [base.value, node.args[0]], [],
        ), node)


def instrument(source, label, expected):
    t = StorageOnly()
    tree = ast.fix_missing_locations(t.visit(ast.parse(source)))

    if (t.loads, t.saves, t.models) != expected:
        raise RuntimeError(f"{label}: unexpected I/O anchors")

    return compile(tree, label, "exec")


def canonical(value):
    if isinstance(value, float):
        return round(value, 10) if math.isfinite(value) else str(value)

    if isinstance(value, dict):
        return {
            k: canonical(v)
            for k, v in value.items()
            if k != "detected_at"
        }

    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]

    return value


def compare_rows(rows):
    result = Counter()

    for row in rows:
        record = row.asDict(recursive=True)

        if "evidence_json" in record:
            record["evidence_json"] = json.loads(
                record["evidence_json"]
            )

        result[json.dumps(
            canonical(record),
            sort_keys=True,
            default=str,
        )] += 1

    return result


def execute(label, sources, plan, inputs):
    stored = {}
    read_count = Counter()
    models = []

    def read(spark, path):
        name = path.removeprefix(PREFIX)
        read_count[name] += 1

        rows, schema = (
            stored[name] if name in stored else inputs[name]
        )

        return spark.createDataFrame(
            spark.sparkContext.parallelize(rows, 2),
            schema,
        )

    def capture(frame, path):
        name = path.removeprefix(PREFIX)

        if not path.startswith(PREFIX) or name in stored:
            raise RuntimeError("Unexpected fixture output")

        stored[name] = (frame.collect(), frame.schema)

    def model(path):
        if not path.startswith(PREFIX + "models/"):
            raise RuntimeError("Unexpected model output")

        models.append(path)

    if label == "OPTIMIZED":
        source = (ROOT / "dq_feature_cache_v4.py").read_text()

        source = source.replace(
            'spark.read.format("delta").option("versionAsOf", 0).load(path)',
            '_read(spark, path)',
        )

        if "_read(spark, path)" not in source:
            raise RuntimeError("Cache reader anchor missing")

        original = sys.modules["dq_feature_cache_v4"]
        module = types.ModuleType("dq_feature_cache_v4")
        module.__dict__["_read"] = read

        exec(
            compile(source, "b32_test_cache", "exec"),
            module.__dict__,
        )

        sys.modules["dq_feature_cache_v4"] = module
        module.begin()

    counts = [(1,3,0), (1,3,0), (2,1,0), (1,3,2)]

    if label == "OPTIMIZED":
        counts[1] = (0,3,0)
        counts[2] = (1,1,0)

    previous_argv = sys.argv

    try:
        for i, name in enumerate(JOBS):
            start = monotonic()
            sys.argv = [name, "--plan", str(plan)]

            code = instrument(
                sources[name], name, counts[i]
            )

            exec(code, {
                "__name__": "__main__",
                "__file__": str(ROOT / name),
                "_read": read,
                "_capture": capture,
                "_model": model,
            })

            if label == "OPTIMIZED" and i == 1:
                check(
                    module.retained(),
                    "measurement cache retained after PSI",
                )

                try:
                    module.open_analysis(
                        module._entry[2].sparkSession,
                        "wrong_path",
                    )
                except RuntimeError as exc:
                    check(
                        str(exc) == "DQ feature cache identity mismatch",
                        "cache identity mismatch rejected",
                    )
                else:
                    raise RuntimeError("Cache identity guard failed")

            if label == "OPTIMIZED" and i == 2:
                check(
                    not module.retained(),
                    "measurement cache released after patient-year",
                )

            print(
                f"RESULT: {label} {name} {monotonic()-start:.3f}s",
                flush=True,
            )

        check(len(models) == 2, label + " model output paths")

        expected_reads = 1 if label == "OPTIMIZED" else 2

        check(
            read_count["features/measurement_analysis"] == expected_reads,
            label + " measurement analysis reads=" + str(expected_reads),
        )

        return stored

    finally:
        sys.argv = previous_argv

        if label == "OPTIMIZED":
            try:
                module.end()
            finally:
                sys.modules["dq_feature_cache_v4"] = original


def main():
    baseline = json.loads(
        Path("/execution-plan.json").read_text()
    )["baseline"]

    optimized = {
        name: (ROOT / name).read_text()
        for name in JOBS
    }

    inputs = input_data()

    contract = {
        "batch_id": "a" * 32,
        "dq_run_id": "b" * 32,
        "publication_sha256": "c" * 64,
        "output_prefix": "unused_b32_fixture",
        "tables": {
            name.split("/")[-1]: len(rows)
            for name, (rows, _) in inputs.items()
        },
        "artifacts": {
            name.split("/")[-1]: {"path": name, "version": 0}
            for name in inputs
        },
    }

    begin_group("MedHarmoniQ-B32-Detector-Equivalence")

    try:
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "plan.json"
            plan.write_text(json.dumps(contract))

            before = execute("BASELINE", baseline, plan, inputs)
            after = execute("OPTIMIZED", optimized, plan, inputs)

            check(
                set(before) == set(after) and len(after) == 10,
                "all ten detector artifacts",
            )

            for name in before:
                a, sa = before[name]
                b, sb = after[name]

                check(
                    [(c.name, c.dataType) for c in sa]
                    == [(c.name, c.dataType) for c in sb],
                    name + " schema",
                )

                check(
                    compare_rows(a) == compare_rows(b),
                    name + " equivalent",
                )

            for name in ("iqr_issues", "psi_issues", "if_scores"):
                check(
                    len(after[name][0]) > 0,
                    name + " positive fixture",
                )

            check(
                any(row["bin_count"] == 3 for row in after["psi_bins"][0]),
                "PSI constant reference bins",
            )

            summary = after["if_summary"][0][0].asDict()

            check(
                summary["reference_n"] >= 30
                and summary["current_n"] == 40,
                "IF sample sizes",
            )

            check(
                summary["training_partitions"] == 6
                and summary["num_trees"] == 300,
                "IF model contract",
            )

            for name in ("iqr_summary", "psi_summary"):
                check(
                    all(
                        row["measurement_concept_id"] is not None
                        and row["measurement_concept_id"] != 9999
                        for row in after[name][0]
                    ),
                    name + " null and insufficient group exclusion",
                )

            old_argv = sys.argv

            def read_bad(spark, path):
                rows, schema = after["features/patient_year"]
                from pyspark.sql import functions as F

                return spark.createDataFrame(rows, schema).withColumn(
                    "batch_id",
                    F.when(F.col("person_id") == 1, F.lit("wrong"))
                    .otherwise(F.col("batch_id")),
                )

            def reject_output(*args):
                raise RuntimeError("Invalid lineage reached output")

            try:
                sys.argv = [JOBS[-1], "--plan", str(plan)]

                exec(
                    instrument(
                        optimized[JOBS[-1]], JOBS[-1], (1,3,2)
                    ),
                    {
                        "__name__": "__main__",
                        "__file__": str(ROOT / JOBS[-1]),
                        "_read": read_bad,
                        "_capture": reject_output,
                        "_model": reject_output,
                    },
                )

            except RuntimeError as exc:
                check(
                    str(exc) == "Patient-year lineage mismatch",
                    "IF bad lineage rejected",
                )
            else:
                raise RuntimeError("IF lineage guard failed")
            finally:
                sys.argv = old_argv

    finally:
        end_group()

    print("PASS: B3.2 SPARK REGRESSION", flush=True)


if __name__ == "__main__":
    main()
