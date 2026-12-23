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
from apps.components.ui_style import format_ts_vn, render_log_console, render_stepper, st_stretch_kwargs, style_chart
from apps.components.workflow import next_step, render_job_progress, start_check
from apps.views.drawers import render_review_drawer, render_rules_drawer
from hf_omop_demo.dashboard_data import get_issues, get_quality_metrics, get_rule_summaries
from hf_omop_demo.demo_cleanup import clear_demo_stores
from hf_omop_demo.ui_backend import (
    clear_events, ensure_ui_tables, get_job_status, get_pipeline_overview,
    get_recent_events, log_event,
)

_SEV_ORDER = ("ERROR", "WARNING", "REVIEW", "INFO")
_SEV_COLORS = {"ERROR": "#e65762", "WARNING": "#e99a23", "REVIEW": "#5186e5", "INFO": "#6b7280"}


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
        st.session_state.pop("selected_run_id", None)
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
        st4, m4 = (("done", f"{int(summary.get('total_issues', 0) or 0):,} phát hiện") if r_st == "COMPLETED" else ("running", "Đang chạy...") if r_st == "RUNNING" else ("error", "Thất bại"))
        s4 = {"label": "4. Kiểm tra DQ", "status": st4, "metric": m4, "sub": sub4}
    else:
        s4 = {"label": "4. Kiểm tra DQ", "status": "pending", "metric": "Chưa chạy", "sub": "Nhấn ▶ Kiểm tra"}

    p_tot = int(props.get("total", 0) or 0)
    p_app = int(props.get("approved", 0) or 0)
    p_acc = int(props.get("accepted_risk", 0) or 0)
    p_rej = int(props.get("rejected", 0) or 0)
    p_pen = int(props.get("pending", 0) or 0)
    p_done = p_app + p_acc + p_rej
    s5 = (
        {"label": "5. Duyệt", "status": "pending", "metric": "Chưa có", "sub": "Chờ đề xuất DQ"}
        if p_tot == 0 else
        {"label": "5. Duyệt", "status": "done" if p_pen == 0 else "warning", "metric": f"{p_done}/{p_tot} đã rà soát", "sub": f"{p_pen} chờ duyệt" if p_pen else (f"{p_app} áp dụng · {p_acc} giữ nguyên" if p_acc else "Đã rà soát hết")}
    )
    if overview.get("registry_pending"):
        s6 = {"label": "6. Gold", "status": "warning", "metric": "Tạm khóa", "sub": "Chờ duyệt phương án"}
    elif overview.get("has_post_dq_changes"):
        s6 = {"label": "6. Gold", "status": "warning", "metric": "Tạm khóa", "sub": "Cần chạy lại DQ"}
    elif gate:
        pct, elig = float(gate.get("percent", 0.0) or 0.0), int(gate.get("eligible", 0) or 0)
        s6 = {"label": "6. Gold", "status": "done", "metric": f"Đã phát hành ({elig:,})", "sub": f"{pct:.1f}% / {threshold}%"} if gate.get("published") else ({"label": "6. Gold", "status": "done", "metric": f"{pct:.1f}% / {threshold}%", "sub": "Đạt · sẵn sàng phát hành"} if gate.get("passed") else {"label": "6. Gold", "status": "warning", "metric": f"{pct:.1f}% / {threshold}%", "sub": "Chưa đạt ngưỡng Gold"})
    else:
        s6 = {"label": "6. Gold", "status": "pending", "metric": "Chưa đánh giá", "sub": f"Ngưỡng {threshold}%"}
    return [s1, s2, s3, s4, s5, s6]


