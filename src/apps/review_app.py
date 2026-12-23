"""Streamlit entrypoint for the HF OMOP Data Quality 4-page application."""
from __future__ import annotations

import os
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
from apps.views.review_page import render_review_page

st.set_page_config(
    page_title="MedHarmoniQ · Data Quality",
    page_icon="🫀",
    layout="wide",
    initial_sidebar_state="expanded",
)
inject_styles()

if os.getenv("HF_REGISTRY_MODE") == "2" and not os.getenv("HF_SUBMISSION_HOSPITAL"):
    from apps.views.unified import navigate
    navigate()
    st.stop()

if os.getenv("HF_REGISTRY_MODE") == "1" or os.getenv("HF_SUBMISSION_HOSPITAL"):
    from apps.views.registry_batches import render_registry_batches

    render_registry_batches()
    st.stop()


def _render_sidebar_footer() -> None:
    # Keep the connection indicator independent of the last dataset's counts.
    if safe_query("SELECT 1 FROM cdm.person, cdm.measurement LIMIT 0") is not None:
        label, status = "DB đã kết nối", "ok"
    elif safe_query("SELECT 1 AS ok") is not None:
        label, status = "DB kết nối (chưa có CDM)", "warn"
    else:
        label, status = "DB chưa kết nối", "err"
    st.html(
        f'<div class="dq-db-status" title="{label}">'
        f'<span class="dq-db-dot dq-db-{status}" role="img" aria-label="{label}"></span>'
        f'<span class="dq-db-full"><strong>{label}</strong><small>OMOP CDM 5.4</small></span>'
        '</div>'
    )


ingest_page = st.Page(
    lambda: render_ingest(dashboard_page=dashboard_page),
    title="Nạp & Harmonize", icon=":material/upload_file:", default=True,
)
dashboard_page = st.Page(
    lambda: render_dashboard(ingest_page=ingest_page, review_page=review_page),
    title="Dashboard", icon=":material/monitoring:", url_path="dashboard",
)
review_page = st.Page(
    lambda: render_review_page(ingest_page=ingest_page),
    title="Duyệt & Gold", icon=":material/fact_check:", url_path="duyet-va-gold",
)
benchmark_page = st.Page(
    render_benchmark, title="Benchmark", icon=":material/speed:", url_path="benchmark",
)

nav = st.navigation([ingest_page, dashboard_page, review_page, benchmark_page])
if nav.url_path != review_page.url_path:
    st.session_state.pop("review_open_gold", None)
with st.sidebar:
    _render_sidebar_footer()
nav.run()
