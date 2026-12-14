"""Streamlit AppTest smoke tests and static UI hygiene checks."""
from __future__ import annotations

import pathlib
import sys
import unittest
import warnings

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    raise unittest.SkipTest("Streamlit is not installed in this test environment")

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "src"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _html_contains(at: AppTest, needle: str) -> bool:
    for el in at.html:
        body = getattr(el, "body", None)
        if isinstance(body, str) and needle in body:
            return True
        if needle in str(el):
            return True
    return False


def _assert_no_ucw_warnings(caught: list[warnings.WarningMessage]) -> None:
    ucw = [str(w.message) for w in caught if "use_container_width" in str(w.message)]
    if ucw:
        raise AssertionError(f"Unexpected use_container_width deprecation warnings: {ucw}")


def _find_button(at: AppTest, *, key: str | None = None, prefix: str | None = None):
    for btn in at.button:
        if key is not None and btn.key == key:
            return btn
        if prefix is not None and btn.label.startswith(prefix):
            return btn
    raise AssertionError(f"Button not found (key={key!r}, prefix={prefix!r})")


class StreamlitUISmokeTests(unittest.TestCase):
    """Smoke tests for Dashboard, Drawers, Ingest, Benchmark, and static hygiene."""

    def test_dashboard_and_drawers_smoke(self):
        script = f"""
import pathlib, sys
ROOT = pathlib.Path({str(ROOT)!r})
for p in (str(ROOT / "src"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
from apps.components.ui_style import inject_styles
from apps.views.dashboard import render_dashboard
inject_styles()
render_dashboard()
"""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            at = AppTest.from_string(script, default_timeout=20)
            at.run()
            self.assertFalse(at.exception, f"Initial dashboard run failed: {at.exception}")
            has_stepper = _html_contains(at, "dq-stepper cols-6")
            if has_stepper:
                rules_btn = _find_button(at, key="dash_topbar_rules_btn", prefix="⚙️ Luật")
                rules_btn.click().run()
                self.assertFalse(at.exception, f"Opening rules drawer failed: {at.exception}")
                self.assertEqual(at.session_state["right_drawer"], "rules")
                self.assertGreaterEqual(len(at.toggle), 33)
                self.assertTrue(
                    _html_contains(at, "dq-stepper cols-3"),
                    "Expected 3-column stepper when rules drawer is open.",
                )

                close_rules_btn = _find_button(at, key="drawer_rules_close", prefix="✕")
                close_rules_btn.click().run()
                self.assertFalse(at.exception, f"Closing rules drawer failed: {at.exception}")
                self.assertIsNone(at.session_state["right_drawer"])

                review_btn = _find_button(at, key="dash_topbar_review_btn", prefix="✅ Duyệt")
                review_btn.click().run()
                self.assertFalse(at.exception, f"Opening review drawer failed: {at.exception}")
                self.assertEqual(at.session_state["right_drawer"], "review")

                close_review_btn = _find_button(at, key="drawer_review_close", prefix="✕")
                close_review_btn.click().run()
                self.assertFalse(at.exception, f"Closing review drawer failed: {at.exception}")
                self.assertIsNone(at.session_state["right_drawer"])
            else:
                all_md = "\n".join(el.value for el in at.markdown)
                self.assertIn("Chưa", all_md)

        _assert_no_ucw_warnings(caught)

    def test_empty_dashboard_hides_previous_run_and_open_drawer(self):
        for row_count, pending in [(0, False), (9300, True)]:
            with self.subTest(row_count=row_count, pending=pending):
                script = f"""
from unittest.mock import patch
import streamlit as st
from apps.views import dashboard
st.session_state["right_drawer"] = "review"
overview = {{
    "initialized": True, "cdm_total_rows": {row_count},
    "pending_bronze_harmonization": {pending}, "proposal_counts": {{"pending": 42}},
}}
with patch.object(dashboard, "database_engine"), patch.object(dashboard, "ensure_ui_tables"), patch.object(dashboard, "get_pipeline_overview", return_value=overview):
    dashboard.render_dashboard()
"""
                at = AppTest.from_string(script, default_timeout=20).run()
                self.assertFalse(at.exception, at.exception)
                self.assertTrue(_html_contains(at, "Chờ Harmonize" if pending else "Chờ dữ liệu"))
                self.assertFalse(at.metric)
                self.assertFalse(at.get("plotly_chart"))
                self.assertFalse(any(b.key == "drawer_review_close" for b in at.button))

    def test_ingest_page_smoke(self):
        script = f"""
import pathlib, sys
ROOT = pathlib.Path({str(ROOT)!r})
for p in (str(ROOT / "src"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
from apps.components.ui_style import inject_styles
from apps.views.ingest import render_ingest
inject_styles()
render_ingest()
"""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            at = AppTest.from_string(script, default_timeout=20)
            at.run()
            self.assertFalse(at.exception, f"Ingest page failed: {at.exception}")
            tab_labels = [t.label for t in at.tabs]
            self.assertIn("Upload file (CSV / JSONL)", tab_labels)
            self.assertIn("Sinh nguồn giả lập (Preset)", tab_labels)
            all_text = "\n".join(
                [el.value for el in at.subheader]
                + [el.value for el in at.markdown]
                + [el.value for el in at.header]
            )
            self.assertIn("Bước 1", all_text)

        _assert_no_ucw_warnings(caught)

    def test_benchmark_page_smoke(self):
        script = f"""
import pathlib, sys
ROOT = pathlib.Path({str(ROOT)!r})
for p in (str(ROOT / "src"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
from apps.components.ui_style import inject_styles
from apps.views.benchmark import render_benchmark
inject_styles()
render_benchmark()
"""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            at = AppTest.from_string(script, default_timeout=20)
            at.run()
            self.assertFalse(at.exception, f"Benchmark page failed: {at.exception}")
            tab_labels = [t.label for t in at.tabs]
            self.assertIn("Khả năng mở rộng (Scalability)", tab_labels)
            self.assertIn("Độ chính xác Harmonization Agent", tab_labels)
            metric_labels = [m.label for m in at.metric]
            self.assertIn("Quy mô lớn nhất", metric_labels)
            self.assertIn("Mean Slot Acc", metric_labels)

        _assert_no_ucw_warnings(caught)

    def test_review_page_blocks_stale_dataset(self):
        script = """
from unittest.mock import patch
from apps.views import review_page
overview = {"cdm_total_rows": 9300, "pending_bronze_harmonization": True}
with patch.object(review_page, "database_engine"), patch.object(review_page, "get_pipeline_overview", return_value=overview):
    review_page.render_review_page(ingest_page=object())
"""
        at = AppTest.from_string(script).run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(_find_button(at, key="dash_cta_goto_ingest"))
        self.assertFalse(at.tabs)

    def test_new_check_unpins_history_and_uses_latest_completed(self):
        script = """
import streamlit as st
import pandas as pd
from unittest.mock import patch
from apps.components import workflow
from apps.views.dashboard import _resolve_selected_run
runs = pd.DataFrame({"run_id": ["new", "old"], "status": ["COMPLETED", "COMPLETED"]})
st.session_state["selected_run_id"] = "old"
assert _resolve_selected_run(runs)[0] == "old"
with patch.object(workflow, "start_dq_check_async", return_value=True):
    workflow.start_check(None, "rules_drawer")
assert _resolve_selected_run(runs)[0] == "new"
assert "selected_run_id" not in st.session_state
"""
        at = AppTest.from_string(script).run()
        self.assertFalse(at.exception, at.exception)

    def test_filtered_mapping_edit_preserves_hidden_columns(self):
        script = """
import streamlit as st
from apps.views.ingest import _edit_mapping
from agent.harmonizer.models import ColumnMapping, MappingSpec, HarmonizationMetrics
base = ColumnMapping(source_column="id", semantic_slot="person_source_value", target_table="cdm.person",
                     confidence=.99, margin=.8, decided_by="system1")
pending = base.model_copy(update={"source_column": "ef", "needs_review": True})
metrics = HarmonizationMetrics(mode="heuristic", system1_backend="heuristic", system2_backend="none",
                               total_columns=2, system1_resolved=2, escalated_to_llm=0, escalation_rate=0, latency_ms=1)
st.session_state["cdm_mapping_spec"] = MappingSpec(source_name="demo", mappings=[base, pending], metrics=metrics)
st.session_state["cdm_dry_run"] = {"outdated": True}
st.session_state["editor"] = {"edited_rows": {0: {"semantic_slot": "meas_lvef", "unit": "%"}}}
_edit_mapping("editor", [pending])
first, second = st.session_state["cdm_mapping_spec"].mappings
assert first == base
assert second.source_column == "ef" and second.unit == "%" and second.semantic_slot == "meas_lvef"
assert second.decided_by == "human" and not second.needs_review
assert "cdm_dry_run" not in st.session_state
"""
        at = AppTest.from_string(script).run()
        self.assertFalse(at.exception, at.exception)

    def test_banner_prioritizes_recheck_then_release(self):
        from apps.components.workflow import next_step

        overview = {"latest_run": {"status": "COMPLETED"}, "proposal_counts": {"pending": 7},
                    "has_post_dq_changes": True, "gold_gate": None}
        self.assertEqual(next_step(overview)[0], "run")
        overview["has_post_dq_changes"] = False
        self.assertEqual(next_step(overview)[0], "review")
        overview.update(proposal_counts={"pending": 0}, gold_gate={"passed": True})
        self.assertEqual(next_step(overview)[2], "Phát hành Gold")
        overview["gold_gate"]["published"] = True
        self.assertEqual(next_step(overview)[2], "Xem lịch sử phát hành")

    def test_static_apps_hygiene(self):
        ucw_targets = list((ROOT / "src" / "apps" / "views").glob("*.py")) + [ROOT / "src" / "apps" / "review_app.py"]
        for path in ucw_targets:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(
                "use_container_width",
                text,
                f"{path.relative_to(ROOT)} must use st_stretch_kwargs() instead of use_container_width",
            )

        for path in (ROOT / "src" / "apps").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(
                "\u2014",
                text,
                f"{path.relative_to(ROOT)} contains forbidden em-dash character (\\u2014)",
            )


if __name__ == "__main__":
    unittest.main()
