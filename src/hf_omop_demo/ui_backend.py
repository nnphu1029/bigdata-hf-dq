"""Streamlit-supporting backend services: event logging, rule overrides, job runner, and overview."""
from __future__ import annotations

import json, logging, re, threading, time
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from .db import SOURCE_ROOT
from .gold import assess as assess_gold, demo_revision as get_demo_revision

logger = logging.getLogger(__name__)
_CDM_TABLES = ("person", "condition_occurrence", "measurement", "drug_exposure")
_MODEL_RULE_IDS = frozenset({"IQR_ALL_FEATURES", "PSI_ALL_FEATURES", "IF_PATIENT_YEAR_FEATURES"})
_EVENT_COLS = ["id", "ts", "level", "source", "run_id", "message"]
_RULE_COLS = ["rule_id", "sql_file", "category", "severity", "scope", "description", "default_enabled", "enabled", "overridden"]
_RUN_COLS = ["run_id", "status", "started_at", "finished_at", "input_counts_json", "summary_json", "output_path", "error_message"]
_TREND_COLS = ["run_id", "short_id", "started_at", "duration_s", "total_issues", "open_issues", "clean_people", "total_people", "dq_score_pct"]
_GOLD_COLS = ["run_id", "released_at", "threshold", "person_count"]
_OVERVIEW_TABLES = (
    "analytics.dq_run", "analytics.source_upload", "analytics.harmonization_run", "analytics.issue_detail",
    "analytics.cdm_proposal", "analytics.cdm_correction", "analytics.rule_run_summary", "analytics.rule_override", "bronze.raw_source",
    *(f"cdm.{t}" for t in _CDM_TABLES), "gold.omop_release",
)
_SECRET_QUERY_RE = re.compile(r"([?&](?:key|api_key|token)=)[^&\s'\"]+", re.IGNORECASE)
_UI_DDL = (
    "CREATE SCHEMA IF NOT EXISTS analytics;"
    "CREATE TABLE IF NOT EXISTS analytics.event_log (id BIGSERIAL PRIMARY KEY, ts TIMESTAMPTZ NOT NULL DEFAULT NOW(), level VARCHAR(16) NOT NULL DEFAULT 'INFO', source VARCHAR(40) NOT NULL DEFAULT 'ui', run_id VARCHAR(36), message TEXT NOT NULL);"
    "CREATE INDEX IF NOT EXISTS ix_event_log_ts ON analytics.event_log (ts DESC, id DESC);"
    "CREATE TABLE IF NOT EXISTS analytics.rule_override (rule_id VARCHAR(100) PRIMARY KEY, enabled BOOLEAN NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW());"
)
_JOB_LOCK = threading.Lock()
_JOB_STATUS: dict[str, Any] = {"state": "idle", "started_at": None, "finished_at": None, "run_id": None, "error": None, "trigger_source": None, "proposal_count": None,
                              "stage_index": 0, "stage_total": 6, "stage_label": ""}


def _tables_exist(conn: Connection, *names: str) -> dict[str, bool]:
    rows = conn.execute(text("SELECT name, to_regclass(name) IS NOT NULL AS ok FROM unnest(CAST(:n AS text[])) AS t(name)"), {"n": list(names)}).mappings()
    return {str(r["name"]): bool(r["ok"]) for r in rows}


def _safe_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        return parsed if isinstance(parsed := (json.loads(raw) if raw else {}), dict) else {}
    except (TypeError, ValueError):
        return {}


def _norm_level(level: str | None) -> str:
    val = str(level or "INFO").strip().upper()
    return "WARN" if val == "WARNING" else (val if val in {"INFO", "WARN", "ERROR"} else "INFO")


def _read_df(conn: Connection, sql: str, cols: list[str], params: dict[str, Any] | None = None) -> pd.DataFrame:
    df = pd.read_sql_query(text(sql), conn, params=params)
    return pd.DataFrame(columns=cols) if df.empty else df[cols]


