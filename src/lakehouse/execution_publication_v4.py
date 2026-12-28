"""Publish approved execution plans and register their identity."""

from sqlalchemy import text

from lakehouse.statistical_ledger_v4 import lock

from lakehouse.review_control_v4 import (
    RUN,
    DECISION,
    init_review_ledger_v4,
)

from lakehouse.execution_plan_v4 import (
    build_execution_plan,
)

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import (
    digest,
    canonical_bytes,
    MAX_BYTES,
)


EXECUTION = "analytics.lakehouse_execution_v4"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def init_execution_ledger(engine):

    init_review_ledger_v4(engine)

    with engine.begin() as conn:

        lock(conn)

        conn.exec_driver_sql(f"""
        CREATE TABLE IF NOT EXISTS {EXECUTION} (
            execution_id VARCHAR(32) PRIMARY KEY,

            correction_run_id VARCHAR(32)
                NOT NULL UNIQUE,

            proposal_id VARCHAR(80) NOT NULL,

            plan_key TEXT NOT NULL UNIQUE,
            plan_sha256 VARCHAR(64) NOT NULL,

            proposal_sha256 VARCHAR(64) NOT NULL,
            operations_sha256 VARCHAR(64) NOT NULL,

            operation_count INTEGER NOT NULL
                CHECK (operation_count > 0),

            revision_prefix TEXT NOT NULL UNIQUE,

            status TEXT NOT NULL
                CHECK (status IN (
                    'PLANNED',
                    'RUNNING',
                    'APPLIED',
                    'FAILED',
                    'NEEDS_RECONCILE',
                    'ROLLED_BACK'
                )),

            created_at TIMESTAMPTZ DEFAULT NOW(),

            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,

            result_manifest_key TEXT,
            result_manifest_sha256 VARCHAR(64),

            FOREIGN KEY (
                correction_run_id, proposal_id
            ) REFERENCES {DECISION} (
                correction_run_id, proposal_id
            )
        )
        """)


def publish_approved_plan(engine, s3, run_id):

    init_execution_ledger(engine)

    with engine.begin() as conn:

        lock(conn)

        run = conn.execute(text(f"""
            SELECT status
            FROM {RUN}
            WHERE correction_run_id = :id
            FOR UPDATE
        """), {
            "id": run_id
        }).scalar_one_or_none()

        require(
            run is not None,
            "Correction run not registered",
        )

        # Idempotent publication if already planned.
        if run == "EXECUTION_PLANNED":

            existing = conn.execute(text(f"""
                SELECT *
                FROM {EXECUTION}
                WHERE correction_run_id = :id
            """), {
                "id": run_id
            }).mappings().one()

            require(
                existing["status"] == "PLANNED",
                "Execution already started",
            )

            plan = read_json(
                s3,
                existing["plan_key"],
                existing["plan_sha256"],
            )

            require(
                digest(plan) == existing["plan_sha256"],
                "Published plan integrity failure",
            )

            return dict(existing)

        require(
            run == "OPEN",
            "Correction run blocked",
        )

        plan = build_execution_plan(
            conn, s3, run_id
        )

        require(
            plan["execution_mode"]
            == "NEW_SNAPSHOT_REVISION"
            and plan["base_mutations_allowed"] is False,
            "Unsafe execution mode",
        )

        require(
            len(canonical_bytes(plan)) <= MAX_BYTES,
            "Execution plan exceeds metadata size limit",
        )

        plan_key = (
            plan["revision_prefix"]
            + "/execution_plan.json"
        )

        plan_sha = digest(plan)

        write_once(
            s3,
            plan_key,
            plan,
        )

        conn.execute(text(f"""
            INSERT INTO {EXECUTION} (
                execution_id,
                correction_run_id,
                proposal_id,
                plan_key,
                plan_sha256,
                proposal_sha256,
                operations_sha256,
                operation_count,
                revision_prefix,
                status
            ) VALUES (
                :execution_id,
                :correction_run_id,
                :proposal_id,
                :plan_key,
                :plan_sha256,
                :proposal_sha256,
                :operations_sha256,
                :operation_count,
                :revision_prefix,
                'PLANNED'
            )
        """), {
            **plan,
            "plan_key": plan_key,
            "plan_sha256": plan_sha,
        })

        result = conn.execute(text(f"""
            UPDATE {RUN}
            SET status = 'EXECUTION_PLANNED'
            WHERE correction_run_id = :id
              AND status = 'OPEN'
        """), {
            "id": run_id
        })

        require(
            result.rowcount == 1,
            "Execution state transition failed",
        )

        return {
            "execution_id": plan["execution_id"],
            "correction_run_id": run_id,
            "plan_key": plan_key,
            "plan_sha256": plan_sha,
            "status": "PLANNED",
        }


def read_registered_plan(engine, s3, execution_id):

    with engine.connect() as conn:

        row = conn.execute(text(f"""
            SELECT e.*, r.status AS run_status
            FROM {EXECUTION} e
            JOIN {RUN} r USING (correction_run_id)
            WHERE e.execution_id = :id
        """), {
            "id": execution_id
        }).mappings().first()

        require(
            row is not None,
            "Execution not registered",
        )

        require(
            row["status"] == "PLANNED"
            and row["run_status"] == "EXECUTION_PLANNED",
            "Execution not available",
        )

        plan = read_json(
            s3,
            row["plan_key"],
            row["plan_sha256"],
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
                "Execution ledger identity mismatch",
            )

        require(
            plan["base_mutations_allowed"] is False
            and plan["execution_mode"]
            == "NEW_SNAPSHOT_REVISION",
            "Unsafe execution plan",
        )

        return plan
