"""Main Data Quality monitoring dashboard with dynamic right drawers and live log stream."""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy.engine import Engine

from apps.components.db import database_engine
from apps.components.state import (
    DEFAULT_GOLD_THRESHOLD, GOLD_THRESHOLD_KEY, LAST_GT_ACCURACY_KEY, TRIGGER_DQ_KEY,
    get_drawer, open_drawer, reset_demo_session, toggle_drawer,
)
from apps.components.ui_style import format_ts_vn, render_log_console, render_stepper, st_stretch_kwargs
from apps.views.drawers import render_review_drawer, render_rules_drawer
from hf_omop_demo.dashboard_data import get_issues, get_quality_metrics, get_rule_summaries
from hf_omop_demo.demo_cleanup import clear_demo_stores
from hf_omop_demo.ui_backend import (
    clear_events, ensure_ui_tables, get_job_status, get_pipeline_overview,
    get_recent_events, log_event, start_dq_check_async,
)

_SEV_ORDER = ("ERROR", "WARNING", "REVIEW", "INFO")
_SEV_COLORS = {"ERROR": "#ef4444", "WARNING": "#f59e0b", "REVIEW": "#3b82f6", "INFO": "#6b7280"}


def _safe_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        p = json.loads(raw) if raw else {}
        return p if isinstance(p, dict) else {}
    except (TypeError, ValueError):
        return {}


def _trunc(text: str, limit: int = 26) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _resolve_selected_run(runs: pd.DataFrame) -> tuple[str | None, dict[str, Any] | None, str | None]:
    if runs is None or runs.empty:
        st.session_state.pop("selected_run_id", None)
        return None, None, None
    valid_ids = [str(r) for r in runs["run_id"].tolist()]
    done = runs.loc[runs["status"] == "COMPLETED"]
    latest_id = str(done.iloc[0]["run_id"]) if not done.empty else valid_ids[0]
    cur_id = st.session_state.get("selected_run_id")
    if cur_id not in valid_ids:
        cur_id = latest_id
        st.session_state["selected_run_id"] = cur_id
    match = runs.loc[runs["run_id"].astype(str) == str(cur_id)]
    if match.empty:
        return None, None, latest_id
    row = match.iloc[0].to_dict()
    row["summary"], row["input_counts"] = _safe_json(row.get("summary_json")), _safe_json(row.get("input_counts_json"))
    return str(cur_id), row, latest_id