def _effective_rules_conn(conn: Connection, has_override: bool | None = None) -> pd.DataFrame:
    df = pd.read_csv(SOURCE_ROOT / "rules" / "rule_catalog.csv", dtype=str, keep_default_na=False)
    exists = _tables_exist(conn, "analytics.rule_override")["analytics.rule_override"] if has_override is None else has_override
    ov = {str(r["rule_id"]): bool(r["enabled"]) for r in conn.execute(text("SELECT rule_id, enabled FROM analytics.rule_override")).mappings()} if exists else {}
    df["severity"], df["scope"] = df["severity"].str.upper(), df["scope"].str.upper()
    df["default_enabled"] = df["enabled"].str.strip().str.lower().isin({"true", "1", "yes", "y"})
    df["enabled"] = [ov.get(rid, d) for rid, d in zip(df["rule_id"], df["default_enabled"])]
    df["overridden"] = df["enabled"] != df["default_enabled"]
    return df[_RULE_COLS]


def ensure_ui_tables(engine: Engine) -> None:
    """Idempotently ensure analytics schema and UI-supporting tables exist."""
    with engine.begin() as conn:
        conn.exec_driver_sql(_UI_DDL)


def log_event(engine: Engine, message: str, *, level: str = "INFO", source: str = "ui", run_id: str | None = None) -> None:
    """Record an operational event and keep at most the 1,000 newest entries."""
    safe_msg = _SECRET_QUERY_RE.sub(r"\1***", str(message))
    params = {"level": _norm_level(level), "source": str(source or "ui")[:40], "run_id": str(run_id)[:36] if run_id else None, "message": safe_msg}
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(_UI_DDL)
            conn.execute(text("INSERT INTO analytics.event_log (level, source, run_id, message) VALUES (:level, :source, :run_id, :message)"), params)
            conn.execute(text("DELETE FROM analytics.event_log WHERE id NOT IN (SELECT id FROM analytics.event_log ORDER BY id DESC LIMIT 1000)"))
    except SQLAlchemyError as exc:
        logger.warning("Failed to persist analytics.event_log entry: %s", exc)


def get_recent_events(engine: Engine, *, limit: int = 200, levels: list[str] | None = None) -> pd.DataFrame:
    """Return recent UI/pipeline events ordered newest first."""
    if levels is not None and not levels:
        return pd.DataFrame(columns=_EVENT_COLS)
    with engine.connect() as conn:
        if not _tables_exist(conn, "analytics.event_log")["analytics.event_log"]:
            return pd.DataFrame(columns=_EVENT_COLS)
        where = "WHERE level = ANY(:levels)" if levels is not None else ""
        params: dict[str, Any] = {"limit": max(1, int(limit))}
        if levels is not None:
            params["levels"] = sorted({_norm_level(lvl) for lvl in levels})
        return _read_df(conn, f"SELECT id, ts, level, source, run_id, message FROM analytics.event_log {where} ORDER BY id DESC LIMIT :limit", _EVENT_COLS, params)


def clear_events(engine: Engine) -> None:
    """Delete all rows in analytics.event_log."""
    with engine.begin() as conn:
        if _tables_exist(conn, "analytics.event_log")["analytics.event_log"]:
            conn.execute(text("DELETE FROM analytics.event_log"))


def get_effective_rules(engine: Engine) -> pd.DataFrame:
    """Merge rules/rule_catalog.csv with analytics.rule_override."""
    with engine.connect() as conn:
        return _effective_rules_conn(conn)


def set_rule_enabled(engine: Engine, rule_id: str, enabled: bool) -> None:
    """Enable or disable a SQL rule via analytics.rule_override."""
    eff = get_effective_rules(engine)
    matches = eff.loc[eff["rule_id"] == rule_id]
    if matches.empty:
        raise ValueError(f"Unknown rule_id: {rule_id}")
    target, default_en = bool(enabled), bool(matches.iloc[0]["default_enabled"])
    if not target and eff.loc[(eff["rule_id"] != rule_id) & eff["enabled"]].empty:
        raise ValueError("Phải bật ít nhất 1 luật SQL.")
    with engine.begin() as conn:
        conn.exec_driver_sql(_UI_DDL)
        if target == default_en:
            conn.execute(text("DELETE FROM analytics.rule_override WHERE rule_id = :rid"), {"rid": rule_id})
        else:
            conn.execute(text("INSERT INTO analytics.rule_override (rule_id, enabled, updated_at) VALUES (:rid, :en, NOW()) ON CONFLICT (rule_id) DO UPDATE SET enabled = EXCLUDED.enabled, updated_at = NOW()"), {"rid": rule_id, "en": target})
    log_event(engine, f"Đã {'bật' if target else 'tắt'} luật SQL {rule_id}.", level="INFO" if target else "WARN", source="rules")