def _render_admin(c_admin: Any, engine: Engine, runs: pd.DataFrame | None = None, selected_run_id: str | None = None) -> None:
    stretch = st_stretch_kwargs()
    with c_admin.popover("⋯", help="Quản trị & Chọn lần chạy", **stretch):
        st.markdown("**Quản trị Dashboard**")
        if runs is not None and not runs.empty:
            run_ids = [str(r) for r in runs["run_id"].tolist()]
            meta = {str(r["run_id"]): f"{str(r['run_id'])[:8]} · {r['status']}" for r in runs.to_dict("records")}
            selector = f"dash_admin_run_selector_{run_ids[0]}"

            def select_history() -> None:
                st.session_state["selected_run_id"] = st.session_state[selector]

            if st.session_state.get(selector) != selected_run_id:
                st.session_state[selector] = selected_run_id
            st.selectbox("Chọn lần kiểm tra", run_ids, format_func=lambda rid: f"Mới nhất ({meta[rid]})" if rid == run_ids[0] else meta[rid],
                         key=selector, on_change=select_history, disabled=get_job_status()["state"] == "running")
            st.divider()
        if st.button("Xóa nhật ký", key="dash_admin_clear_logs", **stretch):
            clear_events(engine)
            st.toast("Đã xóa nhật ký sự kiện.")
            st.rerun()
        confirmed = st.checkbox("Tôi xác nhận xóa toàn bộ Bronze, CDM và Gold", key="dash_confirm_delete")
        if st.button("Xóa dữ liệu demo", key="dash_admin_clear_demo",
                     disabled=not confirmed or get_job_status()["state"] == "running", **stretch):
            try:
                clear_demo_stores(engine)
                reset_demo_session()
                log_event(engine, "Đã xóa toàn bộ dữ liệu demo (Bronze, OMOP CDM và Gold).", level="WARN", source="admin")
            except Exception as exc:
                st.error(f"Xóa dữ liệu demo thất bại: {exc}")
            else:
                st.toast("Đã xóa toàn bộ dữ liệu demo.")
                st.rerun()


def _open_review(review_page: Any, *, gold: bool = False) -> None:
    if review_page is not None:
        open_drawer(None)
        st.session_state["review_open_gold"] = gold
        st.switch_page(review_page)
    else:
        open_drawer("review")
        st.rerun()


def _render_next_step(engine: Engine, overview: dict[str, Any], review_page: Any) -> None:
    job = overview.get("job_status") or {}
    if job.get("state") == "running":
        render_job_progress()
        return
    action, message, label = next_step(overview)
    if job.get("state") == "failed":
        st.error(f"Kiểm tra thất bại. {job.get('error')}")
        action, message, label = "run", "Kiểm tra nhật ký trước khi thử lại.", "Chạy lại DQ"
    with st.container(border=True, key="dq_next"):
        desc, cta = st.columns([3, 1], vertical_alignment="center")
        desc.markdown(f"**Bước tiếp theo**  \n{message}")
        if cta.button(label, type="primary", key="dash_next_action", **st_stretch_kwargs()):
            if action == "run":
                start_check(engine, "dashboard")
                st.rerun()
            _open_review(review_page, gold=action == "gold")


def _render_topbar(engine: Engine, overview: dict[str, Any], selected_run_id: str | None, review_page: Any) -> None:
    stretch = st_stretch_kwargs()
    is_running = (overview.get("job_status") or {}).get("state") == "running"
    pending, rules_changed, active_drawer, runs = int((overview.get("proposal_counts") or {}).get("pending", 0) or 0), bool(overview.get("rules_changed_since_run")), get_drawer(), overview.get("runs")
    badge = (
        '<span class="dq-badge dq-badge-info">● Đang chạy...</span>' if is_running else
        (f'<span class="dq-badge dq-badge-info">Run {html.escape(selected_run_id[:8])}</span>' if selected_run_id else '<span class="dq-badge">Chưa kiểm tra</span>')
    )
    c_title, c_run, c_rules, c_review, c_admin = st.columns([4.7, 1.15, 1, 1.35, 0.55], gap="small", vertical_alignment="center")
    c_title.html(f'<div class="dq-title" role="heading" aria-level="1"><span>Giám sát chất lượng dữ liệu</span>{badge}</div>')
    if c_run.button("Kiểm tra", icon=":material/play_arrow:", key="dash_topbar_run_dq", disabled=is_running, **stretch):
        ok = start_check(engine, "topbar")
        st.toast("Đã bắt đầu chạy kiểm tra chất lượng dữ liệu." if ok else "Đang có tiến trình kiểm tra khác.")
        st.rerun()
    _render_admin(c_admin, engine, runs, selected_run_id)
    if c_rules.button("Luật •" if rules_changed else "Luật", icon=":material/tune:", key="dash_topbar_rules_btn", type="primary" if active_drawer == "rules" else "secondary", help="Cấu hình luật SQL", **stretch):
        toggle_drawer("rules")
        st.rerun()
    if c_review.button(f"Duyệt ({pending})", icon=":material/fact_check:", key="dash_topbar_review_btn", type="primary" if active_drawer == "review" else "secondary", help="Duyệt đề xuất & phát hành Gold", **stretch):
        _open_review(review_page)


