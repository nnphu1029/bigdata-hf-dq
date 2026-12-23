"""Manual publication of reviewed demo OMOP snapshots."""
import json
from uuid import uuid4

from sqlalchemy import text

from .schema_spec import SCHEMA_SPEC
from .verification import eligible_sql, has_history

REVIEW_LOCK = 482621


CDM_TABLES = ", ".join(f"cdm.{table}" for table in SCHEMA_SPEC)


def set_demo_revision(conn):
    conn.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS analytics.bronze_demo_load (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton)
        )
    """)
    conn.exec_driver_sql("ALTER TABLE analytics.bronze_demo_load ADD COLUMN IF NOT EXISTS revision TEXT")
    conn.execute(text("""
        INSERT INTO analytics.bronze_demo_load (singleton, revision) VALUES (true, :revision)
        ON CONFLICT (singleton) DO UPDATE SET revision = EXCLUDED.revision
    """), {"revision": str(uuid4())})


def lock_demo_source(conn):
    conn.exec_driver_sql(f"LOCK TABLE {CDM_TABLES} IN SHARE MODE")


def demo_revision(conn):
    if conn.exec_driver_sql("SELECT to_regclass('analytics.bronze_demo_load')").scalar_one() is None:
        return None
    # Read old databases that have the singleton marker but lack a revision column.
    return conn.exec_driver_sql("""
        SELECT to_jsonb(load)->>'revision' FROM analytics.bronze_demo_load load
    """).scalar_one_or_none()


def prepare_demo_revision(conn):
    revision = demo_revision(conn)
    if revision is None and conn.exec_driver_sql(
        "SELECT to_regclass('analytics.bronze_demo_load')"
    ).scalar_one() is not None:
        if conn.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM analytics.bronze_demo_load)").scalar_one():
            set_demo_revision(conn)
            revision = demo_revision(conn)
    return revision


def _eligible_count(conn, run_id):
    query = eligible_sql(has_history(conn))
    return conn.execute(text(f"SELECT count(*) FROM ({query}) AS eligible"),
                        {"run_id": run_id}).scalar_one()


def assess(conn, threshold):
    revision = demo_revision(conn)
    latest = conn.exec_driver_sql("""
        SELECT run_id, status, summary_json, finished_at FROM analytics.dq_run
        WHERE summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
        ORDER BY started_at DESC, run_id DESC LIMIT 1
    """).mappings().first()
    if not revision or not latest or latest["status"] != "COMPLETED" or latest["finished_at"] is None:
        return None
    summary = json.loads(latest["summary_json"] or "{}")
    if summary.get("demo_revision") != revision:
        return None
    # A successful correction or rollback invalidates the PREVIOUS DQ result.
    # Dashboard session state alone is not an integrity gate (it may be lost on
    # browser refresh/server restart). Ledger timestamps are durable in PostgreSQL.
    ledger_exists = conn.exec_driver_sql(
        "SELECT to_regclass('analytics.cdm_correction') IS NOT NULL").scalar_one()
    if ledger_exists and conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM analytics.cdm_correction c
            WHERE c.applied_at >= :checked_at
               OR (c.rolled_back_at IS NOT NULL AND c.rolled_back_at >= :checked_at)
        )
    """), {"checked_at": latest["finished_at"]}).scalar_one():
        return None
    # A run-wide ERROR/CRITICAL with no patient association cannot be removed
    # by filtering particular patients from Gold.
    if conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM analytics.issue_detail i WHERE i.run_id = :r
              AND i.person_id IS NULL AND i.severity IN ('ERROR','CRITICAL')
        )
    """), {"r": latest["run_id"]}).scalar_one():
        return None
    total = conn.exec_driver_sql("SELECT count(*) FROM cdm.person").scalar_one()
    eligible = _eligible_count(conn, latest["run_id"])
    published = False
    if conn.exec_driver_sql("SELECT to_regclass('gold.omop_release')").scalar_one() is not None:
        published = conn.execute(text("""
            SELECT EXISTS (SELECT 1 FROM gold.omop_release WHERE run_id = :run_id)
        """), {"run_id": latest["run_id"]}).scalar_one()
    review_revision = 0
    if has_history(conn):
        review_revision = conn.execute(text("""
            SELECT count(*) FROM analytics.stat_review_event WHERE run_id=:run
        """), {"run": latest["run_id"]}).scalar_one()
    return {
        "review_revision": review_revision,
        "run_id": latest["run_id"], "total": total, "eligible": eligible,
        "percent": 100 * eligible / total if total else 0,
        "passed": threshold is not None and eligible > 0 and 100 * eligible >= threshold * total,
        "published": published,
    }


def publish(engine, run_id, threshold):
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(%s)", (REVIEW_LOCK,))
        lock_demo_source(conn)
        gate = assess(conn, threshold)
        if not gate or gate["run_id"] != run_id or not gate["passed"] or gate["published"]:
            raise ValueError("Kết quả hiện tại chưa đủ điều kiện hoặc đã được phát hành.")
        conn.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS gold")
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS gold.omop_release (
                run_id VARCHAR(36) PRIMARY KEY,
                released_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                threshold INTEGER NOT NULL,
                person_count INTEGER NOT NULL
            )
        """)
        inserted = conn.execute(text("""
            INSERT INTO gold.omop_release (run_id, threshold, person_count)
            VALUES (:run_id, :threshold, :eligible)
            ON CONFLICT DO NOTHING RETURNING run_id
        """), {**gate, "threshold": threshold}).scalar_one_or_none()
        if not inserted:
            raise ValueError("Lần chạy này đã được phát hành.")
        members = eligible_sql(has_history(conn))
        conn.execute(text(f"CREATE TEMP TABLE gold_eligible_people ON COMMIT DROP AS {members}"),
                     {"run_id":run_id})
        for table in SCHEMA_SPEC:
            conn.exec_driver_sql(f"""
                CREATE TABLE IF NOT EXISTS gold.omop_{table} AS
                SELECT NULL::varchar(36) AS release_run_id, source.* FROM cdm.{table} source WHERE FALSE
            """)
            conn.execute(text(f"""
                INSERT INTO gold.omop_{table}
                SELECT :run_id, source.* FROM cdm.{table} source
                JOIN gold_eligible_people eligible USING (person_id)
            """), {"run_id": run_id})
        return gate


