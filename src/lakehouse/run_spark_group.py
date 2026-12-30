"""Run existing jobs sequentially with a single SparkContext.

Every job retains its CLI, checks and output paths. A failed job aborts
the group, so downstream Airflow tasks cannot run on incomplete output.
"""
import argparse
import re
import runpy
import sys
from pathlib import Path
from time import monotonic

from spark_session import begin_group, end_group


def dq_v4_jobs(args):
    if not re.fullmatch(r"[A-Z0-9_,]*", args.disabled_rules):
        raise ValueError("Invalid disabled rules")

    common = ["--plan", args.plan]

    return [
        (
            "run_dq_rules_v4.py",
            common + ["--disabled-rules", args.disabled_rules],
        ),
        ("prepare_and_iqr_v4.py", common),
        ("run_psi_v4.py", common),
        ("build_patient_year_v4.py", common),
        ("run_isolation_forest_v4.py", common),
        ("consolidate_issues_v4.py", common),
        ("compute_dq_metrics_v4.py", common),
        ("validate_dq_publication_v4.py", common),
    ]


def jobs(args):
    if args.mode == "dq-v4":
        return dq_v4_jobs(args)

    batch = args.batch_id
    if not re.fullmatch(r"[a-f0-9]{32}", batch):
        raise ValueError("Invalid batch ID")
    if args.mode == "dq":
        if not args.revision or not re.fullmatch(r"[a-zA-Z0-9_-]+", args.revision):
            raise ValueError("Invalid revision")
        if not re.fullmatch(r"[A-Z0-9_,]*", args.disabled_rules):
            raise ValueError("Invalid disabled rules")
        cdm = f"s3a://silver/cdm/batch_id={batch}"
        dq = f"s3a://silver/dq_rechecks/batch_id={batch}/revision={args.revision}"
        common = ["--batch-id", batch, "--revision", args.revision]
        return [
            ("validate_cdm.py", ["--input", cdm, "--output", dq, "--write-mode", "errorifexists"]),
            ("run_dq_rules.py", common + ["--disabled-rules", args.disabled_rules]),
            ("prepare_and_iqr.py", common),
            ("run_psi.py", common),
            ("export_detector_issues.py", common),
            ("build_patient_year.py", common),
        ]
    if args.mode != "harmonization":
        raise ValueError("Unsupported mode")
    if not args.run_id or not re.fullmatch(r"[a-f0-9]{32}", args.run_id):
        raise ValueError("Invalid mapping run ID")
    suffix = f"batch_id={batch}/run_id={args.run_id}"
    plan = f"s3a://silver/harmonization/{suffix}/spark_plan.json"
    staging = f"s3a://silver/harmonization_staging/{suffix}"
    validation = f"s3a://silver/harmonization_validation/{suffix}"
    common = ["--plan", plan, "--output", staging]
    return [
        ("harmonize_person_mapped.py", common),
        ("harmonize_events_mapped.py", common),
        ("validate_cdm.py", ["--input", staging, "--output", validation,
                             "--write-mode", "errorifexists", "--preview"]),
    ]


def execute(mode, stages, root=None):
    root = Path(root) if root else Path(__file__).resolve().parent
    original_argv = sys.argv
    total_start = monotonic()
    feature_cache = None
    try:
        begin_group(f"MedHarmoniQ-Grouped-{mode}")
        if mode == "dq-v4":
            import dq_feature_cache_v4 as feature_cache
            feature_cache.begin()
        for index, (name, argv) in enumerate(stages, 1):
            path = root / name
            sys.argv = [str(path), *argv]
            start = monotonic()
            print(f"GROUP STAGE {index}/{len(stages)}: {name}", flush=True)
            runpy.run_path(str(path), run_name="__main__")
            print(f"GROUP STAGE SUCCESS: {name} ({monotonic() - start:.2f}s)",
                  flush=True)
    finally:
        sys.argv = original_argv
        try:
            if feature_cache is not None:
                feature_cache.end()
        finally:
            end_group()
    print(f"SPARK GROUP SUCCESS: {mode} ({monotonic() - total_start:.2f}s)", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["dq", "dq-v4", "harmonization"])
    parser.add_argument("--batch-id")
    parser.add_argument("--plan", default="/execution-plan.json")
    parser.add_argument("--revision")
    parser.add_argument("--run-id")
    parser.add_argument("--disabled-rules", default="")
    args = parser.parse_args()
    if args.mode != "dq-v4" and not args.batch_id:
        parser.error("--batch-id is required for legacy modes")

    execute(args.mode, jobs(args))


if __name__ == "__main__":
    main()
