"""Normalize all detector outputs, group issues and create agent-ready JSONL."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy.engine import Engine


def _json_safe(value: Any):
    """Convert nested Pandas/NumPy/date values to JSON-safe values."""
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.generic):
        value = value.item()
    # Treat NaN/NaT/NA as JSON null; never emit non-standard JSON NaN tokens.
    if isinstance(value, float) and not math.isfinite(value):
        # Preserve a readable representation while keeping emitted JSON valid.
        return repr(value)
    if pd.isna(value):
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def normalize_issues(issues: list[dict], output_dir: Path) -> pd.DataFrame:
    """Convert SQL and statistical alerts to one stable issue schema."""
    normalized: list[dict] = []
    for item in issues:
        evidence = _json_safe(item.get("evidence") or {})
        identity = "|".join([
            str(item.get("engine")),
            str(item.get("rule_id")),
            str(item.get("table_name")),
            str(item.get("record_id")),
            str(item.get("person_id")),
            json.dumps(evidence, sort_keys=True, ensure_ascii=False, default=str),
        ])
        issue_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
        event_timestamp = item.get("event_timestamp")
        normalized.append({
            "issue_id": issue_id,
            "engine": item.get("engine", "UNKNOWN"),
            "rule_id": item.get("rule_id", "UNKNOWN"),
            "category": item.get("category"),
            "issue_type": item.get("issue_type", "DATA_QUALITY_ISSUE"),
            "severity": str(item.get("severity", "INFO")).upper(),
            "scope": str(item.get("scope", "RECORD")).upper(),
            "table_name": item.get("table_name"),
            "record_id": None if item.get("record_id") is None else str(item.get("record_id")),
            "person_id": _json_safe(item.get("person_id")),
            "event_timestamp": _json_safe(event_timestamp),
            "evidence_json": json.dumps(evidence, ensure_ascii=False, default=str),
        })

    columns = [
        "issue_id", "engine", "rule_id", "category", "issue_type", "severity",
        "scope", "table_name", "record_id", "person_id", "event_timestamp", "evidence_json",
    ]
    result = pd.DataFrame(normalized, columns=columns)
    # Ensure SQLAlchemy sends typed timestamps/integers rather than text/object
    # values when the result is persisted to PostgreSQL.
    result["event_timestamp"] = pd.to_datetime(result["event_timestamp"], format="mixed", errors="coerce")
    result["person_id"] = pd.to_numeric(result["person_id"], errors="coerce").astype("Int64")
    output_dir.mkdir(parents=True, exist_ok=True)
    result.to_parquet(output_dir / "issues_detail.parquet", index=False, engine="pyarrow")
    result.to_json(
        output_dir / "issues_detail.jsonl",
        orient="records", lines=True, force_ascii=False,
    )
    return result


def group_issues(issues_df: pd.DataFrame, output_dir: Path) -> pd.DataFrame:
    """Aggregate repeated findings by detector, rule, severity and table."""
    group_columns = ["engine", "category", "issue_type", "rule_id", "severity", "table_name"]
    output_columns = [
        "group_id", "engine", "category", "issue_type", "rule_id", "severity",
        "table_name", "issue_count", "person_count", "sample_issue_id",
    ]
    records: list[dict] = []

    if not issues_df.empty:
        for key, group in issues_df.groupby(group_columns, dropna=False):
            identity = "|".join("<NULL>" if pd.isna(value) else str(value) for value in key)
            group_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
            records.append({
                "group_id": group_id,
                **dict(zip(group_columns, key)),
                "issue_count": int(len(group)),
                "person_count": int(group["person_id"].dropna().nunique()),
                "sample_issue_id": str(group.iloc[0]["issue_id"]),
            })

    groups = pd.DataFrame(records, columns=output_columns)
    output_dir.mkdir(parents=True, exist_ok=True)
    groups.to_parquet(output_dir / "issue_groups.parquet", index=False, engine="pyarrow")
    groups.to_json(output_dir / "issue_groups.jsonl", orient="records", lines=True, force_ascii=False)
    return groups


def persist_run_outputs(
    engine: Engine,
    run_id: str,
    issues_df: pd.DataFrame,
    groups_df: pd.DataFrame,
    metrics_df: pd.DataFrame,
    rule_summaries: list[dict],
) -> None:
    """Atomically append issue, group, profile and rule rows for one run."""
    # One transaction prevents a partial set of output tables if an insert fails.
    with engine.begin() as connection:
        if not issues_df.empty:
            issue_rows = issues_df.copy()
            issue_rows.insert(0, "run_id", run_id)
            issue_rows.to_sql(
                "issue_detail", connection, schema="analytics", if_exists="append",
                index=False, chunksize=500, method="multi",
            )

        if not groups_df.empty:
            group_rows = groups_df.copy()
            group_rows.insert(0, "run_id", run_id)
            group_rows.to_sql(
                "issue_group", connection, schema="analytics", if_exists="append",
                index=False, chunksize=500, method="multi",
            )

        if not metrics_df.empty:
            metric_rows = metrics_df.copy()
            metric_rows.insert(0, "run_id", run_id)
            metric_rows.to_sql(
                "quality_metric", connection, schema="analytics", if_exists="append",
                index=False, chunksize=500, method="multi",
            )

        if rule_summaries:
            rules_df = pd.DataFrame(rule_summaries)
            rules_df.insert(0, "run_id", run_id)
            rules_df.to_sql(
                "rule_run_summary", connection, schema="analytics", if_exists="append",
                index=False, chunksize=500, method="multi",
            )
