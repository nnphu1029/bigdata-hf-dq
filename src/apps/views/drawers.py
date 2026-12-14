"""Shared right-hand scrollable drawers for SQL Rules and DQ Review / Gold release."""
from __future__ import annotations

import html
from typing import Any

import streamlit as st
from sqlalchemy.engine import Engine

from apps.components.state import open_drawer
from apps.components.ui_style import st_stretch_kwargs
from apps.views.review_page import _latest_completed_run_id, render_review_content
from apps.components.workflow import start_check
from hf_omop_demo.dashboard_data import get_rule_summaries
from hf_omop_demo.ui_backend import (
    get_effective_rules, reset_rule_overrides, set_rule_enabled,
)

_SEV_BADGE = {"ERROR": "dq-badge-error", "WARNING": "dq-badge-warn", "REVIEW": "dq-badge-review", "INFO": "dq-badge-info"}


def _render_drawer_header(title: str, close_key: str) -> None:
    c_title, c_close = st.columns([7, 1], vertical_alignment="center")
    c_title.html(f'<div class="dq-drawer-header"><span>{html.escape(title)}</span></div>')
    if c_close.button("✕", key=close_key, help="Đóng ngăn", **st_stretch_kwargs()):
        open_drawer(None)
        st.rerun()


def render_rules_drawer(engine: Engine, overview: dict[str, Any]) -> None:
    """Render the scrollable SQL Rules configuration drawer."""
    stretch = st_stretch_kwargs()
    _render_drawer_header("Luật kiểm tra", "drawer_rules_close")
    with st.container(height=600, border=False):
        if err := st.session_state.pop("_rules_drawer_error", None):
            st.error(err)
        rules_df = get_effective_rules(engine).copy()
        counts: dict[str, int] = {}
        if latest_id := _latest_completed_run_id(overview):
            try:
                counts = {str(r["rule_id"]): int(r["issue_count"] or 0) for r in get_rule_summaries(engine, latest_id).to_dict("records")}
            except Exception:
                counts = {}
        rules_df["issue_count"] = rules_df["rule_id"].map(counts).fillna(0).astype(int)
        st.caption(f"Đang bật **{int(rules_df['enabled'].sum())}/{len(rules_df)}** luật SQL")
        if overview.get("rules_changed_since_run"):
            st.warning("Cấu hình luật đã thay đổi so với lần kiểm tra gần nhất.")

        running = (overview.get("job_status") or {}).get("state") == "running"
        cdm_total = int(overview.get("cdm_total_rows", 0) or 0)
        c_run, c_reset = st.columns(2, gap="small")
        if c_run.button("Chạy lại", icon=":material/play_arrow:", key="drawer_rules_rerun", type="primary", disabled=running or cdm_total == 0, **stretch):
            ok = start_check(engine, "rules_drawer")
            st.toast("Đã bắt đầu chạy kiểm tra chất lượng." if ok else "Đang có tiến trình kiểm tra khác.")
            st.rerun()
        if c_reset.button("Mặc định", icon=":material/restart_alt:", key="drawer_rules_reset", **stretch):
            reset_rule_overrides(engine)
            for rid in rules_df["rule_id"].tolist():
                st.session_state.pop(f"rule_toggle_{rid}", None)
            st.toast("Đã khôi phục cấu hình luật mặc định.")
            st.rerun()

        q = st.text_input("Tìm luật", key="drawer_rules_search", placeholder="Tìm mã luật, nhóm hoặc mô tả...", label_visibility="collapsed").strip().lower()
        vis = rules_df.loc[rules_df["rule_id"].str.lower().str.contains(q, na=False, regex=False) | rules_df["category"].str.lower().str.contains(q, na=False, regex=False) | rules_df["description"].str.lower().str.contains(q, na=False, regex=False)] if q else rules_df
        if vis.empty:
            st.info("Không có luật nào khớp từ khóa tìm kiếm.")
            return

        any_issues = bool((vis["issue_count"] > 0).any())
        for cat in dict.fromkeys(vis["category"].tolist()):
            cat_df = vis.loc[vis["category"] == cat]
            expanded = bool(q) or (bool((cat_df["issue_count"] > 0).any()) if any_issues else cat == "VALIDITY")
            with st.expander(f"{cat} ({int(cat_df['enabled'].sum())}/{len(cat_df)})", expanded=expanded):
                for row in cat_df.itertuples(index=False):
                    rid, cur = str(row.rule_id), bool(row.enabled)
                    sev, cnt, desc = str(row.severity).upper(), int(row.issue_count), str(row.description or "")
                    new_val = st.toggle(rid, value=cur, key=f"rule_toggle_{rid}", help=desc)
                    cnt_html = f"<b>{cnt:,}</b>" if cnt > 0 else '<span style="opacity:0.5;">0</span>'
                    d_esc = html.escape(desc)
                    st.html(f'<div class="dq-rule-meta"><span class="dq-badge {_SEV_BADGE.get(sev, "dq-badge-info")}">{html.escape(sev)}</span><span>{cnt_html} phát hiện</span><span class="dq-rule-desc">{d_esc}</span></div>')
                    if bool(new_val) != cur:
                        try:
                            set_rule_enabled(engine, rid, bool(new_val))
                        except ValueError as exc:
                            st.session_state["_rules_drawer_error"] = str(exc)
                            st.session_state.pop(f"rule_toggle_{rid}", None)
                        st.rerun()


def render_review_drawer(engine: Engine, overview: dict[str, Any]) -> None:
    """Compatibility path for a standalone dashboard without page navigation."""
    _render_drawer_header("Duyệt & Gold", "drawer_review_close")
    render_review_content(engine, overview, compact=True)
