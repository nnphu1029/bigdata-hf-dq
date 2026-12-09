"""Streamlit entrypoint for the HF OMOP Data Quality 3-page application."""
from __future__ import annotations

import pathlib
import sys

SOURCE_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROOT = SOURCE_ROOT.parent
for _p in (str(SOURCE_ROOT), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import streamlit as st

from apps.components.db import safe_query
from apps.components.ui_style import inject_styles
from apps.views.benchmark import render_benchmark
from apps.views.dashboard import render_dashboard
from apps.views.ingest import render_ingest

st.set_page_config(
    page_title="HF OMOP · Data Quality",
    page_icon="🫀",
    layout="wide",
    initial_sidebar_state="expanded",
)
inject_styles()


def _render_sidebar_footer() -> None:
    st.divider()
    st.caption("HF Registry · OMOP CDM 5.4")
    df = safe_query(
        "SELECT (SELECT COUNT(*) FROM cdm.person) AS p, "
        "(SELECT COUNT(*) FROM cdm.measurement) AS m"
    )
    if df is not None and not df.empty:
        st.caption(f"🟢 DB · {int(df.iloc[0]['p']):,} BN · {int(df.iloc[0]['m']):,} đo")
    else:
        ok = safe_query("SELECT 1 AS ok") is not None
        st.caption("🟡 DB kết nối (chưa có CDM)" if ok else "🔴 DB chưa kết nối")


dashboard_page = st.Page(
    lambda: render_dashboard(ingest_page=ingest_page),
    title="Dashboard", icon=":material/monitoring:", url_path="dashboard", default=True,
)
ingest_page = st.Page(
    lambda: render_ingest(dashboard_page=dashboard_page),
    title="Nạp & Harmonize", icon=":material/upload_file:", url_path="nap-du-lieu",
)
benchmark_page = st.Page(
    render_benchmark, title="Benchmark", icon=":material/speed:", url_path="benchmark",
)

nav = st.navigation([dashboard_page, ingest_page, benchmark_page])
with st.sidebar:
    _render_sidebar_footer()
nav.run()