def _build_stepper_stages(overview: dict[str, Any], selected_run: dict[str, Any] | None, threshold: int) -> list[dict[str, Any]]:
    src = overview.get("source_upload")
    bronze_rows, cdm_total = int(overview.get("bronze_rows", 0) or 0), int(overview.get("cdm_total_rows", 0) or 0)
    harm, job, props, gate = overview.get("latest_harmonization"), overview.get("job_status") or {}, overview.get("proposal_counts") or {}, overview.get("gold_gate")

    s1 = {"label": "1. Nguồn", "status": "done", "metric": str(src["source_name"]), "sub": f"{int(src['row_count']):,} dòng · {int(src['column_count'])} cột"} if src else {"label": "1. Nguồn", "status": "pending", "metric": "Chưa nạp", "sub": "Chờ tải hoặc sinh dữ liệu"}
    s2 = {"label": "2. Bronze", "status": "done" if bronze_rows > 0 else "pending", "metric": f"{bronze_rows:,} dòng", "sub": "bronze.raw_source"}
    lat_ms = ((harm or {}).get("metrics") or {}).get("latency_ms")
    s3 = {"label": "3. OMOP CDM", "status": "done" if cdm_total > 0 else "pending", "metric": f"{cdm_total:,} dòng", "sub": f"4 bảng · Agent {float(lat_ms):.0f} ms" if lat_ms is not None else "4 bảng OMOP"}

    if job.get("state") == "running":
        s4 = {"label": "4. Kiểm tra DQ", "status": "running", "metric": "Đang chạy...", "sub": f"Nguồn: {job.get('trigger_source') or 'ui'}"}
    elif selected_run is not None:
        r_st, summary = str(selected_run.get("status", "")).upper(), selected_run.get("summary") or {}
        total_s = float((summary.get("stage_durations_s") or {}).get("total_s", 0.0) or 0.0)
        if total_s <= 0.0 and pd.notna(selected_run.get("started_at")) and pd.notna(selected_run.get("finished_at")):
            try:
                total_s = max(0.0, float((selected_run["finished_at"] - selected_run["started_at"]).total_seconds()))
            except Exception:
                total_s = 0.0
        sub4 = f"{total_s:.2f}s · {cdm_total / total_s:,.0f} rows/s" if total_s > 0 and cdm_total > 0 else (f"{total_s:.2f}s" if total_s > 0 else f"Run {str(selected_run['run_id'])[:8]}")
        st4, m4 = (("done", f"{int(summary.get('total_issues', 0) or 0):,} vấn đề") if r_st == "COMPLETED" else ("running", "Đang chạy...") if r_st == "RUNNING" else ("error", "Thất bại"))
        s4 = {"label": "4. Kiểm tra DQ", "status": st4, "metric": m4, "sub": sub4}
    else:
        s4 = {"label": "4. Kiểm tra DQ", "status": "pending", "metric": "Chưa chạy", "sub": "Nhấn ▶ Kiểm tra"}

    p_tot, p_app, p_pen = int(props.get("total", 0) or 0), int(props.get("approved", 0) or 0), int(props.get("pending", 0) or 0)
    s5 = {"label": "5. Duyệt", "status": "pending", "metric": "Chưa có", "sub": "Chờ đề xuất DQ"} if p_tot == 0 else {"label": "5. Duyệt", "status": "done" if p_pen == 0 else "warning", "metric": f"{p_app}/{p_tot} đã duyệt", "sub": f"{p_pen} chờ duyệt" if p_pen else "Đã rà soát hết"}
    if gate:
        pct, elig = float(gate.get("percent", 0.0) or 0.0), int(gate.get("eligible", 0) or 0)
        s6 = {"label": "6. Gold", "status": "done", "metric": f"Đã phát hành ({elig:,})", "sub": f"{pct:.1f}% / {threshold}%"} if gate.get("published") else ({"label": "6. Gold", "status": "done", "metric": f"{pct:.1f}% / {threshold}%", "sub": "Đạt · sẵn sàng phát hành"} if gate.get("passed") else {"label": "6. Gold", "status": "warning", "metric": f"{pct:.1f}% / {threshold}%", "sub": "Chưa đạt ngưỡng Gold"})
    else:
        s6 = {"label": "6. Gold", "status": "pending", "metric": "Chưa đánh giá", "sub": f"Ngưỡng {threshold}%"}
    return [s1, s2, s3, s4, s5, s6]


