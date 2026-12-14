"""Tests for the correction agent: offline unit tests + PostgreSQL integration (skipped without a seeded DB)."""
from __future__ import annotations

import unittest

from sqlalchemy import text

from agent.correction.llm import validate_llm_ops
from agent.correction.models import FixOp, Proposal
from agent.correction.preview import before_after_frame, render_sql_preview
from hf_omop_demo.db import get_engine


class FixOpTests(unittest.TestCase):
    def test_rejects_non_whitelisted_targets(self):
        for bad in (FixOp("update", "person", 1, "person_id", "1", "2"),            # primary key
                    FixOp("update", "measurement", 1, "person_id", "1", "2"),       # reference column
                    FixOp("update", "measurement", 1, "no_such_col", "1", "2"),
                    FixOp("update", "users; DROP TABLE x", 1, "a", "1", "2"),
                    FixOp("truncate", "person", 1)):
            with self.assertRaises(ValueError):
                bad.validate()

    def test_from_dict_roundtrip_and_fingerprint(self):
        op = FixOp("update", "measurement", 5, "range_low", "80", "20")
        p = Proposal("g", "R", "measurement", "rec", ops=[op])
        self.assertEqual(FixOp.from_dict(__import__("json").loads(p.ops_json())[0]), op)
        self.assertEqual(p.fingerprint(), Proposal("g2", "R2", "measurement", "x", ops=[op]).fingerprint())


class PreviewTests(unittest.TestCase):
    def test_sql_preview_is_guarded_and_escapes_quotes(self):
        sql = render_sql_preview([FixOp("update", "measurement", 7, "unit_source_value", "o'clock", None)])
        self.assertIn("IS NOT DISTINCT FROM", sql)
        self.assertIn("'o''clock'", sql)

    def test_before_after_marks_delete(self):
        df = before_after_frame([FixOp("delete", "condition_occurrence", 741, None, None, "1")])
        self.assertEqual(df.iloc[0]["Sau (agent sửa)"], "xóa")


class LlmValidationTests(unittest.TestCase):
    def test_llm_ops_are_filtered(self):
        raw = [
            {"record_id": 1, "column": "range_low", "new": "5"},          # ok
            {"record_id": 99, "column": "range_low", "new": "5"},         # not in the group
            {"record_id": 1, "column": "measurement_id", "new": "5"},     # primary key
            {"record_id": 1, "column": "person_id", "new": "5"},          # reference
            {"record_id": 1, "column": "measurement_date", "new": None},  # NOT NULL column
            {"record_id": 1, "column": "range_high", "new": "9"},         # unchanged
            {"nonsense": True},
        ]
        current = {1: {"range_low": "80", "measurement_id": "1", "person_id": "3", "measurement_date": "2026-01-01", "range_high": "9"}}
        ops = validate_llm_ops(raw, "measurement", {1}, current)
        self.assertEqual([(o.column, o.old, o.new) for o in ops], [("range_low", "80", "5")])


def _engine_with_data():
    try:
        engine = get_engine()
        with engine.connect() as conn:
            if conn.execute(text("SELECT to_regclass('cdm.person') IS NOT NULL AND (SELECT COUNT(*) FROM cdm.person) > 0")).scalar():
                return engine
    except Exception:
        pass
    return None


