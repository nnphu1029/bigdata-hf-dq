"""Recover failed registered executions without revision writes."""

import argparse
import re
import json
import os
import subprocess
import tempfile

from pathlib import Path

from sqlalchemy import text

from hf_omop_demo.db import get_engine
from lakehouse.bronze_reader import get_s3_client
from lakehouse.statistical_ledger_v4 import lock

from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.review_control_v4 import RUN, DECISION
from lakehouse.recheck_ledger_v4 import LEDGER

from lakehouse.review_reader_v4 import read_verified_proposals
from lakehouse.silver_publication_v4 import read_json
from lakehouse.validation_contract_v4 import digest


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def validate_recovery(conn, s3, execution_id):

    row = conn.execute(text(f"""
        SELECT e.*,
               r.status AS run_status,
               d.decision,
               d.proposal_sha256 AS approved_proposal_sha,
               d.operations_sha256 AS approved_operations_sha
        FROM {EXECUTION} e
        JOIN {RUN} r USING (correction_run_id)
        JOIN {DECISION} d USING (
            correction_run_id, proposal_id
        )
        WHERE e.execution_id = :id
        FOR UPDATE OF e, r, d
    """), {"id": execution_id}).mappings().one()

    require(
        row["status"] == "NEEDS_RECONCILE"
        and row["run_status"] == "NEEDS_RECONCILE",
        "Execution is not eligible for recovery",
    )

    require(
        row["result_manifest_key"] is None
        and row["result_manifest_sha256"] is None
        and row["finished_at"] is None,
        "Execution result already registered",
    )

    print("[PASS] Execution ledger state")

    require(
        row["decision"] == "approved_pending_apply"
        and row["proposal_sha256"]
        == row["approved_proposal_sha"]
        and row["operations_sha256"]
        == row["approved_operations_sha"],
        "Original approval changed",
    )

    print("[PASS] Original HITL approval")

    plan = read_json(
        s3,
        row["plan_key"],
        row["plan_sha256"],
    )

    require(
        digest(plan) == row["plan_sha256"],
        "Execution plan checksum mismatch",
    )

    for field in (
        "execution_id",
        "correction_run_id",
        "proposal_id",
        "proposal_sha256",
        "operations_sha256",
        "operation_count",
        "revision_prefix",
    ):
        require(
            plan[field] == row[field],
            "Execution identity mismatch: " + field,
        )

    require(
        plan["operation"] in ("update", "delete")
        and plan["execution_mode"] == "NEW_SNAPSHOT_REVISION"
        and plan["base_mutations_allowed"] is False,
        "Unsupported or unsafe execution plan",
    )

    print("[PASS] Execution plan integrity")

    original = read_verified_proposals(
        s3,
        plan["proposal_manifest_key"],
    )

    require(
        original["manifest_sha256"]
        == plan["proposal_manifest_sha256"],
        "Original proposal publication changed",
    )

    print("[PASS] Original proposal publication")

    exists = conn.execute(text("""
        SELECT to_regclass(:name)
    """), {"name": LEDGER}).scalar_one()

    if exists is not None:

        count = conn.execute(text(f"""
            SELECT COUNT(*)
            FROM {LEDGER}
            WHERE execution_id = :id
        """), {"id": execution_id}).scalar_one()

        require(count == 0, "DQ recheck already registered")

    print("[PASS] No registered DQ recheck")

    prefix = row["revision_prefix"].rstrip("/") + "/"

    require(
        row["plan_key"] == prefix + "execution_plan.json",
        "Invalid execution plan location",
    )

    paginator = s3.get_paginator("list_objects_v2")

    keys = []

    for page in paginator.paginate(
        Bucket="silver",
        Prefix=prefix,
    ):
        for obj in page.get("Contents", []):

            require(
                obj["Key"] == row["plan_key"],
                "Revision artifact exists; recovery blocked",
            )

            keys.append(obj["Key"])

    require(
        keys == [row["plan_key"]],
        "Expected exactly one execution plan",
    )

    print("[PASS] Revision contains execution plan only")

    return dict(row), plan


def verify_parent_snapshots(row):

    root = Path(__file__).resolve().parents[2]

    with tempfile.TemporaryDirectory(
        prefix="medharmoniq-plan.",
        dir="/tmp",
    ) as tmp:

        plan_file = Path(tmp) / "plan.json"

        envelope = {
            "mode": "READ_ONLY_RECOVERY",
            "execution_id": row["execution_id"],
            "plan_key": row["plan_key"],
            "plan_sha256": row["plan_sha256"],
        }

        plan_file.write_text(json.dumps(envelope))

        Path(tmp).chmod(0o755)
        plan_file.chmod(0o644)

        env = os.environ.copy()
        env["MEDHARMONIQ_PLAN_FILE"] = str(plan_file)
        env["MEDHARMONIQ_ENABLE_IF"] = "0"

        subprocess.run(
            [
                "bash",
                str(root / "src/lakehouse/run_spark.sh"),
                "execution_recovery_probe_v4.py",
            ],
            cwd=root,
            env=env,
            check=True,
        )


def apply_recovery(conn, row):

    result = conn.execute(text(f"""
        UPDATE {EXECUTION}
        SET status = 'PLANNED',
            started_at = NULL
        WHERE execution_id = :id
          AND status = 'NEEDS_RECONCILE'
    """), {"id": row["execution_id"]})

    require(
        result.rowcount == 1,
        "Execution recovery transition failed",
    )

    result = conn.execute(text(f"""
        UPDATE {RUN}
        SET status = 'EXECUTION_PLANNED'
        WHERE correction_run_id = :id
          AND status = 'NEEDS_RECONCILE'
    """), {"id": row["correction_run_id"]})

    require(
        result.rowcount == 1,
        "Correction run recovery transition failed",
    )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--execution-id",
        required=True,
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply validated recovery transaction",
    )

    parser.add_argument(
        "--orchestrator-quiesced",
        action="store_true",
        help="Confirm orchestration and execution are stopped",
    )

    args = parser.parse_args()

    require(
        not args.apply or args.orchestrator_quiesced,
        "Apply requires confirmed orchestrator quiescence",
    )

    require(
        re.fullmatch(r"[a-f0-9]{32}", args.execution_id),
        "Invalid execution ID",
    )

    engine = get_engine()
    s3 = get_s3_client()

    try:

        with engine.begin() as conn:

            lock(conn)

            row, plan = validate_recovery(
                conn, s3, args.execution_id
            )

            print("EXECUTION ID:", row["execution_id"])
            print("CORRECTION RUN:", row["correction_run_id"])
            print("OPERATION:", plan["operation"])
            print("RULE:", plan["rule_id"])
            print("TABLE:", plan["table"])
            print("OPERATIONS:", row["operation_count"])

            original_row = row

        if not args.apply:

            print("MODE: DRY_RUN")
            print("LEDGER WRITES: 0")
            print("RESULT: RECOVERY_VALIDATION_PASS")
            return

        verify_parent_snapshots(original_row)

        with engine.begin() as conn:

            lock(conn)

            row, plan = validate_recovery(
                conn, s3, args.execution_id
            )

            require(
                row == original_row,
                "Execution changed during recovery validation",
            )

            apply_recovery(conn, row)

        print("[PASS] Recovery transaction committed")
        print("EXECUTION STATUS: PLANNED")
        print("RUN STATUS: EXECUTION_PLANNED")
        print("RESULT: RECOVERY_SUCCESS")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