def _render_topbar(engine: Engine, overview: dict[str, Any], selected_run_id: str | None) -> None:
    stretch = st_stretch_kwargs()
    is_running, cdm_total = (overview.get("job_status") or {}).get("state") == "running", int(overview.get("cdm_total_rows", 0) or 0)
    pending, rules_changed, active_drawer, runs = int((overview.get("proposal_counts") or {}).get("pending", 0) or 0), bool(overview.get("rules_changed_since_run")), get_drawer(), overview.get("runs")
    badge = '<span class="dq-badge dq-badge-info" style="margin-left:0.45rem;">● Đang chạy...</span>' if is_running else (f'<span class="dq-badge dq-badge-info" style="margin-left:0.45rem;">Run {html.escape(selected_run_id[:8])}</span>' if selected_run_id else '<span class="dq-badge" style="margin-left:0.45rem;background:rgba(128,128,128,0.14);opacity:0.75;">Chưa có lần chạy</span>')
    c_title, c_run, c_admin, c_rules, c_review = st.columns([3.5, 1.25, 0.55, 1.15, 1.4], gap="small", vertical_alignment="center")
    c_title.html(f'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:0.2rem;"><span style="font-size:1.3rem;font-weight:700;line-height:1.2;">Giám sát chất lượng dữ liệu</span>{badge}</div>')
    if c_run.button("▶ Kiểm tra", key="dash_topbar_run_dq", type="primary", disabled=is_running or cdm_total == 0, **stretch):
        ok = start_dq_check_async(engine, trigger_source="topbar")
        st.toast("Đã bắt đầu chạy kiểm tra chất lượng dữ liệu." if ok else "Đang có tiến trình kiểm tra khác.")
        st.rerun()
    with c_admin.popover("⋯", help="Quản trị & Chọn lần chạy", **stretch):
        st.markdown("**Quản trị Dashboard**")
        if runs is not None and not runs.empty:
            run_ids = [str(r) for r in runs["run_id"].tolist()]
            meta = {str(r["run_id"]): f"{str(r['run_id'])[:8]} · {r['status']}" for r in runs.to_dict("records")}
            chosen = st.selectbox("Chọn lần kiểm tra", run_ids, index=run_ids.index(selected_run_id) if selected_run_id in run_ids else 0, format_func=lambda rid: f"Mới nhất ({meta[rid]})" if rid == run_ids[0] else meta[rid], key="dash_admin_run_selector")
            if chosen != selected_run_id:
                st.session_state["selected_run_id"] = chosen
                st.rerun()
        else:
            st.caption("Chưa có lịch sử lần chạy.")
        st.divider()
        if st.button("Xóa nhật ký", key="dash_admin_clear_logs", **stretch):
            clear_events(engine)
            st.toast("Đã xóa nhật ký sự kiện.")
            st.rerun()
        if st.button("Xóa dữ liệu demo", key="dash_admin_clear_demo", **stretch):
            try:
                clear_demo_stores(engine)
                reset_demo_session()
                log_event(engine, "Đã xóa toàn bộ dữ liệu demo (Bronze, OMOP CDM và Gold).", level="WARN", source="admin")
            except Exception as exc:
                st.error(f"Xóa dữ liệu demo thất bại: {exc}")
            else:
                st.toast("Đã xóa toàn bộ dữ liệu demo.")
                st.rerun()
    if c_rules.button("⚙️ Luật •" if rules_changed else "⚙️ Luật", key="dash_topbar_rules_btn", type="primary" if active_drawer == "rules" else "secondary", help="Cấu hình luật SQL", **stretch):
        toggle_drawer("rules")
        st.rerun()
    if c_review.button(f"✅ Duyệt ({pending})", key="dash_topbar_review_btn", type="primary" if active_drawer == "review" else "secondary", help="Duyệt đề xuất & phát hành Gold", **stretch):
        toggle_drawer("review")
        st.rerun()


def _render_kpi_cards(overview: dict[str, Any], selected_run_id: str | None, selected_run: dict[str, Any] | None, threshold: int, drawer_open: bool) -> None:
    stretch = st_stretch_kwargs()
    cdm, cdm_total, trend = overview.get("cdm_counts") or {}, int(overview.get("cdm_total_rows", 0) or 0), overview.get("dq_trend")
    dq_str = "-"
    if selected_run_id and trend is not None and not trend.empty:
        m = trend.loc[trend["run_id"].astype(str) == str(selected_run_id)]
        if not m.empty:
            dq_str = f"{float(m.iloc[0]['dq_score_pct']):.1f}%"
    sev = ((selected_run or {}).get("summary") or {}).get("severity_counts") or {}
    err_cnt, warn_cnt = int(sev.get("ERROR", 0) or 0), int(sev.get("WARNING", 0) or 0)
    pending, gate = int((overview.get("proposal_counts") or {}).get("pending", 0) or 0), overview.get("gold_gate")
    g_val = ("Đã phát hành" if gate.get("published") else ("Đạt" if gate.get("passed") else "Chưa đạt")) if gate else "Chưa có"
    g_cap = f"{float(gate.get('percent', 0.0) or 0.0):.1f}% / {threshold}%" if gate else f"Ngưỡng {threshold}%"

    cols = list(st.columns(3, gap="small")) + list(st.columns(2, gap="small")) if drawer_open else list(st.columns(5, gap="small"))
    cards = [
        ("Tổng bản ghi CDM", f"{cdm_total:,}", f"person: {int(cdm.get('person', 0)):,} · meas: {int(cdm.get('measurement', 0)):,}"),
        ("DQ Score", dq_str, "% người bệnh sạch (≠ INFO)"),
        ("Vấn đề mở", f"{err_cnt + warn_cnt:,}", f"ERROR: {err_cnt:,} · WARN: {warn_cnt:,}"),
        ("Đề xuất chờ duyệt", f"{pending:,}", None),
        ("Cổng Gold", g_val, g_cap),
    ]
    for idx, (col, (label, val, sub)) in enumerate(zip(cols, cards)):
        with col.container(border=True):
            st.metric(label, val)
            if idx == 3:
                if st.button("Mở duyệt ↗", key="dash_kpi_open_review", **stretch):
                    open_drawer("review")
                    st.rerun()
            else:
                st.html(f'<div class="dq-kpi-sub">{html.escape(str(sub))}</div>')


