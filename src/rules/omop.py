"""Run the reviewed SQL rule catalog against the four selected OMOP tables.

Each SQL file returns the same five-column result contract.  Keeping queries
in separate files makes rule logic reviewable, testable and version-controlled.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from hf_omop_demo.db import SOURCE_ROOT
from hf_omop_demo.settings import DQSettings


REQUIRED_RESULT_COLUMNS = {
    "table_name", "record_id", "person_id", "event_timestamp", "evidence_json"
}


def _json_safe(value):
    """Convert SQL/NumPy/Pandas scalars to finite JSON-safe primitives."""
    if value is None:
        return None
    # Convert NumPy scalar wrappers first, then test the resulting Python value.
    if hasattr(value, "item"):
        try:
            value = value.item()
        except Exception:
            pass
    if isinstance(value, float) and not math.isfinite(value):
        # Keep the problematic numeric visible without emitting invalid JSON.
        return repr(value)
    if pd.isna(value):
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _load_rule_catalog() -> pd.DataFrame:
    """Read the human-maintained rule catalog; reject unsafe path entries."""
    catalog_path = SOURCE_ROOT / "rules" / "rule_catalog.csv"
    catalog = pd.read_csv(catalog_path, dtype=str, keep_default_na=False)
    required = {"rule_id", "sql_file", "category", "severity", "scope", "description", "enabled"}
    missing = required - set(catalog.columns)
    if missing:
        raise ValueError(f"Rule catalog is missing columns: {sorted(missing)}")
    if catalog["rule_id"].duplicated().any():
        raise ValueError("rule_catalog.csv contains duplicate rule_id values")
    allowed_severities = {"ERROR", "WARNING", "REVIEW", "INFO"}
    invalid_severities = sorted(set(catalog["severity"].str.upper()) - allowed_severities)
    if invalid_severities:
        raise ValueError(f"Unsupported severities in rule_catalog.csv: {invalid_severities}")
    valid_boolean_values = {"true", "false", "1", "0", "yes", "no", "y", "n"}
    invalid_enabled = sorted({
        value.strip().lower() for value in catalog["enabled"]
        if value.strip().lower() not in valid_boolean_values
    })
    if invalid_enabled:
        raise ValueError(f"Invalid enabled values in rule_catalog.csv: {invalid_enabled}")
    for filename in catalog["sql_file"]:
        # Only a basename within src/rules/sql/ can be executed from the catalog.
        if Path(filename).name != filename or not filename.endswith(".sql"):
            raise ValueError(f"Unsafe SQL file name in rule catalog: {filename}")
    registered_files = set(catalog["sql_file"])
    actual_files = {path.name for path in (SOURCE_ROOT / "rules" / "sql").glob("*.sql")}
    if registered_files != actual_files:
        raise ValueError(
            "Rule catalog and SQL directory differ: "
            f"unregistered={sorted(actual_files - registered_files)}, "
            f"missing={sorted(registered_files - actual_files)}"
        )
    if not catalog["enabled"].str.strip().str.lower().isin({"true", "1", "yes", "y"}).any():
        raise ValueError("At least one SQL rule must be enabled")
    return catalog


def _load_rule_overrides(engine: Engine) -> dict[str, bool]:
    """Read per-rule enabled overrides from PostgreSQL if the override table exists."""
    with engine.connect() as connection:
        has_table = connection.execute(
            text("SELECT to_regclass('analytics.rule_override') IS NOT NULL")
        ).scalar_one()
        if not has_table:
            return {}
        rows = connection.execute(
            text("SELECT rule_id, enabled FROM analytics.rule_override")
        ).mappings().all()
        return {str(row["rule_id"]): bool(row["enabled"]) for row in rows}


def run_custom_sql(
    engine: Engine, settings: DQSettings
) -> tuple[list[dict], list[dict]]:
    """Execute every enabled rule and return record issues plus run metrics."""
    catalog = _load_rule_catalog()
    overrides = _load_rule_overrides(engine)
    rule_issues: list[dict] = []
    rule_summaries: list[dict] = []

    effective_rules: list[tuple[dict, bool]] = []
    for rule in catalog.to_dict(orient="records"):
        default_enabled = rule["enabled"].strip().lower() in {"true", "1", "yes", "y"}
        enabled = overrides.get(rule["rule_id"], default_enabled)
        effective_rules.append((rule, enabled))

    if not any(enabled for _, enabled in effective_rules):
        raise ValueError("At least one SQL rule must be enabled")

    for rule, enabled in effective_rules:
        if not enabled:
            rule_summaries.append({
                "rule_id": rule["rule_id"],
                "category": rule["category"],
                "severity": rule["severity"].upper(),
                "enabled": False,
                "issue_count": 0,
                "duration_ms": 0.0,
            })
            continue

        sql_path = SOURCE_ROOT / "rules" / "sql" / rule["sql_file"]
        if not sql_path.is_file():
            raise FileNotFoundError(f"SQL rule file not found: {sql_path}")

        sql_query = sql_path.read_text(encoding="utf-8")
        started = time.perf_counter()
        query_parameters = (
            {"minimum_birth_year": settings.minimum_birth_year}
            if rule["rule_id"] == "PERSON_BIRTH_YEAR_RANGE"
            else {}
        )
        with engine.connect() as connection:
            result_df = pd.read_sql_query(
                text(sql_query), connection, params=query_parameters
            )
        duration_ms = (time.perf_counter() - started) * 1000.0

        missing_columns = REQUIRED_RESULT_COLUMNS - set(result_df.columns)
        if missing_columns:
            raise ValueError(
                f"Rule {rule['rule_id']} did not return required columns: "
                f"{sorted(missing_columns)}"
            )

        # Reject malformed outputs instead of allowing untraceable findings
        # or accidental references to tables outside the module's contract.
        if not result_df.empty:
            if result_df["table_name"].isna().any() or result_df["record_id"].isna().any():
                raise ValueError(f"Rule {rule['rule_id']} returned a null table_name or record_id")
            allowed_tables = {"PERSON", "CONDITION_OCCURRENCE", "MEASUREMENT", "DRUG_EXPOSURE"}
            found_tables = set(result_df["table_name"].astype(str).str.upper())
            if not found_tables.issubset(allowed_tables):
                raise ValueError(
                    f"Rule {rule['rule_id']} returned out-of-scope tables: "
                    f"{sorted(found_tables - allowed_tables)}"
                )

        for row in result_df.to_dict(orient="records"):
            evidence = row.get("evidence_json")
            if isinstance(evidence, str):
                try:
                    evidence = json.loads(evidence)
                except json.JSONDecodeError:
                    evidence = {"raw_evidence": evidence}
            if evidence is None:
                evidence = {}

            rule_issues.append({
                "engine": "CUSTOM_SQL",
                "rule_id": rule["rule_id"],
                "category": rule["category"],
                "issue_type": rule["rule_id"],
                "severity": rule["severity"].upper(),
                "scope": rule["scope"].upper(),
                "table_name": row.get("table_name"),
                "record_id": _json_safe(row.get("record_id")),
                "person_id": _json_safe(row.get("person_id")),
                "event_timestamp": _json_safe(row.get("event_timestamp")),
                "evidence": evidence,
            })

        rule_summaries.append({
            "rule_id": rule["rule_id"],
            "category": rule["category"],
            "severity": rule["severity"].upper(),
            "enabled": True,
            "issue_count": int(len(result_df)),
            "duration_ms": round(duration_ms, 3),
        })

    return rule_issues, rule_summaries
