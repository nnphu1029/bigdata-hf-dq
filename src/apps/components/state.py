"""Session state keys, drawer controls, and reset helpers."""
from __future__ import annotations

import streamlit as st

DRAWER_KEY = "right_drawer"
INGEST_STEP_KEY = "ingest_step"
GOLD_THRESHOLD_KEY = "omop_gold_threshold"
TRIGGER_DQ_KEY = "trigger_dq_on_dashboard"
LAST_GT_ACCURACY_KEY = "cdm_gt_accuracy"
DEFAULT_GOLD_THRESHOLD = 90

_DEMO_SESSION_KEYS = (
    "cdm_dataset", "cdm_dataset_pending", "cdm_upload_token", "cdm_bronze_profile",
    "cdm_mapping_spec", "cdm_dry_run", "cdm_ingestion", "cdm_run", "selected_run_id",
    "cdm_raw_mapping_spec", "review_feedback", "review_open_gold", "review_run",
    "cdm_focus", "cdm_filter_pending", "dash_confirm_delete", DRAWER_KEY,
    LAST_GT_ACCURACY_KEY, "omop_gold_notice", "cdm_review_notice", INGEST_STEP_KEY, TRIGGER_DQ_KEY,
)


def open_drawer(name: str | None) -> None:
    st.session_state[DRAWER_KEY] = name


def toggle_drawer(name: str) -> None:
    st.session_state[DRAWER_KEY] = None if st.session_state.get(DRAWER_KEY) == name else name


def get_drawer() -> str | None:
    return st.session_state.get(DRAWER_KEY)


def reset_demo_session() -> None:
    for key in _DEMO_SESSION_KEYS:
        st.session_state.pop(key, None)
