"""Shared right-hand scrollable drawers for SQL Rules and DQ Review / Gold release."""
from __future__ import annotations

import html
from typing import Any

import pandas as pd
import streamlit as st
from sqlalchemy.engine import Engine

from agent.cdm_stub import review_proposal
from apps.components.db import safe_query
from apps.components.state import DEFAULT_GOLD_THRESHOLD, GOLD_THRESHOLD_KEY, open_drawer
from apps.components.ui_style import st_stretch_kwargs
from hf_omop_demo.dashboard_data import get_rule_summaries
from hf_omop_demo.gold import publish as publish_gold
from hf_omop_demo.ui_backend import (
    get_effective_rules, log_event, reset_rule_overrides, set_rule_enabled, start_dq_check_async,
)

_SEV_BADGE = {"ERROR": "dq-badge-error", "WARNING": "dq-badge-warn", "REVIEW": "dq-badge-review", "INFO": "dq-badge-info"}
_STATUS_VI = {"pending": "Chờ duyệt", "approved": "Đã duyệt", "rejected": "Từ chối"}
_PROPOSAL_SQL = """
SELECT p.run_id, p.group_id, g.rule_id, g.severity, g.table_name, g.issue_count,
       p.recommendation, p.status, p.reviewer, p.reviewed_at, to_jsonb(p) ->> 'sql_preview' AS sql_preview
FROM analytics.cdm_proposal p JOIN analytics.issue_group g USING (run_id, group_id)
WHERE p.run_id = :run_id
ORDER BY (p.status = 'pending') DESC, (to_jsonb(p) ->> 'sql_preview' IS NOT NULL) DESC, g.issue_count DESC, g.rule_id, p.group_id
"""


def _latest_completed_run_id(overview: dict[str, Any]) -> str | None:
    runs: pd.DataFrame | None = overview.get("runs")
    if runs is None or runs.empty:
        return None
    done = runs.loc[runs["status"] == "COMPLETED"]
    return str(done.iloc[0]["run_id"]) if not done.empty else None


def _render_drawer_header(title: str, close_key: str) -> None:
    c_title, c_close = st.columns([5, 1], vertical_alignment="center")
    c_title.html(f'<div class="dq-drawer-header"><span>{html.escape(title)}</span></div>')
    if c_close.button("✕", key=close_key, help="Đóng ngăn", **st_stretch_kwargs()):
        open_drawer(None)
        st.rerun()


def render_rules_drawer(engine: Engine, overview: dict[str, Any]) -> None:
    """Render the scrollable SQL Rules configuration drawer."""
    stretch = st_stretch_kwargs()
    _render_drawer_header("⚙️ Luật kiểm tra", "drawer_rules_close")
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
        if c_run.button("▶ Chạy lại", key="drawer_rules_rerun", type="primary", disabled=running or cdm_total == 0, **stretch):
            ok = start_dq_check_async(engine, trigger_source="rules_drawer")
            st.toast("Đã bắt đầu chạy kiểm tra chất lượng." if ok else "Đang có tiến trình kiểm tra khác.")
            st.rerun()
        if c_reset.button("↺ Mặc định", key="drawer_rules_reset", **stretch):
            reset_rule_overrides(engine)
            for rid in rules_df["rule_id"].tolist():
                st.session_state.pop(f"rule_toggle_{rid}", None)
            st.toast("Đã khôi phục cấu hình luật mặc định.")
            st.rerun()

        q = st.text_input("Tìm luật", key="drawer_rules_search", placeholder="Tìm mã luật, nhóm hoặc mô tả...", label_visibility="collapsed").strip().lower()
        vis = rules_df.loc[rules_df["rule_id"].str.lower().str.contains(q, na=False) | rules_df["category"].str.lower().str.contains(q, na=False) | rules_df["description"].str.lower().str.contains(q, na=False)] if q else rules_df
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
                    st.html(f'<div class="dq-rule-meta"><span class="dq-badge {_SEV_BADGE.get(sev, "dq-badge-info")}">{html.escape(sev)}</span><span>{cnt_html}</span><span class="dq-rule-desc" title="{d_esc}">{d_esc}</span></div>')
                    if bool(new_val) != cur:
                        try:
                            set_rule_enabled(engine, rid, bool(new_val))
                        except ValueError as exc:
                            st.session_state["_rules_drawer_error"] = str(exc)
                            st.session_state.pop(f"rule_toggle_{rid}", None)
                        st.rerun()