def reset_rule_overrides(engine: Engine) -> None:
    """Restore all SQL rules to their catalog defaults."""
    with engine.begin() as conn:
        conn.exec_driver_sql(_UI_DDL)
        conn.execute(text("DELETE FROM analytics.rule_override"))
    log_event(engine, "Đã khôi phục cấu hình mặc định cho tất cả luật SQL.", level="INFO", source="rules")


def get_job_status() -> dict[str, Any]:
    """Return a shallow copy of the current background DQ job status."""
    with _JOB_LOCK:
        return dict(_JOB_STATUS)


def start_dq_check_async(engine: Engine, *, trigger_source: str = "ui") -> bool:
    """Start a background DQ check if one is not already running."""
    with _JOB_LOCK:
        if _JOB_STATUS["state"] == "running":
            return False
        _JOB_STATUS.update(state="running", started_at=time.time(), finished_at=None, run_id=None, error=None, trigger_source=trigger_source, proposal_count=None,
                           stage_index=0, stage_total=6, stage_label="Đang chuẩn bị kiểm tra...")

    def _set(**kw: Any) -> None:
        with _JOB_LOCK:
            _JOB_STATUS.update(kw)

    def _report(message: str) -> None:
        if match := re.match(r"\[([1-5])/5\]\s*(.*)", str(message)):
            index, label = int(match[1]), match[2]
            if index == 5 and label.startswith("Hoàn tất"):
                index, label = 6, "Đang tạo đề xuất sửa lỗi..."
            _set(stage_index=index, stage_label=label)
        log_event(engine, str(message), level="INFO", source="dq_pipeline")

    def _worker() -> None:
        from agent.cdm_stub import run_demo_check
        from .pipeline import run_pipeline

        log_event(engine, f"Bắt đầu chạy kiểm tra chất lượng dữ liệu (nguồn: {trigger_source}).", level="INFO", source=trigger_source)
        try:
            outcome = run_demo_check(engine, run_pipeline, report=_report)
            if outcome is None:
                err = "Đang có tiến trình kiểm tra khác giữ khóa trên cơ sở dữ liệu."
                log_event(engine, err, level="WARN", source="dq_pipeline")
                _set(state="failed", finished_at=time.time(), error=err)
                return
            result, prop_cnt = outcome
            run_id, issues, props = result.get("run_id"), int(result.get("total_issues", 0)), int(prop_cnt)
            log_event(engine, f"Hoàn tất kiểm tra chất lượng · Run {run_id} · {issues:,} phát hiện · {props:,} đề xuất.", level="INFO", source="dq_pipeline", run_id=run_id)
            _set(state="completed", stage_label="Hoàn tất", finished_at=time.time(), run_id=run_id, error=None, proposal_count=props)
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            log_event(engine, f"Kiểm tra chất lượng dữ liệu thất bại: {err}", level="ERROR", source="dq_pipeline")
            _set(state="failed", finished_at=time.time(), error=err)

    threading.Thread(target=_worker, name="dq-check-worker", daemon=True).start()
    return True


