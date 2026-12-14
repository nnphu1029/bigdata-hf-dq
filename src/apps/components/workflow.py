"""Shared navigation state and progress for a single background DQ check."""
from __future__ import annotations

from typing import Any

import streamlit as st
from sqlalchemy.engine import Engine

from hf_omop_demo.ui_backend import get_job_status, start_dq_check_async


def start_check(engine: Engine, source: str) -> bool:
    if not start_dq_check_async(engine, trigger_source=source):
        return False
    for key in ("selected_run_id", "review_feedback", "review_open_gold"):
        st.session_state.pop(key, None)
    return True


@st.fragment(run_every=3)
def render_job_progress() -> None:
    job = get_job_status()
    if job["state"] != "running":
        st.rerun(scope="app")
    index, total = job["stage_index"], job["stage_total"]
    with st.container(border=True):
        st.progress(index / total, text=f"Kiểm tra DQ · {index}/{total} · {job['stage_label']}")


def next_step(overview: dict[str, Any]) -> tuple[str, str, str]:
    """Return action, short explanation and CTA for the current dataset."""
    gate = overview.get("gold_gate") or {}
    pending = (overview.get("proposal_counts") or {}).get("pending", 0)
    if overview.get("has_post_dq_changes"):
        return "run", "CDM vừa được sửa hoặc hoàn tác. Chạy lại DQ để cập nhật kết quả và mở khóa Gold.", "Chạy lại DQ"
    if not overview.get("latest_run"):
        return "run", "Kiểm tra dữ liệu CDM để tìm lỗi và tạo đề xuất sửa.", "Chạy DQ"
    if overview["latest_run"]["status"] != "COMPLETED" or overview.get("rules_changed_since_run"):
        return "run", "Cần kiểm tra lại dữ liệu với cấu hình luật hiện tại.", "Chạy lại DQ"
    if gate.get("published"):
        return "gold", "Đã phát hành Gold cho lần kiểm tra này.", "Xem lịch sử phát hành"
    if pending:
        return "review", "Đối chiếu dữ liệu trước và sau khi sửa, rồi quyết định cho từng nhóm.", f"Mở {pending:,} đề xuất sửa lỗi"
    if gate.get("passed"):
        return "gold", "Dữ liệu đã đạt ngưỡng. Kiểm tra số bệnh nhân đủ điều kiện trước khi phát hành.", "Phát hành Gold"
    return "gold", "Chưa đủ điều kiện phát hành. Kiểm tra tỷ lệ bệnh nhân sạch và các phát hiện còn mở.", "Xem Cổng Gold"
