"""PostgreSQL serving schema for verified DQ publications."""

import hashlib
import json

from sqlalchemy import text

DDL = (
    """
    CREATE SCHEMA IF NOT EXISTS dq_serving
    """,
    """
    CREATE TABLE IF NOT EXISTS dq_serving.runs (
        dq_run_id VARCHAR(32) PRIMARY KEY,
        source TEXT NOT NULL,
        batch_id VARCHAR(32) NOT NULL,
        approval_id VARCHAR(32) NOT NULL,
        attempt_id VARCHAR(32) NOT NULL,
        publication_sha256 VARCHAR(64) NOT NULL,
        manifest_sha256 VARCHAR(64) NOT NULL,
        partial BOOLEAN NOT NULL,
        summary JSONB NOT NULL,
        detector_counts JSONB NOT NULL,
        synchronized_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dq_serving.findings (
        dq_run_id VARCHAR(32) NOT NULL
            REFERENCES dq_serving.runs(dq_run_id)
            ON DELETE CASCADE,
        issue_id VARCHAR(32) NOT NULL,
        group_id VARCHAR(32) NOT NULL,
        engine TEXT NOT NULL,
        category TEXT NOT NULL,
        issue_type TEXT NOT NULL,
        rule_id TEXT NOT NULL,
        severity TEXT NOT NULL,
        scope TEXT NOT NULL,
        table_name TEXT NOT NULL,
        record_id TEXT,
        person_id BIGINT,
        event_timestamp TIMESTAMP,
        evidence_json JSONB NOT NULL,
        detected_at TIMESTAMP NOT NULL,
        PRIMARY KEY (dq_run_id, issue_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dq_serving.issue_groups (
        dq_run_id VARCHAR(32) NOT NULL
            REFERENCES dq_serving.runs(dq_run_id)
            ON DELETE CASCADE,
        group_id VARCHAR(32) NOT NULL,
        engine TEXT NOT NULL,
        category TEXT NOT NULL,
        issue_type TEXT NOT NULL,
        rule_id TEXT NOT NULL,
        severity TEXT NOT NULL,
        table_name TEXT NOT NULL,
        issue_count BIGINT NOT NULL CHECK (issue_count >= 0),
        person_count BIGINT NOT NULL CHECK (person_count >= 0),
        sample_issue_id VARCHAR(32) NOT NULL,
        PRIMARY KEY (dq_run_id, group_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dq_serving.table_metrics (
        dq_run_id VARCHAR(32) NOT NULL
            REFERENCES dq_serving.runs(dq_run_id)
            ON DELETE CASCADE,
        table_name TEXT NOT NULL,
        total_records BIGINT NOT NULL,
        affected_records BIGINT NOT NULL,
        clean_records BIGINT NOT NULL,
        affected_rate_pct DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (dq_run_id, table_name),
        CHECK (
            total_records >= 0
            AND affected_records >= 0
            AND clean_records >= 0
            AND affected_records + clean_records = total_records
        )
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS dq_serving_batch_idx
    ON dq_serving.runs (
        source, batch_id, synchronized_at DESC
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS dq_serving_engine_idx
    ON dq_serving.findings (
        dq_run_id, engine, issue_id
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS dq_serving_severity_idx
    ON dq_serving.findings (
        dq_run_id, severity, issue_id
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS dq_serving_group_idx
    ON dq_serving.findings (
        dq_run_id, group_id, issue_id
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS dq_serving_table_idx
    ON dq_serving.findings (
        dq_run_id, table_name, issue_id
    )
    """,
)


def verified_serving_replay(conn, manifest):
    """Run inside a transaction, after the publication has been verified."""
    if manifest["status"] != "PUBLISHED":
        raise RuntimeError("DQ publication is not verified")
    run_id = manifest["dq_run_id"]
    digest = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")).hexdigest()
    params = {"run": run_id}
    conn.execute(text("SET LOCAL lock_timeout = '15s'"))
    conn.execute(text(
        "SELECT pg_advisory_xact_lock(hashtextextended(:run, 731940004))"
    ), params)
    previous = conn.execute(text(
        "SELECT manifest_sha256 FROM dq_serving.runs WHERE dq_run_id = :run"
    ), params).scalar_one_or_none()
    if previous is None:
        return None
    if previous != digest:
        raise RuntimeError("Immutable manifest conflict")

    counts = conn.execute(text("""
        SELECT
            (SELECT COUNT(*) FROM dq_serving.findings
             WHERE dq_run_id = :run) AS findings,
            (SELECT COUNT(*) FROM dq_serving.issue_groups
             WHERE dq_run_id = :run) AS issue_groups,
            (SELECT COUNT(*) FROM dq_serving.table_metrics
             WHERE dq_run_id = :run) AS table_metrics
    """), params).mappings().one()
    for artifact, table in (("issues_detail", "findings"),
                            ("issue_groups", "issue_groups"),
                            ("table_metrics", "table_metrics")):
        if counts[table] != int(manifest["artifacts"][artifact]["rows"]):
            raise RuntimeError(f"{table}: serving row count mismatch")
    return dict(counts)


def init_serving_schema(engine):
    with engine.begin() as conn:
        conn.execute(text("""
            SELECT pg_advisory_xact_lock(731940004)
        """))

        for statement in DDL:
            conn.exec_driver_sql(statement)


def main():
    from hf_omop_demo.db import get_engine

    engine = get_engine()

    try:
        init_serving_schema(engine)

        with engine.connect() as conn:
            tables = conn.execute(text("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'dq_serving'
                ORDER BY table_name
            """)).scalars().all()

            expected = {
                "runs",
                "findings",
                "issue_groups",
                "table_metrics",
            }

            assert expected <= set(tables)

            for table in tables:
                print("TABLE:", table)

            print("DQ SERVING SCHEMA: SUCCESS")

    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
