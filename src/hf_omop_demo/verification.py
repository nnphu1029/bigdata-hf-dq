"""Per-finding, run-scoped review. No edits to clinical rows or detector results."""

# Only the two detectors emitted by phase3_models.py qualify. Other rules fail closed.
REVIEWABLE = """(i.severity = 'REVIEW' AND i.category = 'STATISTICAL'
 AND i.person_id IS NOT NULL AND (
 (i.engine = 'IQR' AND substr(i.rule_id,1,4) = 'IQR_' AND i.scope = 'RECORD'
  AND i.issue_type = 'UNIVARIATE_OUTLIER' AND i.table_name = 'MEASUREMENT'
  AND i.record_id IS NOT NULL)
 OR (i.engine = 'ISOLATION_FOREST' AND i.rule_id = 'IF_PATIENT_YEAR_FEATURES'
  AND i.scope = 'PATIENT_YEAR' AND i.table_name = 'PATIENT_YEAR_FEATURES'
  AND i.issue_type = 'MULTIVARIATE_ANOMALY')))"""

DDL = """CREATE TABLE IF NOT EXISTS analytics.stat_review_event (
 run_id VARCHAR(36) NOT NULL, issue_id VARCHAR(40) NOT NULL,
 version INTEGER NOT NULL CHECK (version > 0), person_id BIGINT NOT NULL,
 rule_id TEXT NOT NULL, record_id TEXT, event_timestamp TIMESTAMP, evidence_json TEXT NOT NULL,
 decision TEXT NOT NULL CHECK (decision IN ('verified_valid','revoked')),
 reviewer TEXT NOT NULL CHECK (length(trim(reviewer)) > 0),
 reason TEXT NOT NULL CHECK (length(trim(reason)) >= 8),
 decided_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY (run_id,issue_id,version)
)"""

LAST = """v.run_id=i.run_id AND v.issue_id=i.issue_id AND v.version=(
 SELECT max(h.version) FROM analytics.stat_review_event h
 WHERE h.run_id=i.run_id AND h.issue_id=i.issue_id)"""
MATCH = """v.decision='verified_valid' AND v.person_id=i.person_id AND v.rule_id=i.rule_id
 AND v.record_id IS NOT DISTINCT FROM i.record_id
 AND v.event_timestamp IS NOT DISTINCT FROM i.event_timestamp AND v.evidence_json=i.evidence_json"""


def eligible_sql(has_events):
    """Common membership query for counting and all Gold write paths."""
    cleared = f""" AND NOT COALESCE(({REVIEWABLE} AND EXISTS (
        SELECT 1 FROM analytics.stat_review_event v WHERE {LAST} AND {MATCH}
    )),FALSE)""" if has_events else ""
    return f"""SELECT p.person_id FROM cdm.person p WHERE NOT EXISTS (
        SELECT 1 FROM analytics.issue_detail i WHERE i.run_id=:run_id
        AND i.person_id=p.person_id AND i.severity <> 'INFO'{cleared})"""


def has_history(conn):
    return conn.exec_driver_sql(
        "SELECT to_regclass('analytics.stat_review_event') IS NOT NULL"
    ).scalar_one()


def list_findings(conn, run_id, issue_id=None, *, selected=None):
    from sqlalchemy import text
    has = has_history(conn)
    fields = (f"v.version, v.reviewer, v.reason, v.decided_at, COALESCE(({MATCH}),FALSE) AS verified"
              if has else "NULL AS version, NULL AS reviewer, NULL AS reason, NULL AS decided_at, FALSE AS verified")
    join = f"LEFT JOIN analytics.stat_review_event v ON {LAST}" if has else ""
    by_id = "AND i.issue_id=:issue_id" if issue_id is not None else ""
    if selected is not None:
        by_id = "AND i.issue_id=ANY(:selected)"
    result = conn.execute(text(f"""
        SELECT i.run_id,i.issue_id,i.rule_id,i.person_id,i.record_id,i.event_timestamp,
               i.evidence_json,{fields}
        FROM analytics.issue_detail i JOIN cdm.person p ON p.person_id=i.person_id
        {join} WHERE i.run_id=:run_id AND {REVIEWABLE} {by_id}
        ORDER BY i.person_id,i.rule_id,i.issue_id
    """), {"run_id":run_id,"issue_id":issue_id,"selected":selected})
    return [dict(r) for r in result.mappings()]


def record_decision(engine, shown, reviewer, reason, *, revoke=False):
    """Called inside registry.review_current_batch. Serialize with DQ, edits and release."""
    from sqlalchemy import text
    from .gold import assess, lock_demo_source, REVIEW_LOCK
    reviewer, reason = reviewer.strip(), reason.strip()
    if not reviewer or len(reason)<8:
        raise ValueError("Cần tên người duyệt và căn cứ ít nhất 8 ký tự.")
    run = shown["run_id"]
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(%s)", (REVIEW_LOCK,))
        lock_demo_source(conn)
        gate = assess(conn, 90)
        if not gate or gate["run_id"] != run or gate["published"]:
            raise ValueError("Lần kiểm định đã cũ, bị chặn hoặc đã phát hành. Hãy cập nhật trạng thái.")
        conn.exec_driver_sql(DDL)
        rows = list_findings(conn, run, shown["issue_id"])
        if not rows or rows[0] != shown or bool(rows[0]["verified"]) != revoke:
            raise ValueError("Cảnh báo đã thay đổi hoặc không thể xác minh. Hãy tải lại.")
        if not shown["evidence_json"] or shown["evidence_json"].strip() in ("", "{}", "null"):
            raise ValueError("Thiếu bằng chứng của bộ kiểm định.")
        conn.execute(text(INSERT_EVENT), {**rows[0], "version":(shown["version"] or 0)+1,
               "decision":"revoked" if revoke else "verified_valid",
               "reviewer":reviewer, "reason":reason})


INSERT_EVENT = """
            INSERT INTO analytics.stat_review_event
             (run_id,issue_id,version,person_id,rule_id,record_id,event_timestamp,
              evidence_json,decision,reviewer,reason)
            VALUES (:run_id,:issue_id,:version,:person_id,:rule_id,:record_id,:event_timestamp,
                    :evidence_json,:decision,:reviewer,:reason)
        """