class CorrectionRoundTripTests(unittest.TestCase):
    """Apply every auto-fix, verify issues drop, then roll back and verify the data is identical."""

    def setUp(self):  # evaluated at run time: other test modules switch POSTGRES_DB on import
        if _engine_with_data() is None:
            self.skipTest("needs PostgreSQL with the seeded demo dataset")

    def test_apply_then_rollback_restores_cdm(self):
        from agent.cdm_stub import run_demo_check
        from agent.correction import apply_proposal, rollback_proposal
        from hf_omop_demo.pipeline import run_pipeline

        engine = get_engine()
        snapshot = "SELECT md5(string_agg(t::text, '|' ORDER BY t::text)) FROM cdm.{} t"
        tables = ("person", "condition_occurrence", "measurement", "drug_exposure")

        def fingerprint():
            with engine.connect() as c:
                return [c.execute(text(snapshot.format(t))).scalar() for t in tables]

        def total(run_id):
            with engine.connect() as c:
                return c.execute(text("SELECT COUNT(*) FROM analytics.issue_detail WHERE run_id = :r"), {"r": run_id}).scalar()

        before = fingerprint()
        result, _ = run_demo_check(engine, run_pipeline, report=lambda m: None)
        run_id, issues_before = result["run_id"], result["total_issues"]
        with engine.connect() as c:
            groups = [r[0] for r in c.execute(text(
                "SELECT group_id FROM analytics.cdm_proposal WHERE run_id = :r AND ops_json IS NOT NULL"), {"r": run_id})]
        self.assertGreater(len(groups), 5)
        applied = []
        try:
            for gid in groups:
                res = apply_proposal(engine, run_id, gid, "unit-test", "test")
                if res.ok:
                    applied.append(gid)
                else:                                              # overlaps between fixers are refused, never half-applied
                    self.assertIn("đã thay đổi", res.message)
            self.assertGreater(len(applied), 5)
            self.assertNotEqual(before, fingerprint())
            after, _ = run_demo_check(engine, run_pipeline, report=lambda m: None)
            self.assertLess(after["total_issues"], issues_before)
            # a second approval of the same group must be refused
            self.assertFalse(apply_proposal(engine, run_id, applied[0], "unit-test").ok)
        finally:
            for gid in reversed(applied):
                self.assertTrue(rollback_proposal(engine, run_id, gid, "unit-test").ok)
            run_demo_check(engine, run_pipeline, report=lambda m: None)   # leave the latest run consistent with restored data
        self.assertEqual(before, fingerprint())
        with engine.connect() as c:                                # ledger is append-only
            with self.assertRaises(Exception):
                c.execute(text("DELETE FROM analytics.cdm_correction"))


class CorrectionUiTests(unittest.TestCase):
    """Streamlit AppTest: the standalone review drawer shows the agent preview first."""

    def test_review_drawer_tabs_and_preview(self):
        import pathlib
        if _engine_with_data() is None:
            self.skipTest("needs PostgreSQL with the seeded demo dataset")
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("needs Streamlit for UI tests")
        app = pathlib.Path(__file__).resolve().parents[1] / "src" / "apps" / "review_app.py"
        at = AppTest.from_file(str(app), default_timeout=60)
        at.run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(any(b.key == "ingest_wizard_step_btn_1" for b in at.button))

        # AppTest.switch_page only accepts file paths, while Dashboard is a callable.
        at = AppTest.from_string(
            "from apps.views.dashboard import render_dashboard\nrender_dashboard()",
            default_timeout=60,
        ).run()
        self.assertFalse(at.exception, at.exception)
        next(b for b in at.button if b.key == "dash_topbar_review_btn").click().run()
        self.assertFalse(at.exception, at.exception)
        labels = [t.label for t in at.tabs]
        self.assertIn("Thông tin Harmonization", labels)
        self.assertLess(labels.index("Duyệt Data Quality"), labels.index("Thông tin Harmonization"))
        select = next(s for s in at.radio if s.key == "review_choice")
        fixable = [o for o in select.options if "Tự sửa" in o]
        if not fixable:
            self.skipTest("latest run has no auto-fixable proposal")
        self.assertIn("Tự sửa", select.options[0])
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(any(b.label.startswith("Duyệt & áp dụng ") for b in at.button))
        # Each proposed change now pairs both values on one row in the drawer.
        preview = next(el.body for el in at.html if 'class="dq-preview"' in el.body)
        self.assertIn("<th>Trước (lỗi)</th><th>Sau (đề xuất)</th>", preview)
        self.assertIn("<tbody><tr><td>", preview)

        page = AppTest.from_string("from apps.views.review_page import render_review_page\nrender_review_page()",
                                   default_timeout=60).run()
        self.assertFalse(page.exception, page.exception)
        self.assertTrue(page.tabs[0].label.startswith("Đề xuất sửa lỗi ("))
        self.assertEqual([t.label for t in page.tabs[1:]], ["Cổng Gold & Phát hành", "Thông tin Harmonization"])
        self.assertTrue(any('class="dq-preview"' in el.body for el in page.html))
        self.assertFalse(any(b.key == "drawer_review_close" for b in page.button))


if __name__ == "__main__":
    unittest.main()
