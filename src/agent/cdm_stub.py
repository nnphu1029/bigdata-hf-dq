"""Create correction proposals (via agent.correction) for OMOP quality issue groups and record reviews."""

from sqlalchemy import text
from hf_omop_demo.gold import lock_demo_source, prepare_demo_revision
from agent.correction import build_proposals, ensure_correction_tables


from agent.review_lock import REVIEW_LOCK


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

    Every new DQ run receives fresh pending proposals. A prior "approved"
    decision does NOT certify the newly checked dataset. ``llm=True`` uses
    the LLM from env if configured.
    """
    return persist_proposals(conn, run_id, build_proposals(conn, run_id, llm=llm))


def persist_proposals(conn, run_id, proposals):
    """Store already-built proposals, so generation and persistence can be timed separately."""
    conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS analytics.cdm_proposal (
                run_id VARCHAR(36) NOT NULL,
                group_id VARCHAR(40) NOT NULL,
                recommendation TEXT NOT NULL,
                sql_preview TEXT,
                status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','accepted_risk')),
                reviewer TEXT,
                reviewed_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (run_id, group_id),
                FOREIGN KEY (run_id, group_id) REFERENCES analytics.issue_group (run_id, group_id) ON DELETE CASCADE
            )
    """)
    conn.exec_driver_sql("ALTER TABLE analytics.cdm_proposal ADD COLUMN IF NOT EXISTS sql_preview TEXT")
    ensure_correction_tables(conn)
    agent_proposals = {p.group_id: p for p in proposals}
    # DQ rechecks must make fresh proposals: carrying an "approved" status
    # forward can misreport an issue resolved without applying any changes.
    group_ids = [row["group_id"] for row in conn.execute(
        text("SELECT group_id FROM analytics.issue_group WHERE run_id = :run"),
        {"run": run_id}).mappings()]
    rows = []
    for group_id in group_ids:
        prop = agent_proposals.get(group_id)
        if prop is None:
            continue
        rows.append({
            "run_id": run_id, "group_id": prop.group_id,
            "recommendation": prop.recommendation,
            "sql_preview": prop.sql_preview, "explanation": prop.explanation,
            "fix_type": prop.fix_type, "confidence": prop.confidence, "risk": prop.risk,
            "source": prop.source, "ops_json": prop.ops_json() if prop.ops else None,
            "affected_rows": prop.affected_rows,
            "status": "pending", "reviewer": None, "reviewed_at": None,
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


def review_proposal(engine, run_id, group_id, reviewer, decision, *, reason=None):
    """Record a rejection or explicit acceptance of an unresolved risk.

    Never approve/mark as applied here: executable proposals MUST use
    apply_proposal() so that data and audit ledger change atomically.
    """
    from agent.correction.executor import ensure_correction_tables
    reviewer = (reviewer or "").strip()
    reason = (reason or "").strip()
    if decision not in {"accepted_risk", "rejected"} or not reviewer:
        raise ValueError("Chỉ được từ chối hoặc chấp nhận rủi ro với người duyệt hợp lệ.")
    if decision == "accepted_risk" and len(reason) < 8:
        raise ValueError("Chấp nhận giữ nguyên phải có lý do cụ thể (ít nhất 8 ký tự).")
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(%s)", (REVIEW_LOCK,))
        ensure_correction_tables(conn)
        result = conn.execute(text("""
            UPDATE analytics.cdm_proposal
            SET status = :decision, reviewer = :reviewer, reviewed_at = NOW(),
                reason = :reason, applied_status = CASE
                    WHEN :decision = 'accepted_risk' THEN 'accepted_risk'
                    ELSE 'not_applied' END
            WHERE run_id = :run_id AND group_id = :group_id AND status = 'pending'
              AND (:decision = 'rejected' OR ops_json IS NULL)
              AND EXISTS (
                  SELECT 1 FROM (
                      SELECT d.run_id FROM analytics.dq_run d
                      JOIN analytics.bronze_demo_load l
                        ON (d.summary_json::jsonb ->> 'demo_revision') = (to_jsonb(l) ->> 'revision')
                      WHERE d.status = 'COMPLETED'
                        AND d.summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
                      ORDER BY d.started_at DESC, d.run_id DESC LIMIT 1
                  ) r WHERE r.run_id = :run_id
              )
        """), {"run_id": run_id, "group_id": group_id, "decision": decision,
               "reviewer": reviewer, "reason": reason or None})
        return result.rowcount == 1
