"""Orchestrate the complete SQL + statistical DQ pipeline and persist run history."""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .db import ROOT, get_engine
from .config_validation import validate_configuration
from rules.omop import run_custom_sql
from .phase2_prepare import run_phase2
from ml.phase3_models import run_phase3
from .phase4_5 import group_issues, normalize_issues, persist_run_outputs
from .profiling import collect_data_profile
from .schema_validation import validate_schema
from .settings import DQSettings


def measure_demo_silver(engine, *, report=print, interval_seconds=None):
    """Recompute dashboard metrics for the current Silver demo batch."""
    from .gold import demo_revision, lock_demo_source

    with engine.begin() as conn:
        if not conn.exec_driver_sql("SELECT pg_try_advisory_xact_lock(482622)").scalar_one():
            return None
        lock_demo_source(conn)
        revision = demo_revision(conn)
        if not revision:
            return None
        if interval_seconds is not None and conn.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM analytics.dq_run
                WHERE summary_json::jsonb ->> 'purpose' = 'measurement'
                  AND summary_json::jsonb ->> 'demo_revision' = :revision
                  AND COALESCE(finished_at, started_at) >
                      clock_timestamp() - make_interval(secs => :interval_seconds)
            )
        """), {"revision": revision, "interval_seconds": interval_seconds}).scalar_one():
            return None
        return run_pipeline(engine, report=report, demo_revision=revision, measurement=True)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def run_pipeline(engine: Engine | None = None, *, report=print, demo_revision=None, measurement=False) -> dict:
    """Run all phases, keep immutable run outputs, and update status on failure."""
    database_engine = engine or get_engine()
    run_id = str(uuid.uuid4())
    started_at = datetime.now(timezone.utc)
    output_dir = ROOT / "outputs" / "runs" / run_id
    output_dir.mkdir(parents=True, exist_ok=True)
    run_metadata = {"demo_revision": demo_revision, "purpose": "measurement"} if measurement else {}

    # Create the run record first so a failed validation is still visible in UI.
    with database_engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO analytics.dq_run (run_id, status, started_at, output_path, summary_json)
                VALUES (:run_id, 'RUNNING', :started_at, :output_path, :summary_json)
            """),
            {
                "run_id": run_id, "started_at": started_at, "output_path": str(output_dir),
                "summary_json": json.dumps(run_metadata) if run_metadata else None,
            },
        )

    try:
        pipeline_t0 = time.perf_counter()
        settings = DQSettings.from_env()

        stage_t0 = time.perf_counter()
        report("[1/5] Kiểm tra cấu trúc và thống kê dữ liệu OMOP.")
        schema_report = validate_schema(database_engine)
        _write_json(output_dir / "schema_validation.json", schema_report)
        configuration_report = validate_configuration(database_engine)
        _write_json(output_dir / "configuration_validation.json", configuration_report)

        input_counts, metrics_df = collect_data_profile(database_engine)
        (output_dir / "input_profile").mkdir(parents=True, exist_ok=True)
        metrics_df.to_parquet(output_dir / "input_profile" / "field_completeness.parquet", index=False)
        profile_s = time.perf_counter() - stage_t0

        report(f"[1/5] Hoàn tất · {len(input_counts)} bảng, {sum(input_counts.values()):,} dòng.")

        stage_t0 = time.perf_counter()
        report("[2/5] Phát hiện lỗi bằng luật SQL.")
        sql_issues, rule_summaries = run_custom_sql(database_engine, settings)
        sql_rules_s = time.perf_counter() - stage_t0
        enabled_sql_count = sum(1 for r in rule_summaries if r.get("enabled"))
        report(f"[2/5] Hoàn tất · {enabled_sql_count}/{len(rule_summaries)} luật đã chạy, {len(sql_issues):,} phát hiện.")

        # Phase 3: harmonize measurement units and build patient-year features.
        stage_t0 = time.perf_counter()
        report("[3/5] Chuẩn hóa đơn vị và tạo đặc trưng người-năm.")
        phase2_dir = output_dir / "phase2"
        measurements, features = run_phase2(database_engine, phase2_dir, settings)
        phase2_s = time.perf_counter() - stage_t0
        report(f"[3/5] Hoàn tất · {len(measurements):,} phép đo, {len(features):,} dòng người-năm.")

        # Phase 4: reference-period statistical checks and unsupervised model.
        stage_t0 = time.perf_counter()
        report("[4/5] Chạy IQR, PSI và Isolation Forest.")
        phase3_dir = output_dir / "phase3"
        model_issues, model_summary = run_phase3(
            measurements, features, phase3_dir, settings
        )
        all_issues = sql_issues + model_issues
        phase3_s = time.perf_counter() - stage_t0
        report(
            f"[4/5] Hoàn tất · IQR {model_summary['iqr_issue_count']:,}, "
            f"PSI {model_summary['psi_issue_count']:,}, "
            f"Isolation Forest {model_summary['isolation_forest_issue_count']:,}."
        )

        # Phase 5: normalize individual findings and aggregate issue groups.
        stage_t0 = time.perf_counter()
        report("[5/5] Chuẩn hóa phát hiện, gom nhóm và xuất JSONL.")
        phase4_dir = output_dir / "phase4"
        phase5_dir = output_dir / "phase5"
        issues_df = normalize_issues(all_issues, phase4_dir)
        groups_df = group_issues(issues_df, phase5_dir)

        # Add model status to the rule summary so skipped models are explicit.
        rule_summaries.extend([
            {
                "rule_id": "IQR_ALL_FEATURES", "category": "STATISTICAL",
                "severity": "REVIEW", "enabled": True,
                "issue_count": model_summary["iqr_issue_count"], "duration_ms": 0.0,
            },
            {
                "rule_id": "PSI_ALL_FEATURES", "category": "STATISTICAL",
                "severity": "REVIEW", "enabled": True,
                "issue_count": model_summary["psi_issue_count"], "duration_ms": 0.0,
            },
            {
                "rule_id": "IF_PATIENT_YEAR_FEATURES", "category": "STATISTICAL",
                "severity": "REVIEW", "enabled": True,
                "issue_count": model_summary["isolation_forest_issue_count"], "duration_ms": 0.0,
            },
        ])
        persist_run_outputs(
            database_engine, run_id, issues_df, groups_df, metrics_df, rule_summaries
        )
        persist_s = time.perf_counter() - stage_t0
        total_s = time.perf_counter() - pipeline_t0

        severity_counts = (
            issues_df.groupby("severity").size().to_dict() if not issues_df.empty else {}
        )
        engine_counts = (
            issues_df.groupby("engine").size().to_dict() if not issues_df.empty else {}
        )
        enabled_rules = sorted(
            r["rule_id"]
            for r in rule_summaries
            if r.get("enabled")
            and r["rule_id"] not in {"IQR_ALL_FEATURES", "PSI_ALL_FEATURES", "IF_PATIENT_YEAR_FEATURES"}
        )
        summary = {
            **run_metadata,
            "run_id": run_id,
            "status": "COMPLETED",
            "demo_revision": demo_revision,
            "input_counts": input_counts,
            "configuration": configuration_report,
            "total_issues": int(len(issues_df)),
            "issue_groups": int(len(groups_df)),
            "severity_counts": {str(k): int(v) for k, v in severity_counts.items()},
            "engine_counts": {str(k): int(v) for k, v in engine_counts.items()},
            "model_summary": model_summary,
            "enabled_rules": enabled_rules,
            "stage_durations_s": {
                "profile_s": round(profile_s, 3),
                "sql_rules_s": round(sql_rules_s, 3),
                "phase2_s": round(phase2_s, 3),
                "phase3_s": round(phase3_s, 3),
                "persist_s": round(persist_s, 3),
                "total_s": round(total_s, 3),
            },
            "comparison_windows": {
                "reference": f"{settings.reference_start}..{settings.reference_end}",
                "current": f"{settings.current_start}..{settings.current_end}",
            },
            "started_at": started_at.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        _write_json(output_dir / "pipeline_summary.json", summary)

        with database_engine.begin() as connection:
            connection.execute(
                text("""
                    UPDATE analytics.dq_run
                    SET status = 'COMPLETED', finished_at = NOW(),
                        input_counts_json = :input_counts_json,
                        summary_json = :summary_json
                    WHERE run_id = :run_id
                """),
                {
                    "run_id": run_id,
                    "input_counts_json": json.dumps(input_counts),
                    "summary_json": json.dumps(summary, ensure_ascii=False, default=str),
                },
            )

        report(f"[5/5] Hoàn tất · {len(issues_df):,} phát hiện, {len(groups_df):,} nhóm · Run {run_id}.")
        return summary

    except Exception as exc:
        error_text = f"{type(exc).__name__}: {exc}"
        with database_engine.begin() as connection:
            connection.execute(
                text("""
                    UPDATE analytics.dq_run
                    SET status = 'FAILED', finished_at = NOW(), error_message = :error_message
                    WHERE run_id = :run_id
                """),
                {"run_id": run_id, "error_message": error_text[:8000]},
            )
        _write_json(output_dir / "pipeline_error.json", {
            "run_id": run_id,
            "status": "FAILED",
            "error": error_text,
            "failed_at": datetime.now(timezone.utc).isoformat(),
        })
        raise


def main() -> None:
    """Console entry point."""
    result = run_pipeline()
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
