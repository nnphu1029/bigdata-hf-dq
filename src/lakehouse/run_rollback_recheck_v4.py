"""Recheck and finalize an immutable rollback publication."""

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

from lakehouse.rollback_revision_v4 import ROLLBACK
from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.review_control_v4 import RUN
from lakehouse.statistical_ledger_v4 import lock

from lakehouse.correction_input_resolver_v4 import resolve_inputs

from lakehouse.revision_dq_reader_v4 import (
    verify_artifact,
    require,
)

from lakehouse.dq_publication_v4 import build_manifest

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import digest
from lakehouse.b42_rule_comparison_v4 import MARKER, bind_receipt


ROOT = Path(__file__).resolve().parents[2]


def resolve_rollback(
    conn, s3, rollback_id, dq_run_id, *, allow_verified=False
):

    row = conn.execute(text(f"""
        SELECT rb.*,
               e.status AS execution_status,
               e.plan_key,
               e.plan_sha256,
               e.result_manifest_sha256,
               c.status AS run_status
        FROM {ROLLBACK} rb
        JOIN {EXECUTION} e USING (execution_id)
        JOIN {RUN} c
          ON c.correction_run_id = rb.correction_run_id
        WHERE rb.rollback_id = :id
    """), {"id": rollback_id}).mappings().one()

    require(
        row["execution_status"] == "ROLLED_BACK"
        and (
            (
                row["status"] == "PUBLISHED_PENDING_DQ_RECHECK"
                and row["run_status"] == "ROLLED_BACK_RECHECK_REQUIRED"
            )
            or (
                allow_verified
                and row["status"] == "VERIFIED"
                and row["run_status"] in {
                    "ROLLED_BACK_RECHECK_REQUIRED", "CLOSED"
                }
            )
        ),
        "Rollback not eligible for DQ recheck",
    )

    rollback = read_json(
        s3,
        row["manifest_key"],
        row["manifest_sha256"],
    )

    plan = read_json(
        s3,
        row["plan_key"],
        row["plan_sha256"],
    )

    require(
        rollback["rollback_id"] == rollback_id
        and rollback["execution_id"] == row["execution_id"]
        and rollback["execution_plan_sha256"] == digest(plan)
        and rollback["source_revision_sha256"]
        == row["result_manifest_sha256"]
        and rollback["restore_publication_sha256"]
        == row["restore_publication_sha256"]
        and rollback["base_mutations"] == 0,
        "Rollback manifest identity mismatch",
    )

    identity = {
        name: plan["identity"][name]
        for name in (
            "source",
            "batch_id",
            "approval_id",
            "attempt_id",
            "dq_run_id",
        )
    }

    parent, parent_dq, parent_execution = resolve_inputs(
        s3,
        **identity,
        allow_partial=rollback["partial"],
    )

    require(
        parent["artifacts"] == rollback["artifacts"]
        and parent["tables"] == rollback["tables"]
        and parent["publication_sha256"]
        == rollback["restore_publication_sha256"]
        and parent_execution == rollback["restore_execution_id"]
        and digest(parent_dq)
        == rollback["restore_dq_manifest_sha256"],
        "Restored parent snapshot mismatch",
    )

    for artifact in rollback["artifacts"].values():
        verify_artifact(s3, artifact)

    prefix = row["manifest_key"].rsplit("/", 1)[0]

    contract = {
        **parent,
        "dq_run_id": dq_run_id,
        "publication_sha256": row["manifest_sha256"],
        "output_prefix": (
            prefix + f"/dq_recheck/dq_run_id={dq_run_id}"
        ),
    }

    print("[PASS] Rollback ledger identity")
    print("[PASS] Rollback manifest integrity")
    print("[PASS] Restored parent snapshot")
    print("[PASS] Restored Delta artifact receipts")

    return contract, parent_dq, rollback


