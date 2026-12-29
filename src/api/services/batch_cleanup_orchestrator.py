"""Persistent cleanup lifecycle transitions."""

import json
import uuid
from contextlib import contextmanager
from hf_omop_demo.db import get_engine

from sqlalchemy import text

from lakehouse import landing
from api.services.batch_cleanup_control import (
    CONTROL,
    JOBS,
    maintenance_guard,
)


def reserve_cleanup(mode, plan, source=None, batch_id=None):

    if mode == "BATCH":
        landing.batch_prefix(source, batch_id)
    elif mode == "RESET_ALL":
        if source is not None or batch_id is not None:
            raise ValueError("Invalid reset scope")
    else:
        raise ValueError("Unsupported cleanup mode")

    job_id = uuid.uuid4().hex

    with maintenance_guard() as conn:

        state = conn.execute(text(f"""
            SELECT maintenance, active_job_id
            FROM {CONTROL}
            WHERE singleton = TRUE
            FOR UPDATE
        """)).mappings().one()

        if state["maintenance"] or state["active_job_id"]:
            raise RuntimeError("Another cleanup is active")

        conn.execute(text(f"""
            INSERT INTO {JOBS} (
                job_id, mode, source, batch_id,
                status, phase, plan
            )
            VALUES (
                :job_id, :mode, :source, :batch_id,
                'PLANNED', 'PLANNED',
                CAST(:plan AS JSONB)
            )
        """), {
            "job_id": job_id,
            "mode": mode,
            "source": source,
            "batch_id": batch_id,
            "plan": json.dumps(plan),
        })

        conn.execute(text(f"""
            UPDATE {CONTROL}
            SET maintenance = TRUE,
                active_job_id = :job_id,
                updated_at = NOW()
            WHERE singleton = TRUE
        """), {"job_id": job_id})

    return job_id


def cancel_planned_cleanup(job_id):

    with maintenance_guard() as conn:

        state = conn.execute(text(f"""
            SELECT maintenance, active_job_id
            FROM {CONTROL}
            WHERE singleton = TRUE
            FOR UPDATE
        """)).mappings().one()

        if (
            not state["maintenance"]
            or state["active_job_id"] != job_id
        ):
            raise RuntimeError("Cleanup ownership mismatch")

        result = conn.execute(text(f"""
            UPDATE {JOBS}
            SET status = 'CANCELLED',
                updated_at = NOW(),
                finished_at = NOW()
            WHERE job_id = :job_id
              AND status = 'PLANNED'
              AND phase = 'PLANNED'
        """), {"job_id": job_id})

        if result.rowcount != 1:
            raise RuntimeError(
                "Cleanup cannot be safely cancelled"
            )

        conn.execute(text(f"""
            UPDATE {CONTROL}
            SET maintenance = FALSE,
                active_job_id = NULL,
                updated_at = NOW()
            WHERE singleton = TRUE
        """))


PHASES = (
    "PLANNED",
    "QUIESCED",
    "STORAGE_CLEARED",
    "DATABASE_CLEARED",
    "AIRFLOW_CLEARED",
    "VERIFIED",
)


def read_owned_job(conn, job_id):

    state = conn.execute(text(f"""
        SELECT maintenance, active_job_id
        FROM {CONTROL}
        WHERE singleton = TRUE
        FOR UPDATE
    """)).mappings().one()

    if (
        not state["maintenance"]
        or state["active_job_id"] != job_id
    ):
        raise RuntimeError("Cleanup ownership mismatch")

    job = conn.execute(text(f"""
        SELECT *
        FROM {JOBS}
        WHERE job_id = :job_id
        FOR UPDATE
    """), {"job_id": job_id}).mappings().one()

    return dict(job)


def advance_cleanup(job_id, expected_phase, next_phase, receipt):

    if expected_phase not in PHASES[:-1]:
        raise ValueError("Invalid current phase")

    if PHASES[PHASES.index(expected_phase) + 1] != next_phase:
        raise ValueError("Invalid phase transition")

    with maintenance_guard() as conn:

        job = read_owned_job(conn, job_id)

        if job["phase"] != expected_phase:
            raise RuntimeError("Unexpected cleanup phase")

        if job["status"] not in ("PLANNED", "RUNNING"):
            raise RuntimeError("Invalid cleanup status")

        result = dict(job["result"])
        result[next_phase] = receipt

        conn.execute(text(f"""
            UPDATE {JOBS}
            SET phase = :phase,
                status = 'RUNNING',
                result = CAST(:result AS JSONB),
                updated_at = NOW()
            WHERE job_id = :job_id
        """), {
            "job_id": job_id,
            "phase": next_phase,
            "result": json.dumps(result),
        })


def mark_cleanup_failed(job_id, error_message):

    with maintenance_guard() as conn:

        read_owned_job(conn, job_id)

        conn.execute(text(f"""
            UPDATE {JOBS}
            SET status = 'NEEDS_RECONCILE',
                error_message = :error,
                updated_at = NOW()
            WHERE job_id = :job_id
        """), {
            "job_id": job_id,
            "error": str(error_message)[:2000],
        })


def complete_cleanup(job_id):

    with maintenance_guard() as conn:

        job = read_owned_job(conn, job_id)

        if (
            job["phase"] != "VERIFIED"
            or job["status"] != "RUNNING"
        ):
            raise RuntimeError("Cleanup not verified")

        conn.execute(text(f"""
            UPDATE {JOBS}
            SET status = 'COMPLETED',
                error_message = NULL,
                updated_at = NOW(),
                finished_at = NOW()
            WHERE job_id = :job_id
        """), {"job_id": job_id})

        conn.execute(text(f"""
            UPDATE {CONTROL}
            SET maintenance = FALSE,
                active_job_id = NULL,
                updated_at = NOW()
            WHERE singleton = TRUE
        """))


WORKER_LOCK_ID = 731940006


@contextmanager
def cleanup_worker_guard():
    """Prevent concurrent cleanup executors."""

    engine = get_engine()

    try:
        with engine.begin() as conn:

            acquired = conn.execute(text(
                "SELECT pg_try_advisory_xact_lock(:id)"
            ), {"id": WORKER_LOCK_ID}).scalar_one()

            if not acquired:
                raise RuntimeError(
                    "Cleanup worker already active"
                )

            yield

    finally:
        engine.dispose()


def resume_cleanup(job_id):

    with maintenance_guard() as conn:

        job = read_owned_job(conn, job_id)

        if job["status"] not in (
            "PLANNED",
            "RUNNING",
            "NEEDS_RECONCILE",
        ):
            raise RuntimeError(
                "Cleanup cannot be resumed"
            )

        if job["phase"] not in PHASES:
            raise RuntimeError(
                "Invalid persisted checkpoint"
            )

        conn.execute(text(f"""
            UPDATE {JOBS}
            SET status = 'RUNNING',
                error_message = NULL,
                updated_at = NOW()
            WHERE job_id = :job_id
        """), {"job_id": job_id})

        job["status"] = "RUNNING"

        return job


def get_cleanup_job(job_id):

    engine = get_engine()

    try:
        with engine.connect() as conn:

            row = conn.execute(text(f"""
                SELECT *
                FROM {JOBS}
                WHERE job_id = :job_id
            """), {"job_id": job_id}).mappings().first()

            return dict(row) if row else None

    finally:
        engine.dispose()