def _render_kpi_cards(overview: dict[str, Any], selected_run_id: str | None, selected_run: dict[str, Any] | None, threshold: int, drawer_open: bool, review_page: Any) -> None:
    stretch = st_stretch_kwargs()
    cdm, cdm_total, trend = overview.get("cdm_counts") or {}, int(overview.get("cdm_total_rows", 0) or 0), overview.get("dq_trend")
    dq_str = "-"
    if selected_run_id and trend is not None and not trend.empty:
        m = trend.loc[trend["run_id"].astype(str) == str(selected_run_id)]
        if not m.empty:
            dq_str = f"{float(m.iloc[0]['dq_score_pct']):.1f}%"
    sev = ((selected_run or {}).get("summary") or {}).get("severity_counts") or {}
    review_cnt = int(sev.get("REVIEW", 0) or 0)
    err_cnt, warn_cnt = int(sev.get("ERROR", 0) or 0), int(sev.get("WARNING", 0) or 0)
    pending, gate = int((overview.get("proposal_counts") or {}).get("pending", 0) or 0), overview.get("gold_gate")
    g_val = ("Đã phát hành" if gate.get("published") else ("Đạt" if gate.get("passed") else "Chưa đạt")) if gate else ("Tạm khóa" if overview.get("has_post_dq_changes") else "Chưa có")
    if overview.get("registry_pending"):
        g_val = "Tạm khóa"
    g_cap = f"{float(gate.get('percent', 0.0) or 0.0):.1f}% / {threshold}%" if gate else f"Ngưỡng {threshold}%"

    cols = list(st.columns(3, gap="small")) + list(st.columns(2, gap="small")) if drawer_open else list(st.columns(5, gap="small"))
    cards = [
        ("Tổng bản ghi CDM", f"{cdm_total:,}", f"{int(cdm.get('person', 0)):,} BN · {int(cdm.get('measurement', 0)):,} phép đo"),
        ("DQ Score", dq_str, "BN sạch, bỏ qua INFO"),
        ("Phát hiện lúc kiểm định" if overview.get("registry_scope") else "Vấn đề mở", f"{err_cnt + warn_cnt + review_cnt:,}", f"ERROR\u00a0{err_cnt:,} · WARN\u00a0{warn_cnt:,} · REVIEW\u00a0{review_cnt:,}"),
        ("Đề xuất chờ duyệt", f"{pending:,}", None),
        ("Cổng Gold", g_val, g_cap),
    ]
    for idx, (col, (label, val, sub)) in enumerate(zip(cols, cards)):
        with col.container(border=True, key=f"dq_kpi_{idx}"):
            st.metric(label, val)
            if idx == 3:
                if st.button("Mở duyệt ↗", key="dash_kpi_open_review", **stretch):
                    _open_review(review_page)
            else:
                st.html(f'<div class="dq-kpi-sub">{html.escape(str(sub))}</div>')