def _render_charts(engine: Engine, overview: dict[str, Any], selected_run_id: str, threshold: int, drawer_open: bool) -> None:
    stretch = st_stretch_kwargs()
    c_left, c_right = (st.container(), st.container()) if drawer_open else st.columns(2, gap="medium")
    with c_left.container(border=True):
        st.markdown("**Top 10 luật vi phạm**")
        try:
            rule_df = get_rule_summaries(engine, selected_run_id)
        except Exception:
            rule_df = pd.DataFrame()
        if rule_df.empty or (rule_df["issue_count"] <= 0).all():
            st.success("Không phát hiện vi phạm luật nào trong lần chạy này.")
        else:
            top10 = rule_df.loc[rule_df["issue_count"] > 0].sort_values("issue_count", ascending=False).head(10).copy()
            top10["y_lbl"] = top10["rule_id"].astype(str).map(lambda s: _trunc(s, 26))
            y_order, max_val = top10["y_lbl"].tolist(), max(1, int(top10["issue_count"].max()))
            fig_r = go.Figure()
            for sev in _SEV_ORDER:
                sub = top10.loc[top10["severity"].astype(str).str.upper() == sev]
                if not sub.empty:
                    fig_r.add_trace(go.Bar(name=sev, x=sub["issue_count"], y=sub["y_lbl"], orientation="h", marker_color=_SEV_COLORS[sev], text=sub["issue_count"].map(lambda v: f"{int(v):,}"), textposition="outside", cliponaxis=False, customdata=sub[["rule_id", "severity", "category"]].values, hovertemplate="<b>%{customdata[0]}</b><br>Vi phạm: %{x:,}<br>Mức độ: %{customdata[1]} · %{customdata[2]}<extra></extra>"))
            fig_r.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", barmode="stack", height=320, margin=dict(l=8, r=36, t=36, b=20), legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0), yaxis=dict(autorange="reversed", type="category", categoryorder="array", categoryarray=y_order, title=None, automargin=True), xaxis=dict(title="Số phát hiện", range=[0, max_val * 1.22], gridcolor="rgba(128,128,128,0.18)"))
            st.plotly_chart(fig_r, **stretch)

    with c_right.container(border=True):
        st.markdown("**Xu hướng DQ Score qua các lần chạy**")
        trend: pd.DataFrame | None = overview.get("dq_trend")
        if trend is None or trend.empty:
            st.info("Chưa có dữ liệu xu hướng DQ Score.")
        else:
            x_labels = [f"#{i + 1} ({ts})" if (ts := format_ts_vn(r.get("started_at"), "%H:%M")) != "--:--" else f"#{i + 1}" for i, r in enumerate(trend.to_dict("records"))]
            fig_t = go.Figure(go.Scatter(x=x_labels, y=trend["dq_score_pct"], mode="lines+markers", name="DQ Score (%)", line=dict(color="#2563eb", width=2.5), marker=dict(size=8, color="#2563eb"), customdata=trend[["run_id", "total_issues", "duration_s"]].values, hovertemplate="<b>Run %{customdata[0]}</b><br>DQ Score: %{y:.1f}%<br>Tổng vấn đề: %{customdata[1]:,}<br>Thời gian: %{customdata[2]:.2f}s<extra></extra>"))
            fig_t.add_hline(y=threshold, line_dash="dash", line_color="#16a34a", annotation_text=f"Ngưỡng Gold ({threshold}%)", annotation_position="top left")
            fig_t.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=320, margin=dict(l=8, r=16, t=24, b=24), xaxis=dict(type="category", title="Lần chạy", showgrid=False, automargin=True), yaxis=dict(title="DQ Score (%)", range=[0, 105], gridcolor="rgba(128,128,128,0.18)"), showlegend=False)
            st.plotly_chart(fig_t, **stretch)


