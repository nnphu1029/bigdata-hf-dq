import ast
import json
import sys
import tempfile

from collections import Counter
from datetime import datetime
from pathlib import Path
from time import monotonic

from spark_session import begin_group, end_group, create_spark_session

ROOT = Path(__file__).resolve().parent

JOBS = (
    "consolidate_issues_v4.py",
    "compute_dq_metrics_v4.py",
    "validate_dq_publication_v4.py",
)

PREFIX = "s3a://silver/unused_b33_fixture/"

LINEAGE = {
    "batch_id": "a" * 32,
    "dq_run_id": "b" * 32,
    "publication_sha256": "c" * 64,
}

L = ", ".join(k + " STRING" for k in LINEAGE)
TS = datetime(2026, 6, 1, 12)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)
    print("PASS:", message, flush=True)


def fixture():
    data = {}

    def put(name, rows, schema):
        data[name] = (
            [dict(row, **LINEAGE) for row in rows],
            schema + ", " + L,
        )

    data["fixture/person"] = (
        [(1,), (2,), (3,), (4,)], "person_id INT"
    )
    data["fixture/condition_occurrence"] = (
        [(10,), (11,)], "condition_occurrence_id INT"
    )
    data["fixture/measurement"] = (
        [(20,), (21,), (22,)], "measurement_id INT"
    )
    data["fixture/drug_exposure"] = (
        [], "drug_exposure_id INT"
    )

    issue_schema = (
        "engine STRING, rule_id STRING, category STRING, severity STRING, "
        "scope STRING, table_name STRING, record_id STRING, person_id LONG, "
        "event_timestamp TIMESTAMP, evidence_json STRING, detected_at TIMESTAMP"
    )

    def finding(engine, rule, severity, table, record, person, scope="RECORD"):
        return dict(
            engine=engine,
            rule_id=rule,
            category="STATISTICAL" if engine != "SPARK_SQL" else "TEST",
            severity=severity,
            table_name=table,
            record_id=record,
            person_id=person,
            scope=scope,
            event_timestamp=TS,
            evidence_json=json.dumps({"rule": rule}),
            detected_at=TS,
        )

    rule = [
        finding("SPARK_SQL", "A", "WARNING", "MEASUREMENT", "20", 1),
        finding("SPARK_SQL", "B", "REVIEW", "MEASUREMENT", "20", 1),
        finding("SPARK_SQL", "C", "ERROR", "CONDITION_OCCURRENCE", "10", 99),
        finding("SPARK_SQL", "D", "INFO", "MEASUREMENT", "21", 2),
        finding("SPARK_SQL", "E", "REVIEW", "CONDITION_OCCURRENCE", "11", None),
    ]

    put("rule_issues", rule, issue_schema)

    for path, engine, rid, table, rec, person, scope in (
        ("iqr_issues", "IQR", "IQR_lvef", "MEASUREMENT", "20", 1, "RECORD"),
        ("psi_issues", "PSI", "PSI_lvef", "MEASUREMENT", None, None, "POPULATION"),
        ("if_issues", "ISOLATION_FOREST", "IF_PATIENT_YEAR_FEATURES",
         "PATIENT_YEAR_FEATURES", None, 3, "PATIENT_YEAR"),
    ):
        put(
            path,
            [dict(finding(engine, rid, "REVIEW", table, rec, person, scope),
                  issue_type=rid)],
            issue_schema + ", issue_type STRING",
        )

    put("rule_summary",
        [dict(issue_count=1) for _ in rule] + [dict(issue_count=0)],
        "issue_count LONG")

    put("iqr_summary", [dict(outlier_count=1)], "outlier_count LONG")
    put("psi_summary", [dict(psi=0.3), dict(psi=0.01)], "psi DOUBLE")
    put("psi_bins", [dict(bin_id=1), dict(bin_id=2)], "bin_id INT")

    put("if_scores",
        [dict(anomaly_label=i) for i in (-1, 1, 1)],
        "anomaly_label INT")

    put("if_summary",
        [dict(scored_n=3, current_n=3, anomaly_count=1)],
        "scored_n LONG, current_n LONG, anomaly_count LONG")

    put("features/measurement_analysis",
        [dict(measurement_id=i) for i in (20, 21, 22)],
        "measurement_id INT")

    put("features/patient_year",
        [dict(person_id=i) for i in (1, 2, 3)],
        "person_id INT")

    return data