def render_review_drawer(engine: Engine, overview: dict[str, Any]) -> None:
    """Render the scrollable DQ Proposal Review and Gold Gate release drawer."""
    stretch = st_stretch_kwargs()
    _render_drawer_header("✅ Duyệt & Gold", "drawer_review_close")
    with st.container(height=600, border=False):
        st.markdown("**Đề xuất chất lượng dữ liệu**")
        latest_id = _latest_completed_run_id(overview)
        props = safe_query(_PROPOSAL_SQL, {"run_id": latest_id}) if latest_id else None
        if not latest_id:
            st.info("Chưa có lần kiểm tra hoàn tất nào để xem đề xuất.")
        elif props is None or props.empty:
            st.info("Lần kiểm tra gần nhất chưa có đề xuất nào.")
        else:
            p_cnt, a_cnt, r_cnt = int((props["status"] == "pending").sum()), int((props["status"] == "approved").sum()), int((props["status"] == "rejected").sum())
            st.html(f'<div class="dq-chip-bar"><span>Chờ: {p_cnt}</span><span>|</span><span>Duyệt: {a_cnt}</span><span>|</span><span>Từ chối: {r_cnt}</span></div>')
            vis = props.loc[props["status"] == "pending"] if st.toggle("Chỉ hiện chờ duyệt", value=True, key="drawer_review_pending_only") else props
            if vis.empty:
                st.success("Tất cả đề xuất của lần chạy mới nhất đã được xử lý.")
            else:
                idx = vis.set_index("group_id")
                sel = st.selectbox("Chọn đề xuất", idx.index.tolist(), format_func=lambda g: f"{idx.loc[g, 'rule_id']} · {idx.loc[g, 'table_name']} · {int(idx.loc[g, 'issue_count']):,} · [{_STATUS_VI.get(str(idx.loc[g, 'status']), str(idx.loc[g, 'status']))}]", key="drawer_review_selected_group")
                if sel in idx.index:
                    prop = idx.loc[sel]
                    st.write(str(prop["recommendation"]))
                    sql_prev = prop.get("sql_preview")
                    if sql_prev and pd.notna(sql_prev) and str(sql_prev).strip():
                        with st.expander("Xem trước SQL sửa lỗi", expanded=False):
                            st.code(str(sql_prev), language="sql")
                            st.caption("SQL tham khảo - luồng thực thi sửa lỗi sẽ tích hợp ở bước tiếp theo.")
                    else:
                        st.caption("Cần đối chiếu hồ sơ nguồn trước khi lập lệnh sửa.")

                    if str(prop["status"]) == "pending":
                        st.session_state.setdefault("drawer_reviewer", "bacsi01")
                        reviewer = st.text_input("Người duyệt", key="drawer_reviewer")
                        can_ok = bool(reviewer.strip())
                        b1, b2 = st.columns(2, gap="small")
                        ok_btn = b1.button("Duyệt", key=f"drawer_approve_{latest_id}_{sel}", type="primary", disabled=not can_ok, **stretch)
                        rej_btn = b2.button("Từ chối", key=f"drawer_reject_{latest_id}_{sel}", disabled=not can_ok, **stretch)
                        if ok_btn or rej_btn:
                            try:
                                saved = review_proposal(engine, latest_id, sel, reviewer.strip(), "approved" if ok_btn else "rejected")
                            except Exception as exc:
                                st.error(f"Lưu quyết định thất bại: {exc}")
                            else:
                                if saved:
                                    act = "đã duyệt" if ok_btn else "đã từ chối"
                                    log_event(engine, f"Người duyệt '{reviewer.strip()}' {act} đề xuất {prop['rule_id']} ({prop['table_name']}).", level="INFO", source="review", run_id=latest_id)
                                    st.toast(f"Đã ghi nhận: {act} {prop['rule_id']}.")
                                else:
                                    st.warning("Đề xuất đã được xử lý trước đó hoặc không còn hợp lệ.")
                                st.rerun()
                    else:
                        st.caption(f"Trạng thái: **{_STATUS_VI.get(str(prop['status']), str(prop['status']))}** · Người duyệt: `{prop.get('reviewer') or '-'}`")

        st.divider()
        st.markdown("**Cổng Gold & Phát hành**")
        st.session_state.setdefault(GOLD_THRESHOLD_KEY, DEFAULT_GOLD_THRESHOLD)
        threshold = int(st.number_input("Ngưỡng đạt Gold (%)", min_value=0, max_value=100, step=1, key=GOLD_THRESHOLD_KEY))
        gate = overview.get("gold_gate")
        if gate:
            pct, elig, total = float(gate.get("percent", 0.0) or 0.0), int(gate.get("eligible", 0) or 0), int(gate.get("total", 0) or 0)
            pill = '<span class="dq-badge dq-badge-info">Đã phát hành</span>' if gate.get("published") else ('<span class="dq-badge dq-badge-ok">Đạt ngưỡng</span>' if gate.get("passed") else '<span class="dq-badge dq-badge-warn">Chưa đạt</span>')
            st.html(f'<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.35rem;"><span style="font-size:0.84rem;font-weight:600;">{elig:,} / {total:,} BN sạch</span>{pill}</div>')
            st.progress(min(max(pct / 100.0, 0.0), 1.0))
            st.caption(f"Tỷ lệ đạt: **{pct:.1f}%** (ngưỡng: **{threshold}%**)")
        else:
            st.caption("Chưa có lần kiểm tra hoàn tất cho tập dữ liệu CDM hiện tại.")

        if st.button("Phát hành Gold", key="drawer_gold_publish_btn", type="primary", disabled=not (gate and gate.get("passed") and not gate.get("published")), **stretch):
            try:
                rel = publish_gold(engine, gate["run_id"], threshold)
            except Exception as exc:
                st.error(f"Phát hành Gold thất bại: {exc}")
            else:
                log_event(engine, f"Đã phát hành Gold snapshot từ Run {rel['run_id'][:8]} ({rel['eligible']:,}/{rel['total']:,} BN, ngưỡng {threshold}%).", level="INFO", source="gold", run_id=rel["run_id"])
                st.toast("Đã phát hành Gold snapshot thành công.")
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
