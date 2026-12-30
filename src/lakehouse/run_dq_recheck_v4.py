"""Run the existing DQ pipeline against a correction revision."""

import argparse
import json
import os
import re
import subprocess
import tempfile
import uuid

from pathlib import Path
from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.statistical_ledger_v4 import lock
from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.recheck_ledger_v4 import register_recheck
from lakehouse.b42_rule_comparison_v4 import MARKER, bind_receipt

from lakehouse.revision_dq_reader_v4 import (
    build_revision_contract,
    verify_artifact,
    require,
)

from lakehouse.dq_publication_v4 import build_manifest

from lakehouse.silver_publication_v4 import read_json, write_once
from lakehouse.validation_contract_v4 import digest


ROOT = Path(__file__).resolve().parents[2]


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--execution-id",
        required=True,
    )

    parser.add_argument(
        "--allow-partial",
        action="store_true",
    )

    # Only the registered execution pipeline enables the grouped comparison.
    # Standalone recheck and independent ledger recovery retain their CLI.
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()

    dq_run_id = uuid.uuid4().hex

    engine = get_engine()
    s3 = get_s3_client()

    try:

        with engine.begin() as conn:

            lock(conn)

            contract, before = build_revision_contract(
                conn,
                s3,
                args.execution_id,
                dq_run_id,
                allow_partial=args.allow_partial,
            )

            if args.register:
                registered = conn.execute(text(f"""
                    SELECT plan_key, plan_sha256 FROM {EXECUTION}
                    WHERE execution_id = :id
                """), {"id": args.execution_id}).mappings().one()
                execution = read_json(s3, registered["plan_key"], registered["plan_sha256"])
                target = execution["rule_id"]
                before_artifact = before["artifacts"]["rule_summary"]
                verify_artifact(s3, before_artifact)

        contract_sha = digest(contract)
        grouped_receipts = []
        spark_plan = contract
        command = ["run_spark_group.py", "dq-v4", "--plan", "/execution-plan.json"]
        if args.register:
            spark_plan = {
                "contract": contract,
                "comparison": {"mode": "execution", "before": before_artifact,
                               "target_rule": target},
            }
            command = ["run_correction_recheck_group_v4.py"]

        print("========== DQ RECHECK V4 ==========")
        print("EXECUTION ID:", args.execution_id)
        print("DQ RUN ID:", dq_run_id)
        print("TOTAL INPUT RECORDS:", sum(
            contract["tables"].values()
        ))

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as directory:

            tmp = Path(directory)
            tmp.chmod(0o755)

            plan_path = tmp / "plan.json"

            plan_path.write_text(
                json.dumps(spark_plan),
                encoding="utf-8",
            )

            plan_path.chmod(0o644)

            env = {
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE":
                    str(plan_path),

                "MEDHARMONIQ_ENABLE_IF": "1",
            }

            with subprocess.Popen(
                [
                    "bash",
                    "src/lakehouse/run_spark.sh",
                    *command,
                ],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            ) as proc:

                for line in proc.stdout:

                    if line.startswith(MARKER):
                        grouped_receipts.append(json.loads(line.split(":", 1)[1]))
                        continue

                    if re.match(
                        r"^\d{2}/\d{2}/\d{2}.* (INFO|DEBUG) ",
                        line,
                    ):
                        continue

                    if line.startswith("[Stage "):
                        continue

                    print(line, end="", flush=True)

                require(
                    proc.wait() == 0,
                    "DQ recheck Spark pipeline failed",
                )

        with engine.begin() as conn:

            lock(conn)

            current, current_before = build_revision_contract(
                conn,
                s3,
                args.execution_id,
                dq_run_id,
                allow_partial=args.allow_partial,
            )

            require(
                digest(current) == contract_sha
                and digest(current_before) == digest(before),
                "Recheck input changed during execution",
            )

            manifest = build_manifest(s3, contract)

            manifest["input_mode"] = "CORRECTION_REVISION"

            manifest["execution_id"] = args.execution_id

            manifest["revision_manifest_sha256"] = (
                contract["publication_sha256"]
            )

            manifest["previous_dq_manifest_sha256"] = (
                digest(before)
            )

            key = contract["output_prefix"] + "/manifest.json"

            write_once(s3, key, manifest)

        old = before["summary"]
        new = manifest["summary"]

        print("\n========== DQ RECHECK SUMMARY ==========")

        print(
            f"{'METRIC':25} {'BEFORE':>12} {'AFTER':>12}"
        )

        print("-" * 51)

        for label, field in (
            ("Total records", "total_records"),
            ("Total issues", "total_issues"),
            ("Issue groups", "issue_groups"),
            ("Affected people", "affected_people"),
            ("Clean people", "clean_people"),
            ("DQ score (%)", "dq_score_pct"),
        ):

            print(
                f"{label:25} "
                f"{old[field]:>12} "
                f"{new[field]:>12}"
            )

        print("-" * 51)

        print(
            "ISSUE REDUCTION:",
            old["total_issues"] - new["total_issues"],
        )

        print("VALIDATION CHECKS:", manifest["validation_checks"])
        print("CDM MUTATIONS: 0")

        print("[PASS] Recheck publication")
        print("OUTPUT: s3a://silver/" + key)
        print("SHA256:", digest(manifest))

        if args.register:
            require(len(grouped_receipts) == 1,
                    "Missing successful grouped comparison; DQ publication retained")
            receipt = bind_receipt(
                s3, grouped_receipts[0], before_artifact,
                manifest["artifacts"]["rule_summary"], "execution", target,
            )
            register_recheck(engine, s3, args.execution_id, dq_run_id,
                             digest(manifest), receipt)
            print("CORRECTION COMPARISON: VERIFIED")
        else:
            print("CORRECTION COMPARISON: REQUIRED")
        print("RESULT: SUCCESS")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