def _render_harmonization_card(overview: dict[str, Any], drawer_open: bool) -> None:
    harm, gt_acc = overview.get("latest_harmonization"), st.session_state.get(LAST_GT_ACCURACY_KEY)
    if harm is None and gt_acc is None:
        return
    with st.container(border=True):
        st.markdown("**Harmonization Agent (lần nạp gần nhất)**")
        m = (harm or {}).get("metrics") or {}
        mode = (harm or {}).get("mode") or (gt_acc or {}).get("mode") or "-"
        total_cols, sys1, esc = int(m.get("total_columns", 0) or 0), int(m.get("system1_resolved", 0) or 0), int(m.get("escalated_to_llm", 0) or 0)
        esc_rate, lat_ms = float(m.get("escalation_rate", 0.0) or 0.0), float(m.get("latency_ms", 0.0) or 0.0)
        cols = list(st.columns(3, gap="small")) + list(st.columns(2, gap="small")) if drawer_open else list(st.columns(5, gap="small"))
        items = [
            ("Chế độ", str(mode), None), ("Tổng cột", str(total_cols) if total_cols else "-", None),
            ("System-1 / LLM", f"{sys1} / {esc}", f"Escalate {esc_rate * 100:.0f}%"),
            ("Thời gian", f"{lat_ms:.0f} ms" if lat_ms > 0 else "-", None),
            ("Ground Truth Acc", f"{float(gt_acc.get('slot_accuracy', 0.0) or 0.0) * 100:.1f}%" if gt_acc else "N/A", f"{gt_acc.get('matched', 0)}/{gt_acc.get('total', 0)} cột" if gt_acc else None),
        ]
        for col, (lbl, val, delta) in zip(cols, items):
            col.metric(lbl, val, delta=delta, delta_color="off")