def run_spark(command, plan):

    receipts = []

    with tempfile.TemporaryDirectory(
        prefix="medharmoniq-plan.",
        dir="/tmp",
    ) as directory:

        tmp = Path(directory)
        tmp.chmod(0o755)

        path = tmp / "plan.json"

        path.write_text(
            json.dumps(plan),
            encoding="utf-8",
        )

        path.chmod(0o644)

        env = {
            **os.environ,
            "MEDHARMONIQ_PLAN_FILE": str(path),
            "MEDHARMONIQ_ENABLE_IF":
                "1" if ("dq-v4" in command or
                        command[0] == "run_correction_recheck_group_v4.py") else "0",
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

                    receipts.append(json.loads(
                        line.split(":", 1)[1]
                    ))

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
                "Rollback DQ job failed",
            )

    return receipts


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--rollback-id", required=True)
    args = parser.parse_args()

    dq_run_id = uuid.uuid4().hex

    engine = get_engine()
    s3 = get_s3_client()

    try:

        with engine.begin() as conn:

            lock(conn)

            contract, parent_dq, rollback = resolve_rollback(
                conn, s3, args.rollback_id, dq_run_id
            )

        print("========== ROLLBACK DQ RECHECK ==========")
        print("ROLLBACK ID:", args.rollback_id)
        print("DQ RUN ID:", dq_run_id)

        before_artifact = parent_dq["artifacts"]["rule_summary"]
        verify_artifact(s3, before_artifact)
        receipts = run_spark(
            ["run_correction_recheck_group_v4.py"],
            {"contract": contract, "comparison": {
                "mode": "rollback", "before": before_artifact,
                "target_rule": rollback["rule_id"],
            }},
        )

        manifest = build_manifest(s3, contract)

        manifest.update({
            "input_mode": "ROLLBACK_REVISION",
            "rollback_id": args.rollback_id,
            "rollback_manifest_sha256":
                contract["publication_sha256"],
            "restore_dq_manifest_sha256":
                digest(parent_dq),
        })

        comparison_plan = {
            "expected": parent_dq["artifacts"]["rule_summary"],
            "actual": manifest["artifacts"]["rule_summary"],
            "target_rule": rollback["rule_id"],
        }

        require(
            len(receipts) == 1,
            "Missing rollback comparison receipt",
        )

        receipt = bind_receipt(
            s3, receipts[0], comparison_plan["expected"],
            comparison_plan["actual"], "rollback", comparison_plan["target_rule"],
        )

        require(
            receipt["rules_compared"] == 33
            and receipt["expected_artifact"]
            == comparison_plan["expected"]
            and receipt["actual_artifact"]
            == comparison_plan["actual"]
            and receipt["target_rule"] == rollback["rule_id"],
            "Invalid rollback comparison",
        )

        with engine.begin() as conn:

            lock(conn)

            current, current_parent, current_rollback = resolve_rollback(
                conn, s3, args.rollback_id, dq_run_id
            )

            require(
                digest(current) == digest(contract)
                and digest(current_parent) == digest(parent_dq)
                and digest(current_rollback) == digest(rollback),
                "Rollback input changed during recheck",
            )

            rebuilt = build_manifest(s3, contract)

            for key, value in rebuilt.items():

                require(
                    manifest[key] == value,
                    "Rollback DQ publication changed",
                )

            verify_artifact(
                s3, manifest["artifacts"]["rule_summary"]
            )

            manifest_key = (
                contract["output_prefix"] + "/manifest.json"
            )

            report = {
                "schema_version": 1,
                "status": "VERIFIED",
                "rollback_id": args.rollback_id,
                "dq_run_id": dq_run_id,
                "rollback_manifest_sha256":
                    contract["publication_sha256"],
                "dq_manifest_sha256": digest(manifest),
                "restore_dq_manifest_sha256": digest(parent_dq),
                "comparison": receipt,
            }

            report_key = (
                contract["output_prefix"] + "/comparison_manifest.json"
            )

            write_once(s3, manifest_key, manifest)
            write_once(s3, report_key, report)

            conn.exec_driver_sql(f"""
                ALTER TABLE {ROLLBACK}
                    ADD COLUMN IF NOT EXISTS dq_run_id VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS
                        recheck_manifest_key TEXT,
                    ADD COLUMN IF NOT EXISTS
                        recheck_manifest_sha256 VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS
                        comparison_key TEXT,
                    ADD COLUMN IF NOT EXISTS
                        comparison_sha256 VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS
                        verified_at TIMESTAMPTZ
            """)

            updated = conn.execute(text(f"""
                UPDATE {ROLLBACK}
                SET status = 'VERIFIED',
                    dq_run_id = :dq_run_id,
                    recheck_manifest_key = :key,
                    recheck_manifest_sha256 = :sha,
                    comparison_key = :report_key,
                    comparison_sha256 = :report_sha,
                    verified_at = NOW()
                WHERE rollback_id = :id
                  AND status = 'PUBLISHED_PENDING_DQ_RECHECK'
            """), {
                "dq_run_id": dq_run_id,
                "key": manifest_key,
                "sha": digest(manifest),
                "report_key": report_key,
                "report_sha": digest(report),
                "id": args.rollback_id,
            })

            require(
                updated.rowcount == 1,
                "Rollback verification state transition failed",
            )

        print("========== ROLLBACK RECHECK SUMMARY ==========")

        previous = parent_dq["summary"]
        current = manifest["summary"]

        for label, field in (
            ("Total records", "total_records"),
            ("Total issues", "total_issues"),
            ("Issue groups", "issue_groups"),
            ("DQ score (%)", "dq_score_pct"),
        ):

            print(
                f"{label:20} "
                f"{previous[field]} -> {current[field]}"
            )

        print("RULES RESTORED:", receipt["rules_compared"])
        print("TARGET FINDINGS:", receipt["target_findings"])
        print("VALIDATION CHECKS:", manifest["validation_checks"])

        print("[PASS] Rollback DQ publication")
        print("[PASS] Rollback comparison registered")
        print("[PASS] Rollback ledger verified")

        print("CDM MUTATIONS: 0")
        print("OUTPUT: s3a://silver/" + manifest_key)
        print("RESULT: PASS")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