def _render_charts(engine: Engine, overview: dict[str, Any], selected_run_id: str, threshold: int, drawer_open: bool) -> None:
    stretch = st_stretch_kwargs()
    c_left, c_right = (st.container(), st.container()) if drawer_open else st.columns(2, gap="medium")
    with c_left.container(border=True, key="dq_chart_rules"):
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
            style_chart(
                fig_r, barmode="stack", bargap=0.36, height=320,
                margin=dict(l=8, r=20, t=36, b=20),
                yaxis=dict(autorange="reversed", type="category", categoryorder="array",
                           categoryarray=y_order, showgrid=False, tickfont_size=12),
                xaxis=dict(title="Số phát hiện", range=[0, max_val * 1.22]),
            )
            st.plotly_chart(fig_r, **stretch)

    with c_right.container(border=True, key="dq_chart_trend"):
        st.markdown("**Xu hướng DQ Score qua các lần chạy**")
        trend: pd.DataFrame | None = overview.get("dq_trend")
        if trend is None or trend.empty:
            st.info("Chưa có dữ liệu xu hướng DQ Score.")
        else:
            x_labels = [f"#{i + 1} ({ts})" if (ts := format_ts_vn(r.get("started_at"), "%H:%M")) != "--:--" else f"#{i + 1}" for i, r in enumerate(trend.to_dict("records"))]
            fig_t = go.Figure(go.Scatter(x=x_labels, y=trend["dq_score_pct"], mode="lines+markers", name="DQ Score (%)", line=dict(color="#0d9488", width=3), marker=dict(size=10, color="#0d9488"), customdata=trend[["run_id", "total_issues", "duration_s"]].values, hovertemplate="<b>Run %{customdata[0]}</b><br>DQ Score: %{y:.1f}%<br>Tổng vấn đề: %{customdata[1]:,}<br>Thời gian: %{customdata[2]:.2f}s<extra></extra>"))
            if len(trend) == 1:
                fig_t.update_traces(mode="markers+text", texttemplate="%{y:.1f}%", textposition="top center", cliponaxis=False)
            if not overview.get("registry_scope"):
                fig_t.add_hline(y=threshold, line_dash="dash", line_color="#d9962e", annotation_text=f"Ngưỡng Gold ({threshold}%)", annotation_position="top left")
            style_chart(
                fig_t, height=320, margin=dict(l=8, r=16, t=24, b=24),
                xaxis=dict(type="category", title="Lần chạy", showgrid=False),
                yaxis=dict(ticksuffix="%", range=[0, 105]), showlegend=False,
            )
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
    with st.expander("Chi tiết vấn đề, bằng chứng, ML & hồ sơ dữ liệu", icon=":material/search:", expanded=False):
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
    h_l, h_r = st.columns([2.2, 2.8], vertical_alignment="center")
    h_l.html('<div style="display:flex;align-items:center;gap:0.45rem;font-size:0.86rem;font-weight:600;"><span class="dq-step-dot" style="background:#2563eb;animation:dq-pulse 1.5s infinite;"></span><span>● Live · làm mới mỗi 3s</span></div>') if state == "running" else h_l.markdown("**Nhật ký sự kiện DB**")
    levels = h_r.multiselect("Mức log", ["INFO", "WARN", "ERROR"], default=["INFO", "WARN", "ERROR"], key="dash_log_levels", label_visibility="collapsed")
    try:
        events = get_recent_events(engine, limit=200, levels=levels)
    except Exception:
        events = pd.DataFrame()
    render_log_console(events)


