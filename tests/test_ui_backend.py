"""Unit and PostgreSQL integration tests for ui_backend and rule overrides."""
from __future__ import annotations

import threading, time, unittest
from unittest.mock import MagicMock, patch

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from hf_omop_demo.db import get_engine
from hf_omop_demo.settings import DQSettings
from hf_omop_demo.ui_backend import (
    _JOB_LOCK, _JOB_STATUS, clear_events, ensure_ui_tables, get_effective_rules,
    get_job_status, get_pipeline_overview, get_recent_events, log_event,
    reset_rule_overrides, set_rule_enabled, start_dq_check_async,
)
from rules.omop import _load_rule_catalog, run_custom_sql

_IDLE_JOB = {"state": "idle", "started_at": None, "finished_at": None, "run_id": None, "error": None, "trigger_source": None, "proposal_count": None}


def _pg_available():
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return engine
    except Exception:
        return None


def _wait_job_done(timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while get_job_status()["state"] == "running" and time.time() < deadline:
        time.sleep(0.02)
    return get_job_status()


class UiBackendPureUnitTests(unittest.TestCase):
    """Offline tests that do not require PostgreSQL."""

    def setUp(self):
        with _JOB_LOCK:
            self._saved_job_status = dict(_JOB_STATUS)
            _JOB_STATUS.update(_IDLE_JOB)

    def tearDown(self):
        with _JOB_LOCK:
            _JOB_STATUS.update(self._saved_job_status)

    def test_log_event_swallows_sqlalchemy_error(self):
        broken = MagicMock()
        broken.begin.side_effect = OperationalError("SELECT 1", {}, Exception("down"))
        log_event(broken, "db temporarily down", level="ERROR", source="test")

    def test_background_job_runner_prevents_concurrent_runs_and_records_completion(self):
        gate, started, fake_engine = threading.Event(), threading.Event(), MagicMock()

        def fake_check(engine, run_pipeline_fn, *, report):
            report("[3/5] Chuẩn hóa đơn vị.")
            started.set()
            gate.wait(timeout=5)
            report("[5/5] Hoàn tất · 42 nhóm")
            self.assertEqual(get_job_status()["stage_label"], "Đang tạo đề xuất sửa lỗi...")
            return ({"run_id": "run-test-123", "total_issues": 7}, 3)

        with patch("agent.cdm_stub.run_demo_check", side_effect=fake_check), patch("hf_omop_demo.ui_backend.log_event") as mock_log:
            self.assertTrue(start_dq_check_async(fake_engine, trigger_source="unit_test"))
            self.assertTrue(started.wait(timeout=3))
            self.assertFalse(start_dq_check_async(fake_engine, trigger_source="unit_test"))
            running = get_job_status()
            self.assertEqual((running["state"], running["trigger_source"]), ("running", "unit_test"))
            self.assertEqual((running["stage_index"], running["stage_total"], running["stage_label"]), (3, 6, "Chuẩn hóa đơn vị."))
            gate.set()
            final = _wait_job_done()
            self.assertEqual((final["state"], final["run_id"], final["proposal_count"]), ("completed", "run-test-123", 3))
            self.assertEqual(final["stage_index"], 6)
            self.assertIsNone(final["error"])
            self.assertIsNotNone(final["finished_at"])
            self.assertGreaterEqual(mock_log.call_count, 3)

    def test_background_job_runner_records_failure(self):
        def failing_check(engine, run_pipeline_fn, *, report):
            raise RuntimeError("boom")

        with patch("agent.cdm_stub.run_demo_check", side_effect=failing_check), patch("hf_omop_demo.ui_backend.log_event"):
            self.assertTrue(start_dq_check_async(MagicMock(), trigger_source="unit_test"))
            status = _wait_job_done()
            self.assertEqual(status["state"], "failed")
            self.assertIn("boom", status["error"] or "")

    def test_run_custom_sql_respects_overrides_and_keeps_all_33_summaries(self):
        all_ids = _load_rule_catalog()["rule_id"].tolist()
        self.assertEqual(len(all_ids), 33)
        keep_rule = all_ids[0]
        overrides = {rid: False for rid in all_ids if rid != keep_rule}
        empty_df = pd.DataFrame(columns=["table_name", "record_id", "person_id", "event_timestamp", "evidence_json"])
        with patch("rules.omop._load_rule_overrides", return_value=overrides), patch("rules.omop.pd.read_sql_query", return_value=empty_df) as mock_read:
            issues, summaries = run_custom_sql(MagicMock(), DQSettings.from_env())
        self.assertEqual((issues, len(summaries), mock_read.call_count), ([], 33, 1))
        enabled, disabled = [s for s in summaries if s["enabled"]], [s for s in summaries if not s["enabled"]]
        self.assertEqual([s["rule_id"] for s in enabled], [keep_rule])
        self.assertEqual(len(disabled), 32)
        self.assertTrue(all(s["issue_count"] == 0 and s["duration_ms"] == 0.0 for s in disabled))

    def test_run_custom_sql_raises_when_all_rules_disabled(self):
        overrides = {rid: False for rid in _load_rule_catalog()["rule_id"].tolist()}
        with patch("rules.omop._load_rule_overrides", return_value=overrides):
            with self.assertRaises(ValueError):
                run_custom_sql(MagicMock(), DQSettings.from_env())


class UiBackendPostgresTests(unittest.TestCase):
    """Integration tests against the local PostgreSQL instance (non-destructive)."""

    @classmethod
    def setUpClass(cls):
        cls.engine = _pg_available()
        if cls.engine is None:
            raise unittest.SkipTest("PostgreSQL is not reachable")

    def _snapshot(self, table: str) -> list[dict]:
        with self.engine.connect() as conn:
            if not conn.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": table}).scalar_one():
                return []
            return [dict(r) for r in conn.execute(text(f"SELECT * FROM {table}")).mappings().all()]

    def _restore(self, table: str, cols: tuple[str, ...], saved: list[dict]) -> None:
        with self.engine.begin() as conn:
            conn.execute(text(f"DELETE FROM {table}"))
            if saved:
                sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(f':{c}' for c in cols)})"
                conn.execute(text(sql), [{c: r[c] for c in cols} for r in saved])

    def test_ensure_tables_and_event_log_lifecycle(self):
        ensure_ui_tables(self.engine)
        ensure_ui_tables(self.engine)
        saved = self._snapshot("analytics.event_log")
        try:
            clear_events(self.engine)
            empty_df = get_recent_events(self.engine)
            self.assertTrue(empty_df.empty)
            self.assertEqual(list(empty_df.columns), ["id", "ts", "level", "source", "run_id", "message"])
            log_event(self.engine, "first info", level="info", source="test_suite")
            log_event(self.engine, "second warn", level="WARNING", source="test_suite")
            log_event(self.engine, "third error", level="ERROR", source="test_suite", run_id="r-1")
            ev = get_recent_events(self.engine, limit=10)
            self.assertEqual((len(ev), ev.iloc[0]["run_id"]), (3, "r-1"))
            self.assertEqual(ev["message"].tolist(), ["third error", "second warn", "first info"])
            self.assertEqual(ev["level"].tolist(), ["ERROR", "WARN", "INFO"])
            warn_only = get_recent_events(self.engine, limit=10, levels=["WARN"])
            self.assertEqual((len(warn_only), warn_only.iloc[0]["message"]), (1, "second warn"))
            self.assertTrue(get_recent_events(self.engine, limit=10, levels=[]).empty)
        finally:
            self._restore("analytics.event_log", ("ts", "level", "source", "run_id", "message"), saved)

    def test_rule_override_lifecycle_and_last_rule_guard(self):
        ensure_ui_tables(self.engine)
        saved_ov, saved_ev = self._snapshot("analytics.rule_override"), self._snapshot("analytics.event_log")
        try:
            reset_rule_overrides(self.engine)
            rules_df = get_effective_rules(self.engine)
            self.assertEqual(len(rules_df), 33)
            self.assertEqual(list(rules_df.columns), ["rule_id", "sql_file", "category", "severity", "scope", "description", "default_enabled", "enabled", "overridden"])
            self.assertTrue(rules_df["enabled"].all() and not rules_df["overridden"].any())
            with self.assertRaises(ValueError):
                set_rule_enabled(self.engine, "NON_EXISTENT_RULE", False)
            first_rule = rules_df.iloc[0]["rule_id"]
            set_rule_enabled(self.engine, first_rule, False)
            upd = get_effective_rules(self.engine).set_index("rule_id")
            self.assertEqual((bool(upd.loc[first_rule, "enabled"]), bool(upd.loc[first_rule, "overridden"])), (False, True))
            set_rule_enabled(self.engine, first_rule, True)
            re_en = get_effective_rules(self.engine).set_index("rule_id")
            self.assertEqual((bool(re_en.loc[first_rule, "enabled"]), bool(re_en.loc[first_rule, "overridden"])), (True, False))
            all_ids = rules_df["rule_id"].tolist()
            for rid in all_ids[:-1]:
                set_rule_enabled(self.engine, rid, False)
            with self.assertRaisesRegex(ValueError, "Phải bật ít nhất 1 luật SQL."):
                set_rule_enabled(self.engine, all_ids[-1], False)
            reset_rule_overrides(self.engine)
            reset_df = get_effective_rules(self.engine)
            self.assertTrue(reset_df["enabled"].all() and not reset_df["overridden"].any())
        finally:
            self._restore("analytics.rule_override", ("rule_id", "enabled", "updated_at"), saved_ov)
            self._restore("analytics.event_log", ("ts", "level", "source", "run_id", "message"), saved_ev)

    def test_get_pipeline_overview_keys_and_types(self):
        ov = get_pipeline_overview(self.engine, threshold=90)
        self.assertEqual(set(ov.keys()), {
            "initialized", "demo_revision", "source_upload", "bronze_rows", "cdm_counts",
            "cdm_total_rows", "latest_harmonization", "runs", "latest_run", "dq_trend",
            "proposal_counts", "gold_gate", "gold_releases", "rules_changed_since_run",
            "has_post_dq_changes", "pending_bronze_harmonization", "job_status",
        })
        self.assertIsInstance(ov["initialized"], bool)
        self.assertIsInstance(ov["bronze_rows"], int)
        self.assertEqual(set(ov["cdm_counts"].keys()), {"person", "condition_occurrence", "measurement", "drug_exposure"})
        self.assertIsInstance(ov["cdm_total_rows"], int)
        self.assertIsInstance(ov["runs"], pd.DataFrame)
        self.assertEqual(list(ov["dq_trend"].columns), ["run_id", "short_id", "started_at", "duration_s", "total_issues", "open_issues", "clean_people", "total_people", "dq_score_pct"])
        self.assertEqual(set(ov["proposal_counts"].keys()), {"total", "pending", "approved", "rejected", "accepted_risk"})
        self.assertIsInstance(ov["gold_releases"], pd.DataFrame)
        self.assertIsInstance(ov["rules_changed_since_run"], bool)
        self.assertIsInstance(ov["has_post_dq_changes"], bool)
        self.assertIsInstance(ov["pending_bronze_harmonization"], bool)
        self.assertIsInstance(ov["job_status"], dict)


if __name__ == "__main__":
    unittest.main()