def _build_dq_trend(completed: pd.DataFrame, affected: dict[str, int], cdm_person: int) -> pd.DataFrame:
    rows = []
    for r in completed.iloc[::-1].to_dict(orient="records"):
        rid, s, ic = str(r["run_id"]), _safe_json(r.get("summary_json")), _safe_json(r.get("input_counts_json"))
        st, fn, dur = r.get("started_at"), r.get("finished_at"), 0.0
        if pd.notna(st) and pd.notna(fn):
            dur = round(max(0.0, (fn - st).total_seconds()), 3) if hasattr(fn - st, "total_seconds") else 0.0
        elif isinstance(s.get("stage_durations_s"), dict):
            dur = float(s["stage_durations_s"].get("total_s", 0.0))
        tot_iss, sev = int(s.get("total_issues", 0) or 0), s.get("severity_counts")
        open_iss = sum(int(c) for k, c in sev.items() if str(k).upper() != "INFO") if isinstance(sev, dict) and sev else tot_iss
        tot_ppl = int(ic.get("person", cdm_person) or 0)
        clean_ppl = max(0, tot_ppl - affected.get(rid, 0))
        rows.append({"run_id": rid, "short_id": rid[:8], "started_at": st, "duration_s": dur, "total_issues": tot_iss, "open_issues": open_iss, "clean_people": clean_ppl, "total_people": tot_ppl, "dq_score_pct": round(100.0 * clean_ppl / tot_ppl, 2) if tot_ppl > 0 else 0.0})
    return pd.DataFrame(rows, columns=_TREND_COLS)