def _render_drilldown_expander(engine: Engine, selected_run_id: str | None, selected_run: dict[str, Any] | None) -> None:
    stretch = st_stretch_kwargs()
    with st.expander("🔍 Chi tiết vấn đề, Bằng chứng, ML & Hồ sơ dữ liệu", expanded=False):
        if not selected_run_id or selected_run is None or selected_run.get("status") != "COMPLETED":
            st.info("Chọn một lần kiểm tra đã hoàn tất để xem chi tiết vấn đề và hồ sơ dữ liệu.")
            return
        t_issues, t_ml, t_prof = st.tabs(["Vấn đề & Bằng chứng", "Thống kê & ML (IQR / PSI / IF)", "Hồ sơ thiếu dữ liệu"])

        with t_issues:
            try:
                r_opts = ["All"] + sorted(get_rule_summaries(engine, selected_run_id)["rule_id"].astype(str).unique().tolist())
            except Exception:
                r_opts = ["All"]
            f1, f2, f3, f4 = st.columns([1.4, 1.1, 1.3, 1.5], gap="small")
            sev_f = f1.multiselect("Mức độ", list(_SEV_ORDER), default=["ERROR", "WARNING", "REVIEW"], key="dash_drill_sev")
            tbl_f = f2.selectbox("Bảng", ["All", "PERSON", "CONDITION_OCCURRENCE", "MEASUREMENT", "DRUG_EXPOSURE"], key="dash_drill_table")
            rule_f = f3.selectbox("Luật", r_opts, key="dash_drill_rule")
            search_q = f4.text_input("Tìm kiếm", placeholder="record_id hoặc bằng chứng...", key="dash_drill_search").strip()
            if not sev_f:
                st.info("Chọn ít nhất một mức độ để hiển thị vấn đề.")
            else:
                try:
                    df_iss = get_issues(engine, selected_run_id, severity=sev_f, table_name=tbl_f, rule_id=rule_f, search_text=search_q or None, limit=1000)
                except Exception as exc:
                    st.error(f"Không thể tải danh sách vấn đề: {exc}")
                    df_iss = pd.DataFrame()
                if df_iss.empty:
                    st.info("Không có vấn đề nào khớp bộ lọc.")
                else:
                    st.dataframe(df_iss[["severity", "rule_id", "table_name", "record_id", "person_id", "category", "engine", "event_timestamp"]], hide_index=True, **stretch)
                    lkp = df_iss.set_index("issue_id")
                    sel_iss = st.selectbox("Xem bằng chứng (Evidence JSON)", lkp.index.tolist()[:200], format_func=lambda i: f"{lkp.at[i, 'severity']} · {lkp.at[i, 'rule_id']} · {lkp.at[i, 'table_name']} ({lkp.at[i, 'record_id']})", key="dash_drill_issue_select")
                    if sel_iss in lkp.index:
                        st.json(_safe_json(lkp.at[sel_iss, "evidence_json"]), expanded=True)

        with t_ml:
            out_path = selected_run.get("output_path")
            if not out_path:
                st.info("Lần chạy này chưa lưu đường dẫn kết quả Phase 3.")
            else:
                p3 = Path(str(out_path)) / "phase3"
                specs = (("iqr_summary.parquet", "Không có nhóm IQR đủ cỡ mẫu.", None), ("psi_summary.parquet", "Không có nhóm PSI đạt cỡ mẫu tối thiểu.", None), ("isolation_forest_scores.parquet", "Không tạo được điểm bất thường theo người-năm.", "anomaly_score"))
                for tab, (fname, empty_msg, sort_col) in zip(st.tabs(["IQR", "PSI", "Isolation Forest"]), specs):
                    with tab:
                        fp = p3 / fname
                        df_p = pd.read_parquet(fp) if fp.exists() else None
                        if df_p is None:
                            st.info(f"Không có tệp `{fname}` cho lần chạy này.")
                        elif df_p.empty:
                            st.info(empty_msg)
                        else:
                            st.dataframe(df_p.sort_values(sort_col) if (sort_col and sort_col in df_p.columns) else df_p, hide_index=True, **stretch)

        with t_prof:
            try:
                m_df = get_quality_metrics(engine, selected_run_id)
            except Exception as exc:
                st.error(f"Không thể tải hồ sơ thiếu dữ liệu: {exc}")
                m_df = pd.DataFrame()
            if m_df.empty:
                st.info("Lần chạy này chưa lưu thống kê mức độ đầy đủ của trường.")
            else:
                tbl_c = st.selectbox("Lọc theo bảng", ["All"] + sorted(m_df["table_name"].astype(str).unique().tolist()), key="dash_drill_profile_table")
                vis = (m_df if tbl_c == "All" else m_df.loc[m_df["table_name"] == tbl_c]).copy()
                vis["missing_rate_pct"] = (vis["missing_rate"] * 100.0).round(2)
                st.dataframe(vis[["table_name", "field_name", "row_count", "missing_count", "missing_rate_pct"]], hide_index=True, column_config={"missing_rate_pct": st.column_config.NumberColumn("Tỷ lệ thiếu (%)", format="%.2f%%")}, **stretch)


