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
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            at = AppTest.from_file(str(ROOT / "src" / "apps" / "review_app.py"), default_timeout=20)
            at.run()
            self.assertFalse(at.exception, f"Initial dashboard run failed: {at.exception}")
            self.assertTrue(
                _html_contains(at, "dq-stepper cols-6"),
                "Expected 6-column stepper when right drawer is closed.",
            )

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

        _assert_no_ucw_warnings(caught)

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