class IOOnly(ast.NodeTransformer):
    def __init__(self):
        self.loads = self.saves = self.reports = 0

    def visit_Call(self, node):
        self.generic_visit(node)

        if not isinstance(node.func, ast.Attribute):
            return node

        attr, base = node.func.attr, node.func.value

        if attr == "load" and isinstance(base, ast.Call):
            self.loads += 1
            return ast.copy_location(ast.Call(
                ast.Name("_read", ast.Load()),
                [ast.Name("spark", ast.Load()), node.args[0]], [],
            ), node)

        if attr not in ("save", "text"):
            return node

        while isinstance(base, ast.Call) and isinstance(base.func, ast.Attribute):
            base = base.func.value

        if not isinstance(base, ast.Attribute) or base.attr != "write":
            raise RuntimeError("Unexpected writer")

        if attr == "text":
            self.reports += 1
            return ast.copy_location(ast.Call(
                ast.Name("_report", ast.Load()),
                [ast.Name("report", ast.Load())], [],
            ), node)

        self.saves += 1

        return ast.copy_location(ast.Call(
            ast.Name("_capture", ast.Load()),
            [base.value, node.args[0]], [],
        ), node)


def instrument(source, name, optimized):
    if name == JOBS[2]:
        a = source.index("            metadata_path = jvm.")
        b = source.index("            model_receipts[name]", a)

        source = source[:a] + (
            '            check(f"{name}: model metadata", _model_exists(path))\n\n'
        ) + source[b:]

        if optimized:
            if source.count("combined.collect()") != 1:
                raise RuntimeError("Missing batched aggregate anchor")
            source = source.replace(
                "combined.collect()", "_collect(combined)"
            )

    t = IOOnly()
    tree = ast.fix_missing_locations(t.visit(ast.parse(source)))

    counts = {
        JOBS[0]: (1, 2, 0),
        JOBS[1]: (1, 2, 0),
        JOBS[2]: (1, 0, 1),
    }

    if (t.loads, t.saves, t.reports) != counts[name]:
        raise RuntimeError("Unexpected I/O anchors: " + name)

    return compile(tree, name, "exec")


def execute(name, source, plan, data, optimized=False, expected_error=None):
    outputs = {}
    reports = []
    models = []
    batches = []

    def read(spark, path):
        rows, schema = data[path.removeprefix(PREFIX)]
        return spark.createDataFrame(
            spark.sparkContext.parallelize(rows, 2), schema
        )

    def capture(frame, path):
        if not path.startswith(PREFIX):
            raise RuntimeError("Unexpected output path")
        outputs[path.removeprefix(PREFIX)] = (frame.collect(), frame.schema)

    def report(value):
        reports.append(value)

    def model_exists(path):
        models.append(path)
        return path in {
            PREFIX + "models/if_preprocessing",
            PREFIX + "models/isolation_forest",
        }

    def collect(frame):
        batches.append(1)
        return frame.collect()

    old_argv = sys.argv
    start = monotonic()

    try:
        sys.argv = [name, "--plan", str(plan)]

        exec(instrument(source, name, optimized), {
            "__name__": "__main__",
            "__file__": str(ROOT / name),
            "_read": read,
            "_capture": capture,
            "_report": report,
            "_model_exists": model_exists,
            "_collect": collect,
        })

    except RuntimeError as exc:
        if expected_error is None or not str(exc).startswith(expected_error):
            raise

        check(
            not outputs and not reports,
            "no output on " + expected_error,
        )

        print("PASS: rejected", str(exc), flush=True)
        return {}, None

    finally:
        sys.argv = old_argv

    if expected_error is not None:
        raise RuntimeError("Expected rejection: " + expected_error)

    if name == JOBS[2]:
        check(len(reports) == 1 and len(models) == 2, "validation receipts")

        if optimized:
            check(
                len(batches) == 4,
                "16 artifact statistics in 4 collect batches",
            )

    label = "OPTIMIZED" if optimized else "BASELINE"
    print(f"RESULT: {label} {name} {monotonic()-start:.3f}s")

    return outputs, reports[0] if reports else None


def normalized(rows):
    return Counter(
        json.dumps(
            {
                k: v for k, v in r.asDict(recursive=True).items()
                if k != "computed_at"
            },
            sort_keys=True, default=str,
        )
        for r in rows
    )


