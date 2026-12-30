"""Transactional review control for immutable lakehouse proposals."""

from sqlalchemy import text

from lakehouse.statistical_ledger_v4 import lock
from lakehouse.review_reader_v4 import read_verified_proposals


RUN = "analytics.lakehouse_review_run_v4"
PROPOSAL = "analytics.lakehouse_review_proposal_v4"
DECISION = "analytics.lakehouse_review_decision_v4"


def require(condition, message):

    if not condition:
        raise ValueError(message)


def init_review_ledger_v4(engine):

    with engine.begin() as conn:

        lock(conn)

        conn.exec_driver_sql(
            "CREATE SCHEMA IF NOT EXISTS analytics"
        )

        conn.exec_driver_sql(f"""
        CREATE TABLE IF NOT EXISTS {RUN} (
            correction_run_id VARCHAR(32) PRIMARY KEY,
            source TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            dq_run_id VARCHAR(32) NOT NULL,

            manifest_key TEXT NOT NULL,
            manifest_sha256 VARCHAR(64) NOT NULL,
            proposals_sha256 VARCHAR(64) NOT NULL,
            dq_manifest_sha256 VARCHAR(64) NOT NULL,
            silver_publication_sha256 VARCHAR(64) NOT NULL,

            status TEXT NOT NULL DEFAULT 'OPEN'
                CHECK (status IN (
                    'OPEN',
                    'EXECUTION_PLANNED',
                    'RUNNING',
                    'NEEDS_RECONCILE',
                    'APPLIED_RECHECK_REQUIRED',
                    'ROLLBACK_RUNNING',
                    'ROLLED_BACK_RECHECK_REQUIRED',
                    'RELEASED',
                    'CLOSED'
                )),

            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """)

        conn.exec_driver_sql(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS
            lakehouse_review_v4_active_batch
        ON {RUN} (source, batch_id)
        WHERE status <> 'CLOSED'
        """)

        conn.exec_driver_sql(f"""
        CREATE TABLE IF NOT EXISTS {PROPOSAL} (
            correction_run_id VARCHAR(32) NOT NULL,
            proposal_id VARCHAR(80) NOT NULL,

            group_id VARCHAR(40) NOT NULL,
            rule_id TEXT NOT NULL,

            origin TEXT NOT NULL CHECK (
                origin IN ('agent', 'manual')
            ),

            risk TEXT NOT NULL,

            ops_count INTEGER NOT NULL
                CHECK (ops_count >= 0),

            proposal_sha256 VARCHAR(64) NOT NULL,
            operations_sha256 VARCHAR(64) NOT NULL,

            PRIMARY KEY (
                correction_run_id, proposal_id
            ),

            FOREIGN KEY (correction_run_id)
                REFERENCES {RUN}(correction_run_id)
        )
        """)

        conn.exec_driver_sql(f"""
        CREATE TABLE IF NOT EXISTS {DECISION} (
            correction_run_id VARCHAR(32) NOT NULL,
            proposal_id VARCHAR(80) NOT NULL,

            proposal_sha256 VARCHAR(64) NOT NULL,
            operations_sha256 VARCHAR(64) NOT NULL,

            decision TEXT NOT NULL CHECK (
                decision IN (
                    'approved_pending_apply',
                    'rejected',
                    'accepted_risk'
                )
            ),

            reviewer TEXT NOT NULL
                CHECK (length(trim(reviewer)) > 0),

            reason TEXT NOT NULL
                CHECK (length(trim(reason)) >= 8),

            reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            PRIMARY KEY (
                correction_run_id, proposal_id
            ),

            FOREIGN KEY (
                correction_run_id, proposal_id
            ) REFERENCES {PROPOSAL} (
                correction_run_id, proposal_id
            )
        )
        """)

        conn.exec_driver_sql(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS
            lakehouse_review_v4_single_approval
        ON {DECISION} (correction_run_id)
        WHERE decision = 'approved_pending_apply'
        """)


def register_run(conn, snapshot):

    run_id = snapshot["correction_run_id"]

    result = conn.execute(text(f"""
        INSERT INTO {RUN} (
            correction_run_id,
            source,
            batch_id,
            dq_run_id,
            manifest_key,
            manifest_sha256,
            proposals_sha256,
            dq_manifest_sha256,
            silver_publication_sha256
        ) VALUES (
            :correction_run_id,
            :source,
            :batch_id,
            :dq_run_id,
            :manifest_key,
            :manifest_sha256,
            :proposals_sha256,
            :dq_manifest_sha256,
            :silver_publication_sha256
        )
        ON CONFLICT DO NOTHING
    """), snapshot)

    created = result.rowcount == 1

    stored = conn.execute(text(f"""
        SELECT * FROM {RUN}
        WHERE correction_run_id = :run_id
    """), {"run_id": run_id}).mappings().first()

    require(
        stored is not None,
        "Another active correction run exists",
    )

    for field in (
        "source",
        "batch_id",
        "dq_run_id",
        "manifest_key",
        "manifest_sha256",
        "proposals_sha256",
        "dq_manifest_sha256",
        "silver_publication_sha256",
    ):

        require(
            stored[field] == snapshot[field],
            "Registered correction run changed",
        )

    if created:

        from itertools import islice

        statement = text(f"""
                INSERT INTO {PROPOSAL} (
                    correction_run_id,
                    proposal_id,
                    group_id,
                    rule_id,
                    origin,
                    risk,
                    ops_count,
                    proposal_sha256,
                    operations_sha256
                ) VALUES (
                    :run_id,
                    :proposal_id,
                    :group_id,
                    :rule_id,
                    :origin,
                    :risk,
                    :ops_count,
                    :proposal_sha256,
                    :operations_sha256
                )
            """)
        proposals = iter(snapshot["proposals"].values())
        while True:
            chunk = [
                {**proposal, "run_id": run_id}
                for proposal in islice(proposals, 500)
            ]
            if not chunk:
                break
            conn.execute(statement, chunk)

    rows = conn.execute(text(f"""
        SELECT
            proposal_id,
            group_id,
            rule_id,
            origin,
            risk,
            ops_count,
            proposal_sha256,
            operations_sha256
        FROM {PROPOSAL}
        WHERE correction_run_id = :run_id
          AND origin = 'agent'
    """), {"run_id": run_id}).mappings().all()

    registered = {
        row["proposal_id"]: dict(row)
        for row in rows
    }

    require(
        registered == snapshot["proposals"],
        "Registered proposal set changed",
    )

    return created


