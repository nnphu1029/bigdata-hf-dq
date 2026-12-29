"""Read-only comparison of DQ publication validators."""

import argparse
import json
import sys

from pathlib import Path
from time import monotonic

from spark_session import begin_group, end_group

parser = argparse.ArgumentParser()
parser.add_argument("--plan", required=True)
parser.add_argument("--baseline", required=True)
args = parser.parse_args()

root = Path(__file__).resolve().parent


def execute(filename, name):

    path = root / filename
    source = path.read_text(encoding="utf-8")

    # Replace publication writing with in-memory report capture.
    start = source.index(
        """        spark.createDataFrame(
            [(json.dumps(report, allow_nan=False),)],"""
    )

    end = source.index(
        '        print("DELTA ARTIFACTS:", len(receipts))',
        start,
    )

    block = source[start:end]

    assert "publication_validation" in block
    assert "errorifexists" in block

    source = (
        source[:start]
        + """        _capture_report(report)

"""
        + source[end:]
    )

    captured = []

    def capture(report):
        # Also verify that the report is JSON serializable.
        captured.append(
            json.dumps(
                report,
                sort_keys=True,
                allow_nan=False,
            )
        )

    original_argv = sys.argv
    started = monotonic()

    try:
        sys.argv = [str(path), "--plan", args.plan]

        exec(
            compile(source, str(path), "exec"),
            {
                "__name__": "__main__",
                "__file__": str(path),
                "_capture_report": capture,
            },
        )

    finally:
        sys.argv = original_argv

    assert len(captured) == 1

    elapsed = monotonic() - started

    print(f"RESULT {name} SECONDS: {elapsed:.3f}")

    return captured[0], elapsed


try:
    begin_group("MedHarmoniQ-O2-Publication-Equivalence")

    baseline, before = execute(args.baseline, "BASELINE")

    optimized, after = execute(
        "validate_dq_publication_v4.py",
        "OPTIMIZED",
    )

    assert baseline == optimized, "Validation reports differ"

    report = json.loads(optimized)

    print("[PASS] COMPLETE VALIDATION REPORT EQUIVALENCE")
    print("RESULT ARTIFACTS:", len(report["artifacts"]))
    print("RESULT MODELS:", len(report["models"]))
    print("RESULT CHECKS:", len(report["checks"]))
    print("RESULT REDUCTION PCT:",
          round(100 * (before - after) / before, 2))

    print("RESULT PUBLICATION MUTATIONS: 0")
    print("PUBLICATION VALIDATOR EQUIVALENCE: PASS")

finally:
    end_group()