def compare(a, b):
    check(set(a) == set(b), "artifact set equivalence")

    for name in a:
        ar, sa = a[name]
        br, sb = b[name]

        check(
            [(x.name, x.dataType) for x in sa]
            == [(x.name, x.dataType) for x in sb],
            name + " schema",
        )

        check(
            normalized(ar) == normalized(br),
            name + " exact row equivalence",
        )


def main():
    baseline = json.loads(
        Path("/execution-plan.json").read_text()
    )["baseline"]

    opt = {name: (ROOT / name).read_text() for name in JOBS}
    data = fixture()

    contract = {
        **LINEAGE,
        "source": "b33_fixture",
        "approval_id": "d" * 32,
        "attempt_id": "e" * 32,
        "partial": False,
        "record_quarantine_count": 0,
        "output_prefix": "unused_b33_fixture",
        "tables": {
            n.split("/")[-1]: len(rows)
            for n, (rows, _) in data.items()
            if n.startswith("fixture/")
        },
        "artifacts": {
            n.split("/")[-1]: {"path": n, "version": 0}
            for n in data if n.startswith("fixture/")
        },
    }

    begin_group("MedHarmoniQ-B33-Equivalence")

    try:
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "plan.json"
            plan.write_text(json.dumps(contract))

            before, after = dict(data), dict(data)

            for job in JOBS[:2]:
                a, _ = execute(job, baseline[job], plan, before)
                b, _ = execute(job, opt[job], plan, after, True)

                compare(a, b)

                before.update(a)
                after.update(b)

            _, a = execute(JOBS[2], baseline[JOBS[2]], plan, before)
            _, b = execute(JOBS[2], opt[JOBS[2]], plan, after, True)

            check(
                a == b and len(b["checks"]) == 37,
                "complete validation report equivalence (37 checks)",
            )

            s = b["summary"]

            check(
                s["total_people"] == 4
                and s["affected_people"] == 2
                and s["dq_score_pct"] == 50.0,
                "patient metrics",
            )

            check(
                s["total_records"] == 9
                and s["affected_records"] == 3
                and s["unmatched_person_ids"] == 1,
                "record metrics and orphan person",
            )

            check(
                s["total_issues"] == 8
                and s["open_issues"] == 7,
                "INFO excluded from actionable",
            )

            bad = dict(data)
            rows, schema = bad["rule_issues"]
            bad["rule_issues"] = (rows + [rows[0]], schema)

            execute(
                JOBS[0], opt[JOBS[0]], plan,
                bad, True, "Duplicate issue IDs",
            )

            bad = dict(after)
            rows, schema = bad["consolidated/issues_detail"]
            altered = [r.asDict() for r in rows]

            index = [
                i for i, r in enumerate(altered)
                if r["scope"] == "RECORD"
                and r["severity"] != "INFO"
            ]

            altered[index[0]]["table_name"] = "UNKNOWN"
            altered[index[1]]["record_id"] = None

            bad["consolidated/issues_detail"] = (altered, schema)

            execute(
                JOBS[1], opt[JOBS[1]], plan,
                bad, True, "Unmatched record findings: 2",
            )

            bad = dict(after)
            rows, schema = bad["psi_bins"]

            bad["psi_bins"] = (
                [dict(rows[0], batch_id="wrong"), rows[1]],
                schema,
            )

            execute(
                JOBS[2], opt[JOBS[2]], plan,
                bad, True, "psi_bins: lineage",
            )

            from compute_dq_metrics_v4 import membership

            spark = create_spark_session(
                "B33-membership", profile="dq"
            )

            left = spark.createDataFrame(
                [(1,), (1,), (None,), (2,)], "k INT"
            )
            right = spark.createDataFrame(
                [(1,), (1,), (None,), (3,)], "k INT"
            )

            rows = membership(left, right, ["k"]).collect()

            check(
                sum(r["_present"] for r in rows if r["_affected"]) == 2
                and sum(
                    1 for r in rows if not r["_present"] and r["_affected"]
                ) == 2,
                "duplicate and null membership semantics",
            )

    finally:
        end_group()

    print("PASS: B3.3 SPARK REGRESSION", flush=True)


if __name__ == "__main__":
    main()