def register_published_run(
    engine, s3, manifest_key
):

    init_review_ledger_v4(engine)

    with engine.begin() as conn:

        lock(conn)

        snapshot = read_verified_proposals(
            s3, manifest_key
        )

        created = register_run(
            conn, snapshot
        )

    return {
        "correction_run_id":
            snapshot["correction_run_id"],
        "total_proposals":
            len(snapshot["proposals"]),
        "created": created,
    }


def append_decision(
    conn,
    run_id,
    proposal_id,
    shown_sha256,
    decision,
    reviewer,
    reason,
):
    """Caller must hold the shared transaction lock."""

    reviewer = reviewer.strip()
    reason = reason.strip()

    require(
        decision in (
            "approved_pending_apply",
            "rejected",
            "accepted_risk",
        ),
        "Invalid review decision",
    )

    require(
        bool(reviewer) and len(reason) >= 8,
        "Reviewer and review reason required",
    )

    run = conn.execute(text(f"""
        SELECT status FROM {RUN}
        WHERE correction_run_id = :run_id
        FOR UPDATE
    """), {"run_id": run_id}).scalar_one_or_none()

    require(
        run == "OPEN",
        "Correction run blocked or requires DQ recheck",
    )

    proposal = conn.execute(text(f"""
        SELECT * FROM {PROPOSAL}
        WHERE correction_run_id = :run_id
          AND proposal_id = :proposal_id
        FOR UPDATE
    """), {
        "run_id": run_id,
        "proposal_id": proposal_id,
    }).mappings().first()

    require(
        proposal is not None,
        "Proposal not registered",
    )

    require(
        proposal["proposal_sha256"] == shown_sha256,
        "Proposal changed since inspection",
    )

    if decision == "approved_pending_apply":

        require(
            proposal["ops_count"] > 0,
            "No executable operations",
        )

        pending = conn.execute(text(f"""
            SELECT EXISTS (
                SELECT 1 FROM {DECISION}
                WHERE correction_run_id = :run_id
                  AND decision = 'approved_pending_apply'
            )
        """), {"run_id": run_id}).scalar_one()

        require(
            not pending,
            "Apply approved group and recheck DQ first",
        )

    if decision == "accepted_risk":

        require(
            proposal["ops_count"] == 0,
            "Only operation-free proposals may be accepted as risk",
        )

    result = conn.execute(text(f"""
        INSERT INTO {DECISION} (
            correction_run_id,
            proposal_id,
            proposal_sha256,
            operations_sha256,
            decision,
            reviewer,
            reason
        ) VALUES (
            :run_id,
            :proposal_id,
            :proposal_sha256,
            :operations_sha256,
            :decision,
            :reviewer,
            :reason
        )
        ON CONFLICT DO NOTHING
    """), {
        "run_id": run_id,
        "proposal_id": proposal_id,
        "proposal_sha256": proposal["proposal_sha256"],
        "operations_sha256": proposal["operations_sha256"],
        "decision": decision,
        "reviewer": reviewer,
        "reason": reason,
    })

    require(
        result.rowcount == 1,
        "Proposal already reviewed",
    )


def record_agent_decision(
    engine,
    s3,
    manifest_key,
    proposal_id,
    shown_manifest_sha256,
    shown_proposal_sha256,
    decision,
    reviewer,
    reason,
):

    with engine.begin() as conn:

        lock(conn)

        snapshot = read_verified_proposals(
            s3, manifest_key
        )

        require(
            snapshot["manifest_sha256"]
            == shown_manifest_sha256,
            "Proposal manifest changed",
        )

        register_run(conn, snapshot)

        proposal = snapshot["proposals"].get(proposal_id)

        require(
            proposal is not None
            and proposal["proposal_sha256"]
            == shown_proposal_sha256,
            "Proposal changed",
        )

        append_decision(
            conn,
            snapshot["correction_run_id"],
            proposal_id,
            shown_proposal_sha256,
            decision,
            reviewer,
            reason,
        )


def review_counts(engine, run_id):

    with engine.connect() as conn:

        rows = conn.execute(text(f"""
            SELECT
                COALESCE(d.decision, 'pending') AS status,
                COUNT(*) AS count
            FROM {PROPOSAL} p
            LEFT JOIN {DECISION} d
            USING (correction_run_id, proposal_id)
            WHERE p.correction_run_id = :run_id
            GROUP BY 1
        """), {"run_id": run_id}).all()

        counts = dict(rows)

    counts["total"] = sum(counts.values())

    return counts
