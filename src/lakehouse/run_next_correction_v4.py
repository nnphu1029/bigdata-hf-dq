"""Prepare and register the next correction cycle."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid

from pathlib import Path
from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.correction_reader_v4 import CorrectionReader
from lakehouse.correction_storage_v4 import read_json_rows

from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.recheck_ledger_v4 import LEDGER

from lakehouse.review_control_v4 import RUN, register_run
from lakehouse.review_reader_v4 import read_verified_proposals
from lakehouse.statistical_ledger_v4 import lock

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
    identity_prefix,
)

from lakehouse.validation_contract_v4 import digest


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run_job(command, env=None):

    with subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as proc:

        for line in proc.stdout:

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
            "Correction preparation or agent failed",
        )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--predecessor-execution-id",
        required=True,
    )

    parser.add_argument(
        "--allow-partial",
        action="store_true",
    )

    args = parser.parse_args()

    predecessor_id = args.predecessor_execution_id
    run_id = uuid.uuid4().hex

    engine = get_engine()
    s3 = get_s3_client()

    try:

        with engine.begin() as conn:

            lock(conn)

            row = conn.execute(text(f"""
                SELECT
                    e.correction_run_id,
                    e.status,
                    e.plan_key,
                    e.plan_sha256,
                    c.status AS run_status
                FROM {EXECUTION} e
                JOIN {RUN} c USING (correction_run_id)
                WHERE e.execution_id = :id
            """), {"id": predecessor_id}).mappings().one()

            if row["status"] == "APPLIED":

                expected_run_status = "APPLIED_RECHECK_REQUIRED"

                recheck = conn.execute(text(f"""
                    SELECT dq_run_id, manifest_sha256
                    FROM {LEDGER}
                    WHERE execution_id = :id
                """), {"id": predecessor_id}).mappings().one()

            elif row["status"] == "ROLLED_BACK":

                from lakehouse.rollback_revision_v4 import ROLLBACK

                expected_run_status = (
                    "ROLLED_BACK_RECHECK_REQUIRED"
                )

                recheck = conn.execute(text(f"""
                    SELECT dq_run_id,
                        recheck_manifest_sha256 AS manifest_sha256
                    FROM {ROLLBACK}
                    WHERE execution_id = :id
                      AND status = 'VERIFIED'
                """), {"id": predecessor_id}).mappings().one()

            else:

                raise RuntimeError(
                    "Predecessor execution unavailable"
                )

            expected_execution_status = row["status"]

            require(
                row["run_status"] == expected_run_status,
                "Predecessor correction unavailable",
            )

            row = {**row, **recheck}

            previous = read_json(
                s3,
                row["plan_key"],
                row["plan_sha256"],
            )

            old_run_id = row["correction_run_id"]

            identity = {
                key: previous["identity"][key]
                for key in (
                    "source",
                    "batch_id",
                    "approval_id",
                    "attempt_id",
                )
            }

            identity["dq_run_id"] = row["dq_run_id"]

            contract = CorrectionReader(
                s3,
                **identity,
                allow_partial=args.allow_partial,
            ).contract

            require(
                contract["predecessor_execution_id"]
                == predecessor_id
                and contract["dq_manifest_sha256"]
                == row["manifest_sha256"],
                "Predecessor recheck identity mismatch",
            )

        prefix = identity_prefix(
            identity["source"],
            identity["batch_id"],
            identity["approval_id"],
            identity["attempt_id"],
        )

        suffix = (
            f"{prefix}/"
            f"dq_run_id={identity['dq_run_id']}/"
            f"correction_run_id={run_id}"
        )

        input_prefix = "correction_input_v4/" + suffix
        proposal_prefix = "correction_proposals_v4/" + suffix

        bundle = {
            "correction": contract,
            "correction_run_id": run_id,
            "output_uri": "s3a://silver/" + input_prefix,
        }

        print("========== NEXT CORRECTION RUN ==========")
        print("PREDECESSOR:", predecessor_id)
        print("NEW CORRECTION RUN ID:", run_id)
        print("DQ RUN ID:", identity["dq_run_id"])

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as directory:

            tmp = Path(directory)
            tmp.chmod(0o755)

            path = tmp / "plan.json"

            path.write_text(
                json.dumps(bundle),
                encoding="utf-8",
            )

            path.chmod(0o644)

            env = {
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE": str(path),
                "MEDHARMONIQ_ENABLE_IF": "0",
            }

            run_job(
                [
                    "bash",
                    "src/lakehouse/run_spark.sh",
                    "prepare_correction_v4.py",
                ],
                env=env,
            )

        for name in (
            "groups", "findings", "snapshots", "receipt"
        ):

            s3.head_object(
                Bucket="silver",
                Key=f"{input_prefix}/{name}/_SUCCESS",
            )

        receipts = read_json_rows(
            s3, input_prefix + "/receipt/"
        )

        require(
            len(receipts) == 1,
            "Invalid preparation receipt",
        )

        receipt = receipts[0]

        require(
            receipt["correction_run_id"] == run_id
            and receipt["dq_manifest_sha256"]
            == contract["dq_manifest_sha256"]
            and receipt["issue_count"]
            == contract["dq_artifacts"]["issues_detail"]["rows"]
            and receipt["group_count"]
            == contract["dq_artifacts"]["issue_groups"]["rows"]
            and receipt["target_count"]
            == receipt["snapshot_count"]
            and receipt["cdm_mutations"] == 0,
            "Preparation receipt mismatch",
        )

        current = CorrectionReader(
            s3,
            **identity,
            allow_partial=args.allow_partial,
        ).contract

        require(
            digest(current) == digest(contract),
            "Preparation input changed",
        )

        input_key = input_prefix + "/manifest.json"

        write_once(
            s3,
            input_key,
            {
                "schema_version": 1,
                "status": "PREPARED",
                "correction_run_id": run_id,
                "output_prefix": input_prefix,
                "contract": contract,
                "receipt": receipt,
            },
        )

        print("[PASS] Successor preparation published")

        run_job([
            sys.executable,
            "-m",
            "lakehouse.run_correction_agent_v4",
            "--manifest-key",
            input_key,
        ])

        proposal_key = proposal_prefix + "/manifest.json"

        # Close the predecessor only when the new proposals
        # have been completely published and verified.
        with engine.begin() as conn:

            lock(conn)

            snapshot = read_verified_proposals(
                s3, proposal_key
            )

            require(
                snapshot["correction_run_id"] == run_id
                and snapshot["contract"] == contract
                and snapshot["contract"]["predecessor_execution_id"]
                == predecessor_id,
                "Successor proposal identity mismatch",
            )

            active = conn.execute(text(f"""
                SELECT e.status, c.status AS run_status
                FROM {EXECUTION} e
                JOIN {RUN} c USING (correction_run_id)
                WHERE e.execution_id = :id
                  AND e.correction_run_id = :run_id
                FOR UPDATE
            """), {
                "id": predecessor_id,
                "run_id": old_run_id,
            }).mappings().one()

            require(
                active["status"] == expected_execution_status
                and active["run_status"] == expected_run_status,
                "Predecessor state changed",
            )

            closed = conn.execute(text(f"""
                UPDATE {RUN}
                SET status = 'CLOSED'
                WHERE correction_run_id = :id
                  AND status = :expected_status
            """), {
                "id": old_run_id,
                "expected_status": expected_run_status,
            })

            require(
                closed.rowcount == 1,
                "Predecessor close failed",
            )

            require(
                register_run(conn, snapshot),
                "Successor registration failed",
            )

        print("\n========== CORRECTION SUCCESSOR ==========")
        print("PREVIOUS RUN:", old_run_id)
        print("PREVIOUS STATUS: CLOSED")
        print("CURRENT RUN:", run_id)
        print("CURRENT STATUS: OPEN")
        print("PROPOSALS:", len(snapshot["proposals"]))
        print("APPROVALS CREATED: 0")
        print("CDM MUTATIONS: 0")
        print("[PASS] Atomic correction run transition")
        print("RESULT: PASS")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
