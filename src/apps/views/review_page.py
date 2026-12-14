"""Wide human review workspace for the current dataset and its Gold release."""
from __future__ import annotations

import html
from typing import Any

import pandas as pd
import streamlit as st
from sqlalchemy.engine import Engine

from apps.components.db import database_engine
from apps.components.state import DEFAULT_GOLD_THRESHOLD, GOLD_THRESHOLD_KEY
from apps.components.ui_style import st_stretch_kwargs
from apps.components.workflow import render_job_progress, start_check
from apps.views.dq_review import render_dq_review_tab, render_harmonization_tab, render_review_summary
from hf_omop_demo.gold import publish as publish_gold
from hf_omop_demo.ui_backend import get_pipeline_overview, log_event

def _latest_completed_run_id(overview: dict[str, Any]) -> str | None:
    runs: pd.DataFrame | None = overview.get("runs")
    if runs is None or runs.empty:
        return None
    done = runs.loc[runs["status"] == "COMPLETED"]
    return str(done.iloc[0]["run_id"]) if not done.empty else None


def _change_threshold() -> None:
    st.session_state[GOLD_THRESHOLD_KEY] = st.session_state["gold_input"]


def _render_gold(engine: Engine, overview: dict[str, Any]) -> None:
    stretch = st_stretch_kwargs()
    gate = overview.get("gold_gate") or {}
    threshold = st.session_state.get(GOLD_THRESHOLD_KEY, DEFAULT_GOLD_THRESHOLD)
    left, right = st.columns([1, 2.5], vertical_alignment="center")
    left.number_input("Ngưỡng đạt Gold (%)", 0, 100, int(threshold), step=1, key="gold_input", on_change=_change_threshold)
    if gate:
        pct = float(gate["percent"])
        right.progress(min(1.0, max(0.0, pct / 100)),
                       text=f"{gate['eligible']:,}/{gate['total']:,} bệnh nhân sạch · {pct:.1f}% / {threshold}%")
    else:
        right.caption("Tỷ lệ bệnh nhân sạch sẽ được cập nhật khi có kết quả DQ hợp lệ.")
    if overview.get("has_post_dq_changes"):
        st.warning("Cổng Gold tạm khóa vì CDM đã được sửa hoặc hoàn tác sau lần kiểm tra gần nhất.")
    elif not gate:
        st.warning("Chưa có kết quả DQ hợp lệ cho phiên bản CDM này. Kiểm tra cả lỗi ERROR/CRITICAL không gắn với bệnh nhân.")
    elif gate["published"]:
        st.success("Đã phát hành Gold cho Run này.")
    elif gate["passed"]:
        st.success("Đã đạt ngưỡng phát hành Gold.")
    else:
        st.warning("Tỷ lệ bệnh nhân sạch chưa đạt ngưỡng hoặc không có bệnh nhân đủ điều kiện.")
    st.markdown(
        "**Ba điều kiện phát hành**\n\n"
        "1. Run mới nhất đã hoàn tất trên đúng phiên bản CDM và không có sửa đổi hay hoàn tác sau đó.\n"
        "2. Không còn lỗi ERROR hoặc CRITICAL cấp toàn bộ dữ liệu không gắn với bệnh nhân.\n"
        "3. Có ít nhất một bệnh nhân sạch và tỷ lệ sạch đạt ngưỡng. Chỉ bệnh nhân không có phát hiện ngoài INFO được đưa vào Gold."
    )
    summary = (overview.get("latest_run") or {}).get("summary") or {}
    reviews = (summary.get("severity_counts") or {}).get("REVIEW", 0)
    if reviews:
        st.info(f"Run có {reviews:,} phát hiện REVIEW, có thể đến từ ML hoặc IQR. Bệnh nhân liên quan vẫn bị loại khỏi Gold dù đã chọn giữ nguyên hay từ chối. Hãy đối chiếu hồ sơ nguồn và chạy lại DQ sau khi sửa.")
    if not gate or not gate["passed"]:
        if st.button("▶ Chạy lại DQ ngay", key="gold_rerun", type="primary"):
            start_check(engine, "gold")
            st.rerun()
    if st.button("Phát hành Gold", key="drawer_gold_publish_btn", type="primary",
                 disabled=not gate.get("passed") or gate.get("published", False), **stretch):
        try:
            rel = publish_gold(engine, gate["run_id"], threshold)
        except Exception as exc:
            st.error(f"Phát hành Gold thất bại: {exc}")
        else:
            log_event(engine, f"Đã phát hành Gold từ Run {rel['run_id'][:8]} ({rel['eligible']:,}/{rel['total']:,} BN).",
                      source="gold", run_id=rel["run_id"])
            st.rerun()
    releases: pd.DataFrame | None = overview.get("gold_releases")
    if releases is not None and not releases.empty:
        st.caption("Lịch sử phát hành Gold")
        disp = releases.copy()
        disp["run_id"] = disp["run_id"].astype(str).str.slice(0, 8)
        st.dataframe(
            disp[["run_id", "threshold", "person_count", "released_at"]],
            hide_index=True,
            column_config={
                "run_id": st.column_config.TextColumn("Run"),
                "threshold": st.column_config.NumberColumn("Ngưỡng %"),
                "person_count": st.column_config.NumberColumn("Người bệnh"),
                "released_at": st.column_config.DatetimeColumn("Thời điểm", format="DD/MM HH:mm"),
            },
            **stretch,
        )
    else:
        st.caption("Chưa có lịch sử phát hành Gold.")


