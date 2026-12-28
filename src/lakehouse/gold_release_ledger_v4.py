"""Transactional Gold release registration."""

from sqlalchemy import text

from lakehouse.review_control_v4 import RUN
from lakehouse.statistical_ledger_v4 import lock
from lakehouse.validation_contract_v4 import digest

RELEASE = "analytics.lakehouse_gold_release_v4"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def init_ledger(engine):

    with engine.begin() as conn:

        lock(conn)

        conn.exec_driver_sql(f"""
            CREATE TABLE IF NOT EXISTS {RELEASE} (
                release_id VARCHAR(32) PRIMARY KEY,
                source TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                correction_run_id VARCHAR(32) NOT NULL
                    REFERENCES {RUN}(correction_run_id),

                dq_run_id VARCHAR(32) NOT NULL,
                assessment_sha256 VARCHAR(64) NOT NULL,
                plan_key TEXT NOT NULL UNIQUE,
                plan_sha256 VARCHAR(64) NOT NULL,
                output_prefix TEXT NOT NULL UNIQUE,

                reviewer TEXT NOT NULL,
                threshold INTEGER NOT NULL
                    CHECK (threshold BETWEEN 1 AND 100),
                person_count BIGINT NOT NULL
                    CHECK (person_count > 0),

                status TEXT NOT NULL CHECK (
                    status IN (
                        'PLANNED',
                        'RUNNING',
                        'PUBLISHED',
                        'FAILED',
                        'NEEDS_RECONCILE'
                    )
                ),

                manifest_key TEXT,
                manifest_sha256 VARCHAR(64),

                created_at TIMESTAMPTZ DEFAULT NOW(),
                finished_at TIMESTAMPTZ
            )
        """)

        conn.exec_driver_sql(f"""
            CREATE UNIQUE INDEX IF NOT EXISTS
                lakehouse_gold_v4_active_batch
            ON {RELEASE} (source, batch_id)
            WHERE status <> 'FAILED'
        """)


def register_plan(conn, plan, plan_key):

    lock(conn)

    a = plan["assessment"]

    params = {
        **a,
        "release_id": plan["release_id"],
        "assessment_sha256": plan["assessment_sha256"],
        "plan_key": plan_key,
        "plan_sha256": digest(plan),
        "output_prefix": plan["output_prefix"],
        "reviewer": plan["reviewer"],
        "person_count": a["eligible_people"],
    }

    conn.execute(text(f"""
        INSERT INTO {RELEASE} (
            release_id, source, batch_id,
            correction_run_id, dq_run_id,
            assessment_sha256, plan_key,
            plan_sha256, output_prefix,
            reviewer, threshold, person_count, status
        )
        VALUES (
            :release_id, :source, :batch_id,
            :correction_run_id, :dq_run_id,
            :assessment_sha256, :plan_key,
            :plan_sha256, :output_prefix,
            :reviewer, :threshold, :person_count,
            'PLANNED'
        )
        ON CONFLICT (release_id) DO NOTHING
    """), params)

    stored = conn.execute(text(f"""
        SELECT *
        FROM {RELEASE}
        WHERE release_id = :release_id
    """), params).mappings().one()

    require(
        stored["plan_sha256"] == params["plan_sha256"]
        and stored["plan_key"] == plan_key,
        "Conflicting release registration",
    )

    return dict(stored)


def mark_running(conn, release_id):

    lock(conn)

    result = conn.execute(text(f"""
        UPDATE {RELEASE}
        SET status = 'RUNNING'
        WHERE release_id = :id
          AND status = 'PLANNED'
    """), {"id": release_id})

    require(result.rowcount == 1, "Release cannot start")


def finalize_release(
    conn, plan, manifest_key, manifest_sha256
):

    lock(conn)

    a = plan["assessment"]

    result = conn.execute(text(f"""
        UPDATE {RELEASE}
        SET status = 'PUBLISHED',
            manifest_key = :key,
            manifest_sha256 = :sha,
            finished_at = NOW()
        WHERE release_id = :id
          AND status = 'RUNNING'
          AND plan_sha256 = :plan_sha
    """), {
        "id": plan["release_id"],
        "key": manifest_key,
        "sha": manifest_sha256,
        "plan_sha": digest(plan),
    })

    require(
        result.rowcount == 1,
        "Release publication conflict",
    )

    result = conn.execute(text(f"""
        UPDATE {RUN}
        SET status = 'RELEASED'
        WHERE correction_run_id = :run
          AND status = 'OPEN'
          AND dq_run_id = :dq_run
          AND dq_manifest_sha256 = :dq_sha
    """), {
        "run": a["correction_run_id"],
        "dq_run": a["dq_run_id"],
        "dq_sha": a["dq_manifest_sha256"],
    })

    require(
        result.rowcount == 1,
        "Gold review changed before release",
    )