def _render_empty_dashboard(engine: Engine, overview: dict[str, Any], pending: bool, ingest_page: Any) -> None:
    title_col, admin_col = st.columns([12, 1], vertical_alignment="center")
    title_col.title("Giám sát chất lượng dữ liệu")
    _render_admin(admin_col, engine)
    with st.container(border=True, key="dq_empty_state"):
        if pending:
            badge, title = "Chờ Harmonize", "Nguồn mới chưa được nạp sang OMOP CDM"
            desc = "Dữ liệu đang ở Bronze. Duyệt ánh xạ và kiểm tra bản xem trước để hoàn tất lần nạp này."
            cta = "Tiếp tục Nạp & Harmonize"
        elif not overview.get("initialized"):
            badge, title = "Chờ khởi tạo", "Chưa khởi tạo bảng theo dõi OMOP"
            desc = "Chạy `python src/scripts/init_database.py` trước khi nạp dữ liệu."
            cta = "Đi tới Nạp & Harmonize"
        else:
            badge, title = "Chờ dữ liệu", "Chưa có dữ liệu trong OMOP CDM"
            desc = "Tải tệp hoặc tạo dữ liệu giả lập. Sau khi nạp vào CDM, bạn sẽ thấy điểm chất lượng, các lỗi và đề xuất sửa tại đây."
            cta = "Đi tới Nạp & Harmonize"
        tone = "warn" if pending else "ok"
        st.html(
            '<div class="dq-empty-icon" aria-hidden="true">'
            '</div>'
            f'<span class="dq-badge dq-badge-{tone}">{badge}</span>'
        )
        st.markdown(f"### {title}")
        if pending and (src := overview.get("source_upload")):
            st.html(f'<div class="dq-source">{html.escape(str(src["source_name"]))} · '
                    f'{int(src["row_count"]):,} dòng × {int(src["column_count"])} cột</div>')
        st.caption(desc)
        steps = ("Chọn nguồn", "Nạp Bronze", "Duyệt mapping", "Nạp CDM")
        current = 3 if pending else 1
        items = "".join(
            f'<li aria-current="{"step" if i == current else "false"}">'
            f'<b>{"✓" if i < current else i}</b>{label}</li>'
            for i, label in enumerate(steps, 1)
        )
        st.html(f'<ol class="dq-route">{items}</ol>')
        if ingest_page is not None and st.button(cta, key="dash_cta_goto_ingest", type="primary", icon=":material/arrow_forward:", icon_position="right"):
            st.switch_page(ingest_page)


def render_dashboard(ingest_page: Any = None, review_page: Any = None) -> None:
    """Render the main Data Quality monitoring dashboard page."""
    try:
        engine = database_engine()
        ensure_ui_tables(engine)
    except Exception as exc:
        st.error(f"Không thể kết nối cơ sở dữ liệu PostgreSQL: {exc}")
        return
    if st.session_state.get(TRIGGER_DQ_KEY, False):
        if start_check(engine, "ingest_auto"):
            st.session_state.pop(TRIGGER_DQ_KEY, None)
    st.session_state.setdefault(GOLD_THRESHOLD_KEY, DEFAULT_GOLD_THRESHOLD)
    threshold = int(st.session_state[GOLD_THRESHOLD_KEY])
    overview = get_pipeline_overview(engine, threshold=threshold)
    has_data = bool(overview.get("initialized")) and int(overview.get("cdm_total_rows", 0) or 0) > 0
    pending_bronze = bool(overview.get("pending_bronze_harmonization"))
    if not has_data or pending_bronze:
        _render_empty_dashboard(engine, overview, pending_bronze, ingest_page)
        return

    selected_run_id, selected_run, latest_run_id = _resolve_selected_run(overview.get("runs"))
    _render_topbar(engine, overview, selected_run_id, review_page)
    _render_next_step(engine, overview, review_page)
    if selected_run_id and latest_run_id and selected_run_id != latest_run_id:
        b_msg, b_btn = st.columns([4.5, 1.3], vertical_alignment="center")
        b_msg.info(f"Đang xem lịch sử Run `{selected_run_id[:8]}`")
        if b_btn.button("Về mới nhất", key="dash_back_to_latest", **st_stretch_kwargs()):
            st.session_state.pop("selected_run_id", None)
            st.rerun()

    active_drawer = get_drawer()
    drawer_open = active_drawer in ("rules", "review")
    if drawer_open:
        main_col, drawer_col = st.columns([3, 2], gap="medium")
        with drawer_col.container(border=True, key="dq_drawer"):
            (render_rules_drawer if active_drawer == "rules" else render_review_drawer)(engine, overview)
    else:
        main_col = st.container()

    with main_col:
        render_stepper(_build_stepper_stages(overview, selected_run, threshold), cols=3 if drawer_open else 6)
        _render_kpi_cards(overview, selected_run_id, selected_run, threshold, drawer_open, review_page)
        if selected_run_id and selected_run and selected_run.get("status") == "COMPLETED":
            _render_charts(engine, overview, selected_run_id, threshold, drawer_open)
        _render_harmonization_card(overview, drawer_open)
        _render_drilldown_expander(engine, selected_run_id, selected_run)
        _render_live_log_panel(engine)