def render_review_content(engine: Engine, overview: dict[str, Any], *, compact: bool = False) -> None:
    run_id = _latest_completed_run_id(overview)
    job = overview.get("job_status") or {}
    if not compact:
        badge = f'<span class="dq-badge dq-badge-info">Run {html.escape(run_id[:8])}</span>' if run_id else ""
        st.html(f'<div class="dq-title" role="heading" aria-level="1">Duyệt đề xuất sửa lỗi &amp; Phát hành Gold {badge}</div>')
    if job.get("state") == "running":
        if not compact:
            render_job_progress()
        return
    if job.get("state") == "failed":
        st.error(f"Kiểm tra thất bại. {job.get('error')}")
    if not run_id:
        st.info("Chưa có kết quả kiểm tra cho dữ liệu CDM hiện tại.")
        if st.button("▶ Chạy DQ", type="primary", key="review_first_check"):
            start_check(engine, "review")
            st.rerun()
        return
    if st.session_state.get("review_run") != run_id:
        st.session_state["review_run"] = run_id
        for key in ("review_status", "review_kind", "review_choice", "review_feedback"):
            st.session_state.pop(key, None)
    props = render_review_summary(engine, run_id, overview, compact=compact)
    count = (overview.get("proposal_counts") or {}).get("pending", 0)
    labels = ["Duyệt Data Quality" if compact else f"Đề xuất sửa lỗi ({count})",
              "Cổng Gold & Phát hành", "Thông tin Harmonization"]
    gold_first = st.session_state.get("review_open_gold", False)
    dq, gold, hm = st.tabs(labels, default=labels[1] if gold_first else labels[0])
    with dq:
        render_dq_review_tab(engine, run_id, props, compact=compact)
    with gold:
        _render_gold(engine, overview)
    with hm:
        render_harmonization_tab(overview)


def render_review_page(ingest_page: Any = None) -> None:
    try:
        engine = database_engine()
        threshold = st.session_state.get(GOLD_THRESHOLD_KEY, DEFAULT_GOLD_THRESHOLD)
        overview = get_pipeline_overview(engine, threshold=int(threshold))
    except Exception as exc:
        st.error(f"Không thể tải dữ liệu duyệt. {exc}")
        return
    if not overview.get("cdm_total_rows") or overview.get("pending_bronze_harmonization"):
        with st.container(border=True, key="dq_empty_state"):
            st.html('<div class="dq-empty-icon" aria-hidden="true"></div>')
            st.subheader("Hoàn tất Harmonize trước khi duyệt" if overview.get("pending_bronze_harmonization")
                         else "Chưa có dữ liệu OMOP CDM")
            st.caption("Nạp dữ liệu và xác nhận ánh xạ cột để tạo đề xuất sửa lỗi.")
            if ingest_page is not None and st.button("Đi tới Nạp & Harmonize", key="dash_cta_goto_ingest", type="primary"):
                st.switch_page(ingest_page)
        return
    with st.container(key="dq_workspace"):
        render_review_content(engine, overview)