def pending_edits(conn, run):
    if not conn.exec_driver_sql("SELECT to_regclass('analytics.cdm_proposal')").scalar():
        return 0
    return conn.scalar(text("""SELECT count(*) FROM analytics.cdm_proposal p
        WHERE run_id=:r AND status='pending' AND to_jsonb(p)->>'ops_json' IS NOT NULL"""), {"r":run})


def blockers(conn, run):
    """Match Gold membership exactly, counting individual people and remaining issues."""
    from .verification import LAST, MATCH, REVIEWABLE
    cleared = f"""AND NOT COALESCE(({REVIEWABLE} AND EXISTS
        (SELECT 1 FROM analytics.stat_review_event v WHERE {LAST} AND {MATCH})),false)""" if has_history(conn) else ""
    return [dict(x) for x in conn.execute(text(f"""
        WITH remaining AS (
          SELECT i.rule_id, i.person_id, count(*) OVER (PARTITION BY i.person_id) n
          FROM analytics.issue_detail i JOIN cdm.person p ON p.person_id=i.person_id
          WHERE i.run_id=:r AND i.severity <> 'INFO' {cleared})
        SELECT rule_id, count(*) issues, count(distinct person_id) people,
               count(*) filter(where n=1) single_issue
        FROM remaining GROUP BY rule_id ORDER BY single_issue DESC,people DESC,rule_id
    """),{"r":run}).mappings()]
