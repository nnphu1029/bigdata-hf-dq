"""Controlled rollback using immutable parent snapshots."""

import argparse
import uuid
import re

from sqlalchemy import text

from hf_omop_demo.db import get_engine
from lakehouse.bronze_reader import get_s3_client

from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.recheck_ledger_v4 import LEDGER as RECHECK

from lakehouse.review_control_v4 import RUN, DECISION
from lakehouse.statistical_ledger_v4 import lock

from lakehouse.revision_dq_reader_v4 import (
    build_revision_contract,
    verify_artifact,
    require,
)

from lakehouse.correction_input_resolver_v4 import resolve_inputs

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import digest


ROLLBACK = "analytics.lakehouse_rollback_v4"


def init_ledger(conn):

    conn.exec_driver_sql(f"""
        CREATE TABLE IF NOT EXISTS {ROLLBACK} (
            rollback_id VARCHAR(32) PRIMARY KEY,
            execution_id VARCHAR(32) NOT NULL UNIQUE
                REFERENCES {EXECUTION}(execution_id),
            correction_run_id VARCHAR(32) NOT NULL,
            source_revision_sha256 VARCHAR(64) NOT NULL,
            restore_publication_sha256 VARCHAR(64) NOT NULL,
            manifest_key TEXT NOT NULL UNIQUE,
            manifest_sha256 VARCHAR(64) NOT NULL,
            reviewer TEXT NOT NULL
                CHECK (length(trim(reviewer)) > 0),
            reason TEXT NOT NULL
                CHECK (length(trim(reason)) >= 8),
            status TEXT NOT NULL CHECK (
                status IN (
                    'PUBLISHED_PENDING_DQ_RECHECK',
                    'VERIFIED',
                    'NEEDS_RECONCILE'
                )
            ),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)


def build_rollback(
    conn, s3, execution_id, *,
    dq_run_id=None, recheck_sha=None,
):

    row = conn.execute(text(f"""
        SELECT e.*,
               c.status AS run_status,
               d.decision,
               d.proposal_sha256 AS approved_proposal_sha256,
               d.operations_sha256 AS approved_operations_sha256
        FROM {EXECUTION} e
        JOIN {RUN} c USING (correction_run_id)
        JOIN {DECISION} d
            USING (correction_run_id, proposal_id)
        WHERE e.execution_id = :id
    """), {"id": execution_id}).mappings().one()

    require(
        row["status"] == "APPLIED"
        and row["run_status"] == "APPLIED_RECHECK_REQUIRED",
        "Rollback requires the latest applied correction",
    )

    require(
        row["decision"] == "approved_pending_apply"
        and row["approved_proposal_sha256"]
        == row["proposal_sha256"]
        and row["approved_operations_sha256"]
        == row["operations_sha256"],
        "Original approval mismatch",
    )

    plan = read_json(
        s3, row["plan_key"], row["plan_sha256"]
    )

    require(
        plan["operation"] in {"delete", "update"},
        "Unsupported rollback operation",
    )

    require(
        (dq_run_id is None) == (recheck_sha is None),
        "DQ run ID and manifest SHA required together",
    )

    registered = None

    if conn.execute(
        text("SELECT to_regclass(:name)"),
        {"name": RECHECK},
    ).scalar_one() is not None:
        registered = conn.execute(text(f"""
            SELECT * FROM {RECHECK}
            WHERE execution_id = :id
        """), {"id": execution_id}).mappings().one_or_none()

    if registered is not None:
        require(
            dq_run_id is None or (
                dq_run_id == registered["dq_run_id"]
                and recheck_sha == registered["manifest_sha256"]
            ),
            "Conflicting recheck evidence",
        )
        dq_run_id = registered["dq_run_id"]
        recheck_sha = registered["manifest_sha256"]

    require(
        isinstance(dq_run_id, str)
        and re.fullmatch(r"[a-f0-9]{32}", dq_run_id)
        and isinstance(recheck_sha, str)
        and re.fullmatch(r"[a-f0-9]{64}", recheck_sha),
        "Valid recheck evidence required",
    )

    current, before = build_revision_contract(
        conn,
        s3,
        execution_id,
        dq_run_id,
        allow_partial=plan["contract"]["partial"],
    )

    current_identity = {
        name: current[name]
        for name in (
            "source", "batch_id", "approval_id",
            "attempt_id", "dq_run_id",
        )
    }

    if registered is not None:
        verified_current, current_dq, resolved_execution = resolve_inputs(
            s3,
            **current_identity,
            allow_partial=current["partial"],
        )

        require(
            resolved_execution == execution_id
            and digest(verified_current) == digest(current)
            and digest(current_dq) == recheck_sha,
            "Current DQ recheck not verified",
        )

    else:
        from lakehouse.dq_publication_v4 import build_manifest

        current_dq = read_json(
            s3,
            current["output_prefix"] + "/manifest.json",
            recheck_sha,
        )

        expected = build_manifest(s3, current)

        expected.update({
            "input_mode": "CORRECTION_REVISION",
            "execution_id": execution_id,
            "revision_manifest_sha256":
                current["publication_sha256"],
            "previous_dq_manifest_sha256": digest(before),
        })

        require(
            digest(current_dq) == digest(expected) == recheck_sha,
            "Recheck evidence integrity failure",
        )

        print("[PASS] Unverified correction evidence validated")

    parent_identity = {
        name: plan["identity"][name]
        for name in (
            "source", "batch_id", "approval_id",
            "attempt_id", "dq_run_id",
        )
    }

    parent, parent_dq, parent_execution_id = resolve_inputs(
        s3,
        **parent_identity,
        allow_partial=plan["contract"]["partial"],
    )

    require(
        parent["publication_sha256"]
        == plan["silver_publication_sha256"]
        and digest(parent_dq) == plan["dq_manifest_sha256"]
        and parent["artifacts"]
        == plan["contract"]["silver_artifacts"]
        and parent["tables"] == plan["contract"]["tables"],
        "Restore snapshot identity mismatch",
    )

    table = plan["table"]

    require(
        set(current["artifacts"]) == set(parent["artifacts"]),
        "Snapshot artifact set mismatch",
    )

    permitted = {table}

    if plan["operation"] == "delete":
        permitted.add(f"_{table}_lineage")

    for name, artifact in parent["artifacts"].items():

        verify_artifact(s3, artifact)

        if name not in permitted:
            require(
                current["artifacts"][name] == artifact,
                f"Unexpected correction artifact: {name}",
            )

    expected_counts = dict(parent["tables"])

    if plan["operation"] == "delete":
        expected_counts[table] -= plan["operation_count"]

    require(
        current["tables"] == expected_counts,
        "Incorrect current snapshot counts",
    )

    affected = (
        plan["operation_count"]
        if plan["operation"] == "delete"
        else plan["operation_count"] // 2
    )

    return {
        "schema_version": 1,
        "status": "PUBLISHED_PENDING_DQ_RECHECK",
        "mode": "IMMUTABLE_SNAPSHOT_ROLLBACK",

        "execution_id": execution_id,
        "correction_run_id": row["correction_run_id"],
        "identity": current_identity,

        "operation": plan["operation"],
        "rule_id": plan["rule_id"],
        "table": table,

        "source_revision_sha256":
            current["publication_sha256"],

        "source_dq_manifest_sha256":
            digest(current_dq),

        "restore_publication_sha256":
            parent["publication_sha256"],

        "restore_dq_manifest_sha256":
            digest(parent_dq),

        "restore_execution_id": parent_execution_id,

        "execution_plan_sha256":
            row["plan_sha256"],

        "tables": parent["tables"],
        "artifacts": parent["artifacts"],

        "partial": parent["partial"],
        "record_quarantine_count":
            parent["record_quarantine_count"],

        "affected_records": affected,
        "restored_operations": plan["operation_count"],

        "base_mutations": 0,
        "delta_table_writes": 0,
    }, row["revision_prefix"]


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--execution-id", required=True)

    parser.add_argument(
        "--commit",
        action="store_true",
    )

    parser.add_argument("--dq-run-id")
    parser.add_argument("--recheck-sha")

    args = parser.parse_args()

    engine = get_engine()
    s3 = get_s3_client()

    try:

        with engine.begin() as conn:

            lock(conn)

            preview, prefix = build_rollback(
                conn, s3, args.execution_id,
                dq_run_id=args.dq_run_id,
                recheck_sha=args.recheck_sha,
            )

        print("========== ROLLBACK PREFLIGHT V4 ==========")
        print("EXECUTION:", args.execution_id)
        print("OPERATION:", preview["operation"])
        print("TABLE:", preview["table"])
        print("AFFECTED RECORDS:", preview["affected_records"])
        print("RESTORED OPERATIONS:", preview["restored_operations"])
        print("RESTORED TOTAL RECORDS:", sum(preview["tables"].values()))

        print("[PASS] Latest correction identity")
        print("[PASS] Original approval")
        print("[PASS] Completed DQ recheck")
        print("[PASS] Parent snapshot integrity")
        print("[PASS] Unaffected artifacts preserved")

        if not args.commit:

            print("ROLLBACK PUBLICATIONS: 0")
            print("CDM MUTATIONS: 0")
            print("RESULT: PASS")

            return

        reviewer = input("Reviewer: ").strip()
        reason = input("Rollback reason: ").strip()

        require(
            bool(reviewer) and len(reason) >= 8,
            "Reviewer and valid reason required",
        )

        confirmation = input(
            "Type ROLLBACK DEMO to confirm: "
        ).strip()

        require(
            confirmation == "ROLLBACK DEMO",
            "Rollback cancelled",
        )

        with engine.begin() as conn:

            lock(conn)

            current, current_prefix = build_rollback(
                conn, s3, args.execution_id,
                dq_run_id=args.dq_run_id,
                recheck_sha=args.recheck_sha,
            )

            require(
                digest(current) == digest(preview)
                and current_prefix == prefix,
                "Rollback input changed",
            )

            init_ledger(conn)

            rollback_id = uuid.uuid4().hex

            manifest = {
                **current,
                "rollback_id": rollback_id,
                "reviewer": reviewer,
                "reason": reason,
            }

            key = (
                prefix
                + f"/rollback/rollback_id={rollback_id}"
                + "/manifest.json"
            )

            sha = digest(manifest)

            # Register and publish within the serialized
            # rollback transition.
            conn.execute(text(f"""
                INSERT INTO {ROLLBACK} (
                    rollback_id,
                    execution_id,
                    correction_run_id,
                    source_revision_sha256,
                    restore_publication_sha256,
                    manifest_key,
                    manifest_sha256,
                    reviewer,
                    reason,
                    status
                )
                VALUES (
                    :rollback_id,
                    :execution_id,
                    :correction_run_id,
                    :source_revision_sha256,
                    :restore_publication_sha256,
                    :manifest_key,
                    :manifest_sha256,
                    :reviewer,
                    :reason,
                    'PUBLISHED_PENDING_DQ_RECHECK'
                )
            """), {
                **manifest,
                "manifest_key": key,
                "manifest_sha256": sha,
            })

            write_once(s3, key, manifest)

            result = conn.execute(text(f"""
                UPDATE {EXECUTION}
                SET status = 'ROLLED_BACK'
                WHERE execution_id = :id
                  AND status = 'APPLIED'
            """), {"id": args.execution_id})

            require(
                result.rowcount == 1,
                "Execution rollback state transition failed",
            )

            result = conn.execute(text(f"""
                UPDATE {RUN}
                SET status = 'ROLLED_BACK_RECHECK_REQUIRED'
                WHERE correction_run_id = :id
                  AND status = 'APPLIED_RECHECK_REQUIRED'
            """), {"id": manifest["correction_run_id"]})

            require(
                result.rowcount == 1,
                "Run rollback state transition failed",
            )

        print("========== ROLLBACK PUBLICATION ==========")
        print("ROLLBACK ID:", rollback_id)
        print("[PASS] Rollback manifest published")
        print("[PASS] Rollback ledger registered")
        print("[PASS] Execution state transitioned")
        print("DELTA TABLE WRITES: 0")
        print("CDM MUTATIONS: 0")
        print("DQ RECHECK: REQUIRED")
        print("OUTPUT: s3a://silver/" + key)
        print("RESULT: SUCCESS")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
