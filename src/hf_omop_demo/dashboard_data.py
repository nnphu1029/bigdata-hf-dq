"""Read-only data accessors for the Streamlit monitoring dashboard."""
from __future__ import annotations

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine


def get_run_history(engine: Engine, limit: int = 100) -> pd.DataFrame:
    """Return the most recent pipeline runs, newest first."""
    return pd.read_sql_query(
        text("""
            SELECT run_id, status, started_at, finished_at,
                   input_counts_json, summary_json, output_path, error_message
            FROM analytics.dq_run
            ORDER BY started_at DESC
            LIMIT :limit
        """),
        engine,
        params={"limit": int(limit)},
    )


def get_issues(
    engine: Engine,
    run_id: str,
    severity: list[str] | None = None,
    table_name: str | None = None,
    rule_id: str | None = None,
    search_text: str | None = None,
    limit: int = 5000,
) -> pd.DataFrame:
    """Query issue rows with parameterized filters and a bounded result size."""
    clauses = ["run_id = :run_id"]
    params: dict = {"run_id": run_id, "limit": int(limit)}

    if severity is not None:
        clauses.append("severity = ANY(:severity)")
        params["severity"] = severity
    if table_name and table_name != "All":
        clauses.append("table_name = :table_name")
        params["table_name"] = table_name
    if rule_id and rule_id != "All":
        clauses.append("rule_id = :rule_id")
        params["rule_id"] = rule_id
    if search_text:
        clauses.append("(COALESCE(record_id, '') ILIKE :search OR COALESCE(evidence_json, '') ILIKE :search)")
        params["search"] = f"%{search_text}%"

    query = f"""
        SELECT issue_id, engine, rule_id, category, issue_type, severity, scope,
               table_name, record_id, person_id, event_timestamp, evidence_json
        FROM analytics.issue_detail
        WHERE {' AND '.join(clauses)}
        ORDER BY CASE severity
                   WHEN 'ERROR' THEN 1 WHEN 'WARNING' THEN 2
                   WHEN 'REVIEW' THEN 3 ELSE 4 END,
                 table_name, rule_id, event_timestamp NULLS LAST
        LIMIT :limit
    """
    return pd.read_sql_query(text(query), engine, params=params)


def get_issue_groups(engine: Engine, run_id: str) -> pd.DataFrame:
    """Return grouped findings for one immutable run identifier."""
    return pd.read_sql_query(
        text("""
            SELECT group_id, engine, category, issue_type, rule_id, severity,
                   table_name, issue_count, person_count, sample_issue_id
            FROM analytics.issue_group
            WHERE run_id = :run_id
            ORDER BY issue_count DESC, severity, rule_id
        """),
        engine,
        params={"run_id": run_id},
    )


def get_quality_metrics(engine: Engine, run_id: str) -> pd.DataFrame:
    """Return field-level missingness statistics for one run."""
    return pd.read_sql_query(
        text("""
            SELECT table_name, field_name, row_count, missing_count, missing_rate
            FROM analytics.quality_metric
            WHERE run_id = :run_id
            ORDER BY table_name, missing_rate DESC, field_name
        """),
        engine,
        params={"run_id": run_id},
    )


def get_rule_summaries(engine: Engine, run_id: str) -> pd.DataFrame:
    """Return execution counts and timings for the selected SQL/model rules."""
    return pd.read_sql_query(
        text("""
            SELECT rule_id, category, severity, enabled, issue_count, duration_ms
            FROM analytics.rule_run_summary
            WHERE run_id = :run_id
            ORDER BY category, rule_id
        """),
        engine,
        params={"run_id": run_id},
    )


def get_issue_breakdowns(engine: Engine, run_id: str) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Return complete aggregate counts without loading every issue row."""
    severity = pd.read_sql_query(
        text("SELECT severity, COUNT(*) AS issue_count FROM analytics.issue_detail WHERE run_id = :run_id GROUP BY severity ORDER BY severity"),
        engine, params={"run_id": run_id},
    )
    engines = pd.read_sql_query(
        text("SELECT engine, COUNT(*) AS issue_count FROM analytics.issue_detail WHERE run_id = :run_id GROUP BY engine ORDER BY engine"),
        engine, params={"run_id": run_id},
    )
    total = int(severity["issue_count"].sum()) if not severity.empty else 0
    return severity, engines, {"total": total}
