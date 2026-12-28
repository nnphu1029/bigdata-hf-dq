"""Batch-scoped Gold eligibility lifecycle guard."""

from sqlalchemy import text

from lakehouse.gold_input_v4 import (
    require,
    resolve_gold_input,
)
from lakehouse.review_control_v4 import RUN, DECISION
from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.recheck_ledger_v4 import LEDGER
from lakehouse.rollback_revision_v4 import ROLLBACK
from lakehouse.silver_publication_v4 import read_json
from lakehouse.statistical_ledger_v4 import lock


def resolve_current_gold_input(
    conn, s3, source, batch_id, *, allow_partial=False
):
    lock(conn)

    active = conn.execute(text(f"""
        SELECT *
        FROM {RUN}
        WHERE source = :source
          AND batch_id = :batch_id
          AND status <> 'CLOSED'
    """), {
        "source": source,
        "batch_id": batch_id,
    }).mappings().one_or_none()

    require(active is not None, "No active review")

    run_id = active["correction_run_id"]
    status = active["status"]

    require(status in {
        "OPEN",
        "APPLIED_RECHECK_REQUIRED",
        "ROLLED_BACK_RECHECK_REQUIRED",
    }, f"Gold blocked by lifecycle: {status}")

    manifest = read_json(
        s3,
        active["manifest_key"],
        active["manifest_sha256"],
    )

    original = manifest["contract"]

    for key in (
        "source",
        "batch_id",
        "dq_run_id",
        "dq_manifest_sha256",
        "silver_publication_sha256",
    ):
        require(
            original[key] == active[key],
            f"Review identity mismatch: {key}",
        )

    identity = {
        key: original[key]
        for key in (
            "source",
            "batch_id",
            "approval_id",
            "attempt_id",
            "dq_run_id",
        )
    }

    predecessor = None

    if status == "OPEN":

        pending = conn.execute(text(f"""
            SELECT EXISTS (
                SELECT 1
                FROM {DECISION}
                WHERE correction_run_id = :id
                  AND decision = 'approved_pending_apply'
            )
        """), {"id": run_id}).scalar_one()

        require(
            not pending,
            "Approved correction requires execution",
        )

        expected_sha = active["dq_manifest_sha256"]

    else:

        execution = conn.execute(text(f"""
            SELECT execution_id, status
            FROM {EXECUTION}
            WHERE correction_run_id = :id
        """), {"id": run_id}).mappings().one()

        predecessor = execution["execution_id"]

        if status == "APPLIED_RECHECK_REQUIRED":

            require(
                execution["status"] == "APPLIED",
                "Correction execution not applied",
            )

            verified = conn.execute(text(f"""
                SELECT dq_run_id, manifest_sha256
                FROM {LEDGER}
                WHERE execution_id = :id
            """), {"id": predecessor}).mappings().one_or_none()

        else:

            require(
                execution["status"] == "ROLLED_BACK",
                "Rollback not completed",
            )

            verified = conn.execute(text(f"""
                SELECT dq_run_id,
                       recheck_manifest_sha256 AS manifest_sha256
                FROM {ROLLBACK}
                WHERE execution_id = :id
                  AND status = 'VERIFIED'
            """), {"id": predecessor}).mappings().one_or_none()

        require(
            verified is not None,
            "Verified DQ recheck missing",
        )

        identity["dq_run_id"] = verified["dq_run_id"]
        expected_sha = verified["manifest_sha256"]

    contract = resolve_gold_input(
        s3,
        **identity,
        allow_partial=allow_partial,
    )

    require(
        contract["dq_manifest_sha256"] == expected_sha,
        "Current DQ publication mismatch",
    )

    if predecessor is not None:
        require(
            contract.get("predecessor_execution_id")
            == predecessor,
            "Revision execution mismatch",
        )

    return {
        "correction_run_id": run_id,
        "review_status": status,
        "contract": contract,
    }