def get_pipeline_overview(engine: Engine, *, threshold: int = 90) -> dict[str, Any]:
    """Inspect database state on a single connection and return a cohesive UI overview."""
    job = get_job_status()
    cdm_counts, bronze_rows, rules_changed, has_post_dq_changes = {t: 0 for t in _CDM_TABLES}, 0, False, False
    pending_bronze_harmonization = False
    source_upload = latest_harmonization = latest_run = gold_gate = None
    runs, dq_trend, gold_releases = pd.DataFrame(columns=_RUN_COLS), pd.DataFrame(columns=_TREND_COLS), pd.DataFrame(columns=_GOLD_COLS)
    proposal_counts = {"total": 0, "pending": 0, "approved": 0, "rejected": 0, "accepted_risk": 0}
    with engine.connect() as conn:
        ex = _tables_exist(conn, *_OVERVIEW_TABLES)
        initialized, revision = ex["analytics.dq_run"], get_demo_revision(conn)
        eff = _effective_rules_conn(conn, has_override=ex["analytics.rule_override"])
        current_enabled = sorted(eff.loc[eff["enabled"], "rule_id"].tolist())
        targets = [(k, tbl) for k, tbl in [("bronze", "bronze.raw_source"), *((t, f"cdm.{t}") for t in _CDM_TABLES)] if ex[tbl]]
        if targets:
            counts = {str(r["k"]): int(r["n"]) for r in conn.execute(text(" UNION ALL ".join(f"SELECT '{k}' AS k, COUNT(*) AS n FROM {tbl}" for k, tbl in targets))).mappings()}
            bronze_rows, cdm_counts = counts.get("bronze", 0), {t: counts.get(t, 0) for t in _CDM_TABLES}
        if ex["analytics.source_upload"] and (up := conn.execute(text("SELECT source_name, row_count, column_count, uploaded_at FROM analytics.source_upload ORDER BY uploaded_at DESC LIMIT 1")).mappings().first()):
            source_upload = {"source_name": up["source_name"], "row_count": int(up["row_count"]), "column_count": int(up["column_count"]), "uploaded_at": up["uploaded_at"]}
        if ex["analytics.harmonization_run"] and (hm := conn.execute(text("SELECT harmonization_id, source_name, source_table, mode, system1_backend, system2_backend, reviewer, metrics_json, cdm_counts_json, status, created_at FROM analytics.harmonization_run ORDER BY created_at DESC LIMIT 1")).mappings().first()):
            latest_harmonization = {**{k: v for k, v in hm.items() if k not in {"metrics_json", "cdm_counts_json"}}, "metrics": _safe_json(hm["metrics_json"]), "cdm_counts": _safe_json(hm["cdm_counts_json"])}
        if source_upload is not None:
            if latest_harmonization is None:
                pending_bronze_harmonization = True
            else:
                up_at, hm_at = source_upload.get("uploaded_at"), latest_harmonization.get("created_at")
                if (up_at is not None and hm_at is not None and up_at > hm_at) or (
                    str(source_upload.get("source_name") or "") != str(latest_harmonization.get("source_name") or "")
                ):
                    pending_bronze_harmonization = True
        if initialized:
            runs = _read_df(
                conn,
                "SELECT run_id, status, started_at, finished_at, input_counts_json, summary_json, output_path, error_message FROM analytics.dq_run WHERE (summary_json IS NULL OR summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement') AND (CAST(:rev AS text) IS NULL OR summary_json::jsonb ->> 'demo_revision' = :rev OR status = 'RUNNING') ORDER BY started_at DESC, run_id DESC LIMIT 50",
                _RUN_COLS, {"rev": revision or None},
            )
            if not runs.empty:
                latest_run = {**runs.iloc[0].to_dict(), "summary": _safe_json(runs.iloc[0].get("summary_json")), "input_counts": _safe_json(runs.iloc[0].get("input_counts_json"))}
            completed = runs.loc[runs["status"] == "COMPLETED"]
            if not completed.empty:
                c_ids = [str(r) for r in completed["run_id"].tolist()]
                affected = {str(r["run_id"]): int(r["n"]) for r in conn.execute(text("SELECT i.run_id, COUNT(DISTINCT i.person_id) AS n FROM analytics.issue_detail i JOIN cdm.person p ON p.person_id = i.person_id WHERE i.run_id = ANY(:ids) AND i.severity <> 'INFO' GROUP BY i.run_id"), {"ids": c_ids}).mappings()} if ex["analytics.issue_detail"] and ex["cdm.person"] else {}
                dq_trend = _build_dq_trend(completed, affected, cdm_counts["person"])
                latest_cid, latest_csum = c_ids[0], _safe_json(completed.iloc[0].get("summary_json"))
                if ex["analytics.cdm_proposal"]:
                    for pr in conn.execute(text("SELECT status, COUNT(*) AS cnt FROM analytics.cdm_proposal WHERE run_id = :rid GROUP BY status"), {"rid": latest_cid}).mappings():
                        if (k := str(pr["status"]).lower()) in proposal_counts:
                            proposal_counts[k] = int(pr["cnt"])
                    proposal_counts["total"] = proposal_counts["pending"] + proposal_counts["approved"] + proposal_counts["rejected"] + proposal_counts["accepted_risk"]
                latest_finished_at = completed.iloc[0].get("finished_at")
                if ex["analytics.cdm_correction"] and pd.notna(latest_finished_at):
                    has_post_dq_changes = bool(conn.execute(text("""
                        SELECT EXISTS (
                            SELECT 1 FROM analytics.cdm_correction c
                            WHERE c.applied_at >= :checked_at
                               OR (c.rolled_back_at IS NOT NULL AND c.rolled_back_at >= :checked_at)
                        )
                    """), {"checked_at": latest_finished_at}).scalar_one())
                run_rules = sorted(str(r) for r in latest_csum["enabled_rules"]) if isinstance(latest_csum.get("enabled_rules"), list) else (
                    sorted(str(r) for r in conn.execute(text("SELECT rule_id FROM analytics.rule_run_summary WHERE run_id = :rid AND enabled = TRUE ORDER BY rule_id"), {"rid": latest_cid}).scalars().all() if str(r) not in _MODEL_RULE_IDS)
                    if ex["analytics.rule_run_summary"] else None
                )
                rules_changed = run_rules is not None and current_enabled != run_rules
            if ex["cdm.person"]:
                gold_gate = assess_gold(conn, threshold)
        if ex["gold.omop_release"]:
            gold_releases = _read_df(conn, "SELECT run_id, released_at, threshold, person_count FROM gold.omop_release ORDER BY released_at DESC", _GOLD_COLS)
    return {
        "initialized": initialized, "demo_revision": revision, "source_upload": source_upload, "bronze_rows": bronze_rows,
        "cdm_counts": cdm_counts, "cdm_total_rows": sum(cdm_counts.values()), "latest_harmonization": latest_harmonization,
        "runs": runs, "latest_run": latest_run, "dq_trend": dq_trend, "proposal_counts": proposal_counts,
        "gold_gate": gold_gate, "gold_releases": gold_releases, "rules_changed_since_run": rules_changed, "has_post_dq_changes": has_post_dq_changes, "pending_bronze_harmonization": pending_bronze_harmonization, "job_status": job,
    }