@st.fragment(run_every=3)
def _render_live_log_panel(engine: Engine) -> None:
    state = get_job_status().get("state")
    if state == "running":
        st.session_state["_dash_was_running"] = True
    elif st.session_state.get("_dash_was_running") and state in ("completed", "failed"):
        st.session_state["_dash_was_running"] = False
        st.rerun(scope="app")
    h_l, h_r = st.columns([2.2, 2.8], vertical_alignment="center")
    h_l.html('<div style="display:flex;align-items:center;gap:0.45rem;font-size:0.86rem;font-weight:600;"><span class="dq-step-dot" style="background:#2563eb;animation:dq-pulse 1.5s infinite;"></span><span>● Live · làm mới mỗi 3s</span></div>') if state == "running" else h_l.markdown("**Nhật ký sự kiện DB**")
    levels = h_r.multiselect("Mức log", ["INFO", "WARN", "ERROR"], default=["INFO", "WARN", "ERROR"], key="dash_log_levels", label_visibility="collapsed")
    try:
        events = get_recent_events(engine, limit=200, levels=levels)
    except Exception:
        events = pd.DataFrame()
    render_log_console(events)


def render_dashboard(ingest_page: Any = None) -> None:
    """Render the main Data Quality monitoring dashboard page."""
    try:
        engine = database_engine()
        ensure_ui_tables(engine)
    except Exception as exc:
        st.error(f"Không thể kết nối cơ sở dữ liệu PostgreSQL: {exc}")
        return
    if st.session_state.pop(TRIGGER_DQ_KEY, False):
        start_dq_check_async(engine, trigger_source="ingest_auto")
    st.session_state.setdefault(GOLD_THRESHOLD_KEY, DEFAULT_GOLD_THRESHOLD)
    threshold = int(st.session_state[GOLD_THRESHOLD_KEY])
    overview = get_pipeline_overview(engine, threshold=threshold)
    selected_run_id, selected_run, latest_run_id = _resolve_selected_run(overview.get("runs"))

    _render_topbar(engine, overview, selected_run_id)
    if selected_run_id and latest_run_id and selected_run_id != latest_run_id:
        b_msg, b_btn = st.columns([4.5, 1.3], vertical_alignment="center")
        b_msg.info(f"Đang xem lịch sử Run `{selected_run_id[:8]}`")
        if b_btn.button("Về mới nhất", key="dash_back_to_latest", **st_stretch_kwargs()):
            st.session_state["selected_run_id"] = latest_run_id
            st.rerun()

    active_drawer = get_drawer()
    drawer_open = active_drawer in ("rules", "review")
    if drawer_open:
        main_col, drawer_col = st.columns([2.85, 1.35], gap="medium")
        with drawer_col.container(border=True):
            (render_rules_drawer if active_drawer == "rules" else render_review_drawer)(engine, overview)
    else:
        main_col = st.container()

    with main_col:
        render_stepper(_build_stepper_stages(overview, selected_run, threshold), cols=3 if drawer_open else 6)
        if not overview.get("initialized") or int(overview.get("cdm_total_rows", 0) or 0) == 0:
            with st.container(border=True):
                c_txt, c_btn = st.columns([3.8, 1.6], vertical_alignment="center")
                c_txt.markdown("**Chưa khởi tạo bảng theo dõi OMOP.** Chạy `python src/scripts/init_database.py` hoặc nạp dữ liệu mẫu." if not overview.get("initialized") else "**Chưa có dữ liệu trong OMOP CDM.** Hãy tải file hoặc sinh nguồn giả lập và chạy Harmonization Agent.")
                if ingest_page is not None and c_btn.button("Đi tới Nạp & Harmonize →", key="dash_cta_goto_ingest", type="primary", **st_stretch_kwargs()):
                    st.switch_page(ingest_page)
        _render_kpi_cards(overview, selected_run_id, selected_run, threshold, drawer_open)
        if selected_run_id and selected_run and selected_run.get("status") == "COMPLETED":
            _render_charts(engine, overview, selected_run_id, threshold, drawer_open)
        _render_harmonization_card(overview, drawer_open)
        _render_drilldown_expander(engine, selected_run_id, selected_run)
        _render_live_log_panel(engine)
