"""Execute and publish a registered UPDATE revision."""

import argparse
import json
import os
import re
import subprocess
import tempfile

from pathlib import Path
from sqlalchemy import text

from hf_omop_demo.db import get_engine
from lakehouse.bronze_reader import get_s3_client
from lakehouse.statistical_ledger_v4 import lock

from lakehouse.review_control_v4 import RUN, DECISION

from lakehouse.execution_publication_v4 import (
    EXECUTION,
    read_registered_plan,
)

from lakehouse.review_reader_v4 import (
    read_verified_proposals,
)

from lakehouse.correction_storage_v4 import read_json_rows

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import digest


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def publish_update_revision(
    engine, s3, plan, execution_id, *,
    recovery=False,
):
    """Verify and publish persisted UPDATE artifacts."""

    run_id = plan["correction_run_id"]

    expected_status = (
        "NEEDS_RECONCILE" if recovery else "RUNNING"
    )

    require(
        plan["execution_id"] == execution_id
        and plan["operation"] == "update"
        and plan["execution_mode"] == "NEW_SNAPSHOT_REVISION"
        and plan["base_mutations_allowed"] is False,
        "Invalid UPDATE publication plan",
    )

    prefix = plan["revision_prefix"]

    s3.head_object(
        Bucket="silver",
        Key=prefix + "/receipt/_SUCCESS",
    )

    rows = read_json_rows(
        s3, prefix + "/receipt/"
    )

    require(
        len(rows) == 1,
        "Invalid execution receipt",
    )

    receipt = rows[0]

    table = plan["table"]

    require(
        receipt["execution_id"] == execution_id
        and receipt["plan_sha256"] == digest(plan)
        and receipt["table"] == table
        and receipt["updated_operations"]
        == plan["operation_count"]
        and receipt["updated_records"] * 2
        == receipt["updated_operations"]
        and receipt["source_rows"]
        == plan["contract"]["tables"][table]
        and receipt["result_rows"]
        == receipt["source_rows"]
        and receipt["audit_rows"]
        == receipt["updated_records"]
        and receipt["result_version"] == 0
        and receipt["base_mutations"] == 0,
        "Execution receipt mismatch",
    )

    def revision_artifact(relative):

        path = prefix + "/" + relative

        log_key = (
            path
            + "/_delta_log/00000000000000000000.json"
        )

        head = s3.head_object(
            Bucket="silver",
            Key=log_key,
        )

        return {
            "path": "s3a://silver/" + path,
            "version": 0,
            "delta_log_receipt": {
                "key": log_key,
                "etag": head["ETag"],
                "size_bytes": head["ContentLength"],
                "version_id": head.get("VersionId"),
            },
        }

    artifacts = dict(
        plan["contract"]["silver_artifacts"]
    )

    artifacts[table] = revision_artifact(
        "tables/" + table
    )

    update_audit = revision_artifact(
        "update_audit"
    )

    counts = dict(plan["contract"]["tables"])

    manifest = {
        "schema_version": 1,
        "status": "PUBLISHED_PENDING_DQ_RECHECK",

        "identity": plan["identity"],
        "correction_run_id": run_id,
        "execution_id": execution_id,

        "parent_silver_publication_sha256":
            plan["silver_publication_sha256"],

        "execution_plan_sha256":
            digest(plan),

        "previous_dq_manifest_sha256":
            plan["dq_manifest_sha256"],

        "artifacts": artifacts,
        "tables": counts,

        "update_audit": update_audit,
        "parent_execution_id":
            plan["contract"].get("predecessor_execution_id"),
        "receipt": receipt,
    }

    manifest_key = (
        prefix + "/revision_manifest.json"
    )

    with engine.begin() as conn:

        lock(conn)

        current = read_verified_proposals(
            s3,
            plan["proposal_manifest_key"],
        )

        require(
            current["manifest_sha256"]
            == plan["proposal_manifest_sha256"],
            "Original proposal publication changed",
        )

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
        """), {
            "id": execution_id,
        }).mappings().one()

        require(
            row["status"] == expected_status
            and row["run_status"] == expected_status
            and row["result_manifest_key"] is None
            and row["result_manifest_sha256"] is None
            and row["finished_at"] is None,
            "Execution state changed",
        )

        require(
            row["plan_sha256"] == digest(plan)
            and row["plan_key"] == prefix + "/execution_plan.json",
            "Registered plan mismatch",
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
                row[field] == plan[field],
                "Execution identity mismatch: " + field,
            )

        require(
            row["decision"] == "approved_pending_apply"
            and row["approved_proposal_sha"]
            == plan["proposal_sha256"]
            and row["approved_operations_sha"]
            == plan["operations_sha256"],
            "Original HITL approval changed",
        )

        print("[PASS] Execution and HITL identity verified")

        write_once(
            s3, manifest_key, manifest
        )

        result = conn.execute(text(f"""
            UPDATE {EXECUTION}
            SET status = 'APPLIED',
                finished_at = NOW(),
                result_manifest_key = :key,
                result_manifest_sha256 = :sha
            WHERE execution_id = :id
              AND status = :expected_status
        """), {
            "id": execution_id,
            "key": manifest_key,
            "sha": digest(manifest),
            "expected_status": expected_status,
        })

        require(
            result.rowcount == 1,
            "Execution finalization failed",
        )

        result = conn.execute(text(f"""
            UPDATE {RUN}
            SET status = 'APPLIED_RECHECK_REQUIRED'
            WHERE correction_run_id = :id
              AND status = :expected_status
        """), {
            "id": run_id,
            "expected_status": expected_status,
        })

        require(
            result.rowcount == 1,
            "Run finalization failed",
        )

    return manifest_key


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--execution-id",
        required=True,
    )

    args = parser.parse_args()

    engine = get_engine()
    s3 = get_s3_client()

    claimed = False
    run_id = None

    try:

        with engine.begin() as conn:

            lock(conn)

            plan = read_registered_plan(
                engine, s3, args.execution_id
            )

            require(
                plan["operation"] == "update",
                "UPDATE execution required",
            )

            run_id = plan["correction_run_id"]

            original = read_verified_proposals(
                s3,
                plan["proposal_manifest_key"],
            )

            require(
                original["manifest_sha256"]
                == plan["proposal_manifest_sha256"],
                "Approved publication changed",
            )

            row = conn.execute(text(f"""
                SELECT plan_key, plan_sha256
                FROM {EXECUTION}
                WHERE execution_id = :id
                  AND status = 'PLANNED'
                FOR UPDATE
            """), {
                "id": args.execution_id,
            }).mappings().one()

            require(
                digest(plan) == row["plan_sha256"],
                "Registered plan changed",
            )

            result = conn.execute(text(f"""
                UPDATE {EXECUTION}
                SET status = 'RUNNING',
                    started_at = NOW()
                WHERE execution_id = :id
                  AND status = 'PLANNED'
            """), {
                "id": args.execution_id,
            })

            require(
                result.rowcount == 1,
                "Execution claim failed",
            )

            result = conn.execute(text(f"""
                UPDATE {RUN}
                SET status = 'RUNNING'
                WHERE correction_run_id = :id
                  AND status = 'EXECUTION_PLANNED'
            """), {"id": run_id})

            require(
                result.rowcount == 1,
                "Run claim failed",
            )

            envelope = {
                "mode": "REGISTERED_EXECUTION",
                "execution_id": args.execution_id,
                "plan_key": row["plan_key"],
                "plan_sha256": row["plan_sha256"],
            }

        claimed = True

        print("[PASS] Execution claimed")

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as directory:

            tmp = Path(directory)
            tmp.chmod(0o755)

            path = tmp / "plan.json"

            path.write_text(
                json.dumps(envelope)
            )

            path.chmod(0o644)

            env = {
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE": str(path),
                "MEDHARMONIQ_ENABLE_IF": "0",
            }

            with subprocess.Popen(
                [
                    "bash",
                    "src/lakehouse/run_spark.sh",
                    "update_executor_v4.py",
                ],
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
                    "Spark execution failed",
                )

        manifest_key = publish_update_revision(
            engine,
            s3,
            plan,
            args.execution_id,
        )

        claimed = False

        print("[PASS] Original publication re-verified")
        print("[PASS] Revision manifest published")
        print("[PASS] Execution ledger finalized")
        print("DQ RECHECK: REQUIRED")
        print("OUTPUT: s3a://silver/" + manifest_key)
        print("RESULT: SUCCESS")

    except BaseException:

        if claimed:

            with engine.begin() as conn:

                lock(conn)

                conn.execute(text(f"""
                    UPDATE {EXECUTION}
                    SET status = 'NEEDS_RECONCILE'
                    WHERE execution_id = :id
                      AND status = 'RUNNING'
                """), {"id": args.execution_id})

                conn.execute(text(f"""
                    UPDATE {RUN}
                    SET status = 'NEEDS_RECONCILE'
                    WHERE correction_run_id = :id
                      AND status = 'RUNNING'
                """), {"id": run_id})

            print("WARNING: Execution needs reconciliation")

        raise

    finally:
        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
