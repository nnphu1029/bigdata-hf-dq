from contextlib import contextmanager

"""Persistent cleanup coordination and recovery metadata."""

from sqlalchemy import text
from hf_omop_demo.db import get_engine

CONTROL = "analytics.cleanup_control_v4"
JOBS = "analytics.cleanup_job_v4"
LOCK_ID = 731940005


def init_cleanup_control():
    engine = get_engine()

    try:
        with engine.begin() as conn:
            conn.execute(text(
                "SELECT pg_advisory_xact_lock(:id)"
            ), {"id": LOCK_ID})

            conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS {CONTROL} (
                    singleton BOOLEAN PRIMARY KEY
                        CHECK (singleton),
                    maintenance BOOLEAN NOT NULL
                        DEFAULT FALSE,
                    active_job_id VARCHAR(32),
                    updated_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW()
                )
            """))

            conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS {JOBS} (
                    job_id VARCHAR(32) PRIMARY KEY,
                    mode TEXT NOT NULL CHECK (
                        mode IN ('BATCH', 'RESET_ALL')
                    ),
                    source TEXT,
                    batch_id VARCHAR(32),
                    status TEXT NOT NULL CHECK (
                        status IN (
                            'PLANNED',
                            'RUNNING',
                            'NEEDS_RECONCILE',
                            'COMPLETED',
                            'CANCELLED'
                        )
                    ),
                    phase TEXT NOT NULL DEFAULT 'PLANNED',
                    plan JSONB NOT NULL DEFAULT '{{}}',
                    result JSONB NOT NULL DEFAULT '{{}}',
                    error_message TEXT,
                    created_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),
                    finished_at TIMESTAMPTZ,
                    CHECK (
                        (mode = 'BATCH'
                         AND source IS NOT NULL
                         AND batch_id IS NOT NULL)
                        OR
                        (mode = 'RESET_ALL'
                         AND source IS NULL
                         AND batch_id IS NULL)
                    )
                )
            """))

            conn.execute(text(f"""
                INSERT INTO {CONTROL} (singleton)
                VALUES (TRUE)
                ON CONFLICT (singleton) DO NOTHING
            """))

    finally:
        engine.dispose()


def get_cleanup_state():
    engine = get_engine()

    try:
        with engine.connect() as conn:
            row = conn.execute(text(f"""
                SELECT maintenance, active_job_id,
                       updated_at
                FROM {CONTROL}
                WHERE singleton = TRUE
            """)).mappings().one()

            return dict(row)

    finally:
        engine.dispose()


def require_writes_allowed():
    state = get_cleanup_state()

    if state["maintenance"]:
        raise RuntimeError(
            "System maintenance: writes disabled"
        )


@contextmanager
def writer_guard():
    """Hold a shared lock for the entire write operation."""

    engine = get_engine()

    try:
        with engine.begin() as conn:
            conn.execute(text(
                "SET LOCAL lock_timeout = '5s'"
            ))

            conn.execute(text(
                "SELECT pg_advisory_xact_lock_shared(:id)"
            ), {"id": LOCK_ID})

            maintenance = conn.execute(text(f"""
                SELECT maintenance
                FROM {CONTROL}
                WHERE singleton = TRUE
            """)).scalar_one()

            if maintenance:
                raise RuntimeError(
                    "System maintenance: writes disabled"
                )

            yield

    finally:
        engine.dispose()


@contextmanager
def maintenance_guard():
    """Exclusive coordination lock for cleanup transitions."""

    engine = get_engine()

    try:
        with engine.begin() as conn:
            conn.execute(text(
                "SET LOCAL lock_timeout = '5s'"
            ))

            conn.execute(text(
                "SELECT pg_advisory_xact_lock(:id)"
            ), {"id": LOCK_ID})

            yield conn

    finally:
        engine.dispose()
