"""Create correction proposals (via agent.correction) for OMOP quality issue groups and record reviews."""

from sqlalchemy import text
from hf_omop_demo.gold import lock_demo_source, prepare_demo_revision
from agent.correction import build_proposals, ensure_correction_tables


REVIEW_LOCK = 482621


def run_demo_check(engine, run_pipeline, *, report):
    """Run one demo check and make its proposals visible together."""
    with engine.begin() as conn:
        if not conn.exec_driver_sql(
            "SELECT pg_try_advisory_xact_lock(%s)", (REVIEW_LOCK,)
        ).scalar_one():
            return None
        lock_demo_source(conn)
        revision = prepare_demo_revision(conn)
        previous = conn.execute(text("""
            SELECT run_id
            FROM analytics.dq_run
            WHERE status = 'COMPLETED' AND summary_json::jsonb ->> 'demo_revision' = :revision
              AND summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
            ORDER BY started_at DESC, run_id DESC LIMIT 1
        """), {"revision": revision}).mappings().first()
        result = run_pipeline(engine, report=report)
        count = create_proposals(conn, result["run_id"], previous["run_id"] if previous else None)
        if revision is not None:
            conn.exec_driver_sql("""
                UPDATE analytics.dq_run
                SET summary_json = (summary_json::jsonb ||
                    jsonb_build_object('demo_revision', CAST(%s AS text)))::text
                WHERE run_id = %s AND status = 'COMPLETED'
            """, (revision, result["run_id"]))
    return result, count


def create_proposals(conn, run_id, previous_run_id=None, *, llm=True):
    """Ask the correction agent for one proposal per issue group of ``run_id`` and store them.

    Review state (status/reviewer) is carried over from the previous run only when the group's
    evidence AND the proposed operations are unchanged. ``llm=True`` uses the LLM from env if configured.
    """
    conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS analytics.cdm_proposal (
                run_id VARCHAR(36) NOT NULL,
                group_id VARCHAR(40) NOT NULL,
                recommendation TEXT NOT NULL,
                sql_preview TEXT,
                status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
                reviewer TEXT,
                reviewed_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (run_id, group_id),
                FOREIGN KEY (run_id, group_id) REFERENCES analytics.issue_group (run_id, group_id) ON DELETE CASCADE
            )
    """)
    conn.exec_driver_sql("ALTER TABLE analytics.cdm_proposal ADD COLUMN IF NOT EXISTS sql_preview TEXT")
    ensure_correction_tables(conn)
    agent_proposals = {p.group_id: p for p in build_proposals(conn, run_id, llm=llm)}
    groups = conn.execute(text("""
        WITH findings AS (
            SELECT g.run_id, g.group_id,
                   array_agg(jsonb_build_array(d.issue_id, d.scope, d.event_timestamp)
                             ORDER BY d.issue_id) AS evidence
            FROM analytics.issue_group g
            JOIN analytics.issue_detail d ON d.run_id = g.run_id
             AND ROW(d.engine, d.category, d.issue_type, d.rule_id, d.severity, d.table_name)
                 IS NOT DISTINCT FROM
                 ROW(g.engine, g.category, g.issue_type, g.rule_id, g.severity, g.table_name)
            WHERE g.run_id IN (:run_id, :previous_run_id)
            GROUP BY g.run_id, g.group_id
        )
        SELECT g.group_id, p.recommendation AS previous_recommendation, p.ops_json AS previous_ops,
               p.status, p.reviewer, p.reviewed_at
        FROM analytics.issue_group g
        LEFT JOIN findings current ON current.run_id = g.run_id AND current.group_id = g.group_id
        LEFT JOIN findings previous ON previous.run_id = :previous_run_id
            AND previous.group_id = g.group_id AND previous.evidence = current.evidence
        LEFT JOIN analytics.cdm_proposal p ON p.run_id = previous.run_id AND p.group_id = previous.group_id
        WHERE g.run_id = :run_id
    """), {"run_id": run_id, "previous_run_id": previous_run_id}).mappings()
    rows = []
    for group in groups:
        prop = agent_proposals.get(group["group_id"])
        if prop is None:
            continue
        unchanged = (
            prop.recommendation == group["previous_recommendation"]
            and (prop.ops_json() if prop.ops else None) == (group["previous_ops"] if group["previous_ops"] not in (None, "[]") else None)
        )
        rows.append({
            "run_id": run_id, "group_id": prop.group_id, "recommendation": prop.recommendation,
            "sql_preview": prop.sql_preview, "explanation": prop.explanation, "fix_type": prop.fix_type,
            "confidence": prop.confidence, "risk": prop.risk, "source": prop.source,
            "ops_json": prop.ops_json() if prop.ops else None, "affected_rows": prop.affected_rows,
            "status": group["status"] if unchanged and group["status"] else "pending",
            "reviewer": group["reviewer"] if unchanged else None,
            "reviewed_at": group["reviewed_at"] if unchanged else None,
        })
    if rows:
        conn.execute(text("""
            INSERT INTO analytics.cdm_proposal
                (run_id, group_id, recommendation, sql_preview, explanation, fix_type, confidence, risk, source,
                 ops_json, affected_rows, status, reviewer, reviewed_at)
            VALUES (:run_id, :group_id, :recommendation, :sql_preview, :explanation, :fix_type, :confidence, :risk,
                    :source, :ops_json, :affected_rows, :status, :reviewer, :reviewed_at)
            ON CONFLICT (run_id, group_id) DO NOTHING
        """), rows)
    return len(rows)


def review_proposal(engine, run_id, group_id, reviewer, decision):
    if decision not in {"approved", "rejected"} or not reviewer.strip():
        raise ValueError("Cần tên người duyệt và quyết định hợp lệ.")
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(%s)", (REVIEW_LOCK,))
        result = conn.execute(text("""
            UPDATE analytics.cdm_proposal
            SET status = :decision, reviewer = :reviewer, reviewed_at = NOW()
            WHERE run_id = :run_id AND group_id = :group_id AND status = 'pending'
              AND EXISTS (
                  SELECT 1 FROM (
                      SELECT d.run_id FROM analytics.dq_run d
                      JOIN analytics.bronze_demo_load l
                        ON (d.summary_json::jsonb ->> 'demo_revision') = (to_jsonb(l) ->> 'revision')
                      WHERE d.status = 'COMPLETED'
                        AND d.summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
                      ORDER BY d.started_at DESC, d.run_id DESC LIMIT 1
                  ) r
                  WHERE r.run_id = :run_id
              )
        """), {"run_id": run_id, "group_id": group_id, "decision": decision, "reviewer": reviewer.strip()})
        return result.rowcount == 1
