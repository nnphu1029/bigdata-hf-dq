"""Streamlit dashboard for monitoring DQ pipeline runs and findings.

Start locally with: streamlit run apps/app.py
The dashboard is intended for an authenticated internal environment. It never
edits OMOP records and never auto-applies proposed data corrections.
"""
from __future__ import annotations

import json
from pathlib import Path
from time import monotonic

import pandas as pd
import plotly.express as px
import streamlit as st

from hf_omop_demo.dashboard_data import (
    get_issues,
    get_issue_groups,
    get_quality_metrics,
    get_rule_summaries,
    get_run_history,
    get_issue_breakdowns,
)
from hf_omop_demo.db import ROOT, get_engine
from hf_omop_demo.pipeline import measure_demo_silver, run_pipeline


@st.cache_resource
def database_engine():
    """Reuse one SQLAlchemy pool for the current Streamlit process."""
    return get_engine()


def _read_json(value):
    if not value:
        return {}
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {"raw": str(value)}


def _load_runs(engine) -> pd.DataFrame:
    return get_run_history(engine)


def render_overview(engine, run_id: str, selected_run: pd.Series, *, gold_threshold=None, gold_gate=None) -> None:
    """Render run-level KPIs, issue distribution and input table volumes."""
    input_counts = _read_json(selected_run.get("input_counts_json"))
    severity_breakdown, engine_breakdown, issue_totals = get_issue_breakdowns(engine, run_id)

    severity_counts = (
        dict(zip(severity_breakdown["severity"], severity_breakdown["issue_count"]))
        if not severity_breakdown.empty else {}
    )
    error_count = int(severity_counts.get("ERROR", 0))
    warning_count = int(severity_counts.get("WARNING", 0))
    review_count = int(severity_counts.get("REVIEW", 0))
    info_count = int(severity_counts.get("INFO", 0))

    columns = st.columns(7 if gold_threshold is not None else 6)
    columns[0].metric("Trạng thái pipeline", str(selected_run["status"]))
    columns[1].metric("Tổng vấn đề", f"{issue_totals['total']:,}")
    columns[2].metric("Lỗi", f"{error_count:,}")
    columns[3].metric("Cảnh báo", f"{warning_count:,}")
    columns[4].metric("Chờ rà soát", f"{review_count:,}")
    columns[5].metric("Thông tin", f"{info_count:,}")
    if gold_threshold is not None:
        status = "—" if not gold_gate else ("Đạt" if gold_gate["passed"] else "Chưa đạt")
        columns[6].metric("Ngưỡng Gold", status)
        if gold_gate:
            columns[6].caption(f"{gold_gate['percent']:.1f}% / {gold_threshold}%")

    left, right = st.columns(2)
    with left:
        st.subheader("Khối lượng dữ liệu đầu vào")
        if input_counts:
            counts_df = pd.DataFrame(
                [{"table": table.upper(), "rows": int(count)} for table, count in input_counts.items()]
            )
            st.bar_chart(counts_df.set_index("table"), y="rows")
        else:
            st.info("Lần chạy này chưa có metadata về số lượng bản ghi đầu vào.")

    with right:
        st.subheader("Vấn đề theo mức độ")
        if not severity_breakdown.empty:
            severity_df = severity_breakdown.rename(columns={"issue_count": "findings"})
            figure = px.pie(severity_df, names="severity", values="findings", hole=0.55)
            figure.update_layout(margin=dict(l=8, r=8, t=8, b=8), legend_title_text="Mức độ")
            st.plotly_chart(figure, use_container_width=True)
        else:
            st.success("Lần chạy này không phát hiện vấn đề.")

    st.subheader("Vấn đề theo bộ phát hiện")
    if not engine_breakdown.empty:
        by_engine = engine_breakdown.rename(columns={"issue_count": "findings"})
        st.bar_chart(by_engine.set_index("engine"), y="findings")
    else:
        st.info("Chưa có bản ghi vấn đề.")

def render_issue_explorer(engine, run_id: str) -> None:
    """Provide filters and a record-level evidence viewer."""
    all_issues = get_issues(engine, run_id, limit=10000)
    if all_issues.empty:
        st.success("Lần chạy được chọn không có vấn đề.")
        return

    filter_cols = st.columns(4)
    severities = sorted(all_issues["severity"].dropna().unique().tolist())
    selected_severities = filter_cols[0].multiselect(
        "Mức độ", severities, default=severities, key="issue_severity"
    )
    tables = ["All"] + sorted(all_issues["table_name"].dropna().unique().tolist())
    selected_table = filter_cols[1].selectbox("Bảng CDM", tables, key="issue_table")
    rules = ["All"] + sorted(all_issues["rule_id"].dropna().unique().tolist())
    selected_rule = filter_cols[2].selectbox("Quy tắc", rules, key="issue_rule")
    search_text = filter_cols[3].text_input("Tìm mã bản ghi/bằng chứng", key="issue_search")

    filtered = get_issues(
        engine,
        run_id,
        severity=selected_severities,
        table_name=selected_table,
        rule_id=selected_rule,
        search_text=search_text,
        limit=10000,
    )
    st.caption(f"Hiển thị tối đa 10.000 vấn đề phù hợp (đã tải: {len(filtered):,}). Bảng kết quả chỉ đọc.")
    if filtered.empty:
        st.info("Không có vấn đề phù hợp với bộ lọc hiện tại.")
        return

    display_columns = [
        "severity", "category", "rule_id", "table_name", "record_id",
        "person_id", "event_timestamp", "engine",
    ]
    st.dataframe(filtered[display_columns], use_container_width=True, hide_index=True)

    selected_issue = st.selectbox(
        "Xem bằng chứng của vấn đề",
        filtered["issue_id"].tolist(),
        format_func=lambda issue_id: (
            filtered.loc[filtered["issue_id"] == issue_id, "rule_id"].iloc[0]
            + " · "
            + str(filtered.loc[filtered["issue_id"] == issue_id, "record_id"].iloc[0])
        ),
        key="selected_issue_id",
    )
    evidence_row = filtered.loc[filtered["issue_id"] == selected_issue].iloc[0]
    st.markdown("**Evidence payload**")
    st.json(_read_json(evidence_row["evidence_json"]), expanded=True)
    st.caption(
        "Một cảnh báo là tín hiệu để data steward xem xét. Dashboard không "
        "chỉnh sửa các bản ghi OMOP nguồn."
    )


def render_data_profile(engine, run_id: str) -> None:
    """Show completeness metrics for all fields of the four selected tables."""
    metrics = get_quality_metrics(engine, run_id)
    if metrics.empty:
        st.info("Lần chạy này chưa lưu thống kê mức độ đầy đủ của trường.")
        return

    table_filter = st.selectbox(
        "Chọn bảng", ["All"] + sorted(metrics["table_name"].unique().tolist()),
        key="profile_table",
    )
    visible = metrics if table_filter == "All" else metrics[metrics["table_name"] == table_filter]
    visible = visible.copy()
    visible["missing_rate_pct"] = (visible["missing_rate"] * 100).round(2)
    st.dataframe(
        visible[["table_name", "field_name", "row_count", "missing_count", "missing_rate_pct"]],
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        "NULL chỉ là thống kê mô tả. Trường OMOP tùy chọn có thể hợp lệ khi để NULL; "
        "tỷ lệ thiếu không tự động đồng nghĩa với lỗi."
    )


def render_models(engine, run_id: str, selected_run: pd.Series) -> None:
    """Display IQR/PSI summaries and Isolation Forest patient-year scores."""
    output_path = selected_run.get("output_path")
    if not output_path:
        st.info("Lần chạy này chưa đăng ký thư mục đầu ra.")
        return
    phase3_dir = Path(output_path) / "phase3"

    iqr_path = phase3_dir / "iqr_summary.parquet"
    psi_path = phase3_dir / "psi_summary.parquet"
    scores_path = phase3_dir / "isolation_forest_scores.parquet"

    tabs = st.tabs(["IQR", "PSI", "Isolation Forest"])
    with tabs[0]:
        if iqr_path.exists():
            frame = pd.read_parquet(iqr_path)
            if not frame.empty:
                st.dataframe(frame, use_container_width=True, hide_index=True)
            else:
                st.info("Không có nhóm IQR đủ số quan sát ở cả kỳ tham chiếu và kỳ hiện tại.")
        else:
            st.info("Lần chạy này không có kết quả IQR.")
    with tabs[1]:
        if psi_path.exists():
            frame = pd.read_parquet(psi_path)
            if not frame.empty:
                st.dataframe(frame, use_container_width=True, hide_index=True)
                st.caption("PSI phản ánh thay đổi phân phối ở cấp quần thể, không phải lỗi của một bản ghi.")
            else:
                st.info("Không có nhóm PSI đạt cỡ mẫu tối thiểu.")
        else:
            st.info("Lần chạy này không có kết quả PSI.")
    with tabs[2]:
        if scores_path.exists():
            frame = pd.read_parquet(scores_path)
            if not frame.empty:
                st.dataframe(frame.sort_values("anomaly_score"), use_container_width=True, hide_index=True)
            else:
                st.info("Không tạo được điểm bất thường theo người-năm.")
        else:
            st.info("Isolation Forest bị bỏ qua hoặc không có tệp mô hình.")


def render_rule_catalog(engine, run_id: str) -> None:
    """Show rule execution counts alongside their descriptions and categories."""
    catalog = pd.read_csv(ROOT / "rules" / "rule_catalog.csv")
    run_rules = get_rule_summaries(engine, run_id)
    if not run_rules.empty:
        catalog = catalog.merge(
            run_rules[["rule_id", "issue_count", "duration_ms"]],
            on="rule_id", how="left",
        )
    else:
        catalog["issue_count"] = 0
        catalog["duration_ms"] = None
    st.dataframe(catalog, use_container_width=True, hide_index=True)


def render_dashboard(*, show_run_button=True, report=print, demo_actions=False) -> None:
    st.title("Giám sát chất lượng dữ liệu · Đăng ký suy tim")
    st.caption("Theo dõi lịch sử chạy, quy tắc SQL, completeness và cảnh báo thống kê/ML.")
    st.caption("OMOP CDM 5.4 subset · PostgreSQL · Custom SQL · IQR · PSI · Isolation Forest")
    if demo_actions:
        import ingestion_tab

        generate_action, send_action, run_action, gold_action = st.columns([1, 1.2, 2.8, 1.2])
        if generate_action.button("Sinh dữ liệu", use_container_width=True):
            ingestion_tab.generate(cdm=True, report=report)
        if send_action.button(
            "Gửi và chuẩn hóa", disabled="cdm_dataset" not in st.session_state,
            help="Nạp lô hiện tại vào Bronze và thay dữ liệu CDM do demo này tạo.",
            use_container_width=True,
        ):
            if ingestion_tab.send(cdm=True, report=report):
                st.success("Đã gửi và chuẩn hóa dữ liệu OMOP.")
    else:
        run_action = st

    connection_error = None
    try:
        engine = database_engine()
        with engine.connect() as connection:
            initialized = connection.exec_driver_sql(
                "SELECT to_regclass('analytics.dq_run') IS NOT NULL"
            ).scalar_one()
    except Exception as exc:
        connection_error = exc
        initialized = False

    incoming = st.session_state.get("cdm_ingestion")
    pending_batch = demo_actions and bool(st.session_state.get("cdm_dataset_pending"))
    run_clicked = show_run_button and run_action.button(
        "Kiểm tra lỗi & gửi đề xuất" if demo_actions else "Chạy pipeline",
        use_container_width=True,
        disabled=not initialized or pending_batch or bool(incoming and not incoming["silver_ready"]),
    )
    if demo_actions:
        cleared = st.session_state.pop("demo_clear_notice", None)
        if cleared:
            st.success(cleared)
        released = st.session_state.pop("omop_gold_notice", None)
        if released:
            st.success(released)

    if connection_error is not None:
        st.error(f"Không thể kết nối PostgreSQL: {connection_error}")
        return
    if not initialized:
        st.info("Chưa khởi tạo bảng theo dõi OMOP. Chạy `python scripts/init_database.py` để khởi tạo.")

    ready = initialized and not pending_batch and not (incoming and not incoming["silver_ready"])
    if demo_actions:
        secondary_actions = st.container(key="workspace-secondary-actions")
        refresh_slot, clear_slot = secondary_actions.columns(2, gap="small")
        st.session_state.setdefault("omop_gold_threshold", 90)
        with clear_slot.popover("Xóa dữ liệu demo"):
            st.caption("Xóa dữ liệu demo đã nạp ở Bronze, Silver/OMOP và Gold, cùng bản xem trước trong phiên.")
            if st.button("Xác nhận xóa", type="primary"):
                clear_dashboard_demo(engine, report)
    else:
        refresh_slot = st
    with refresh_slot.popover("⚙ Cài đặt làm mới"):
        auto_refresh = st.checkbox(
            "Tự động đo lại và làm mới biểu đồ" if demo_actions else "Tự động làm mới biểu đồ",
            value=True, key="dashboard_auto_refresh",
        )
        interval_seconds = st.number_input(
            "Chu kỳ làm mới (giây)",
            min_value=5, value=60, step=5,
            disabled=not auto_refresh, key="dashboard_refresh_seconds",
        )
        refresh_clicked = st.button("Làm mới ngay", disabled=not ready)
        if demo_actions:
            st.caption("Chạy lại luật và ML trên Silver để cập nhật số liệu khi Màn hình chính đang mở.")
            st.number_input(
                "Ngưỡng lên Gold (%)", min_value=0, max_value=100, step=1, key="omop_gold_threshold",
                help="Tỷ lệ người trong lô không có phát hiện gắn cá nhân, trừ mức INFO.",
            )

    scheduled = False
    schedule_enabled = demo_actions and ready and auto_refresh
    if schedule_enabled:
        now = monotonic()
        schedule = st.session_state.get("dashboard_check_schedule")
        if not schedule or schedule[0] != interval_seconds:
            schedule = (interval_seconds, now + interval_seconds)
            st.session_state["dashboard_check_schedule"] = schedule
        scheduled = now >= schedule[1] and not (run_clicked or refresh_clicked)
    else:
        st.session_state.pop("dashboard_check_schedule", None)

    if run_clicked or scheduled or (demo_actions and refresh_clicked and ready):
        with st.spinner("Đang kiểm tra schema, chạy luật SQL và phát hiện bất thường..."):
            try:
                if demo_actions and run_clicked:
                    from agent.cdm_stub import run_demo_check

                    checked = run_demo_check(engine, run_pipeline, report=report)
                    if checked:
                        result, count = checked
                        report(f"Agent stub đã cập nhật {count:,} đề xuất OMOP.")
                        st.success(f"Đã cập nhật {count:,} đề xuất. Xem phần Phê duyệt đề xuất ở cuối trang.")
                    else:
                        result = None
                        st.info("Đang có một lần kiểm tra Silver khác.")
                elif demo_actions:
                    result = measure_demo_silver(
                        engine, report=report, interval_seconds=interval_seconds if scheduled else None,
                    )
                    if result:
                        report("Đã đo lại chất lượng Silver để cập nhật biểu đồ.")
                    elif refresh_clicked:
                        st.info("Cần có lô Silver đã chuẩn hóa và chờ lần đo đang chạy kết thúc.")
                else:
                    result = run_pipeline(engine, report=report)
                if result:
                    st.success(f"Đã hoàn thành · {result['total_issues']:,} vấn đề · run ID {result['run_id']}")
            except Exception as exc:
                report(f"Lỗi chạy pipeline: {exc}")
                st.error(f"Pipeline thất bại: {type(exc).__name__}: {exc}")
            finally:
                if schedule_enabled:
                    st.session_state["dashboard_check_schedule"] = (interval_seconds, monotonic() + interval_seconds)

    if demo_actions:
        if ready:
            render_gold_actions(engine, gold_action, report)
            render_dashboard_results(engine, demo_only=True)
        else:
            gold_action.button("Duyệt lên Gold", disabled=True, use_container_width=True)
        if schedule_enabled:
            st.fragment(tick_demo_check, run_every=interval_seconds)()
    elif ready:
        st.fragment(render_dashboard_results, run_every=interval_seconds if auto_refresh else None)(engine)


def tick_demo_check():
    """Have the main page refresh the dashboard, review queue and log together."""
    if monotonic() >= st.session_state["dashboard_check_schedule"][1]:
        st.rerun()


def clear_dashboard_demo(engine, report):
    from hf_omop_demo.demo_cleanup import clear_demo_stores

    try:
        clear_demo_stores(engine)
    except Exception as exc:
        report(f"Xóa dữ liệu demo thất bại: {exc}")
        st.error(f"Xóa dữ liệu demo thất bại: {exc}")
        return
    for key in ("cdm_dataset", "cdm_dataset_pending", "cdm_upload_token", "cdm_bronze_profile",
                "cdm_mapping_spec", "cdm_dry_run", "cdm_ingestion", "cdm_run", "selected_run_id",
                "ds", "ingestion_result", "detection_run", "gold_gate", "gold_check_attempt", "omop_gold_notice"):
        st.session_state.pop(key, None)
    message = "Đã xóa dữ liệu demo ở Bronze, Silver/OMOP và Gold."
    report(message)
    st.session_state["demo_clear_notice"] = message
    st.rerun()


def render_gold_actions(engine, button_slot, report):
    from hf_omop_demo.gold import assess, publish

    threshold = st.session_state["omop_gold_threshold"]
    gate = None
    try:
        with engine.connect() as conn:
            gate = assess(conn, threshold)
    except Exception as exc:
        st.error(f"Không thể tính điều kiện Gold: {exc}")

    if button_slot.button("Duyệt lên Gold", use_container_width=True,
                          disabled=not gate or not gate["passed"] or gate["published"]):
        try:
            released = publish(engine, gate["run_id"], threshold)
        except Exception as exc:
            st.error(f"Phát hành Gold thất bại: {exc}")
        else:
            message = f"Đã phát hành dữ liệu của {released['eligible']:,} người vào Gold."
            report(message)
            st.session_state["omop_gold_notice"] = message
            st.rerun()


def render_dashboard_results(engine, *, demo_only=False) -> None:
    try:
        if demo_only:
            from hf_omop_demo.gold import demo_revision

            with engine.connect() as conn:
                revision = demo_revision(conn)
            if not revision:
                return
        runs = _load_runs(engine)
    except Exception as exc:
        st.error(f"Không thể đọc lịch sử pipeline: {exc}")
        return

    if demo_only and not runs.empty:
        runs = runs[runs["summary_json"].map(
            lambda value: (_read_json(value) or {}).get("demo_revision") == revision
        )]
    if runs.empty:
        if demo_only:
            return
        st.info("Chưa có lần chạy nào. Hãy nạp dữ liệu demo hoặc dữ liệu OMOP, sau đó chạy pipeline.")
        return

    run_ids = runs["run_id"].astype(str).tolist()
    run_kind = {
        str(run.run_id): "Đo biểu đồ"
        for run in runs.itertuples()
        if (_read_json(run.summary_json) or {}).get("purpose") == "measurement"
    }
    choice = st.selectbox(
        "Lần chạy pipeline",
        [None, *run_ids],
        format_func=lambda value: (
            "Mới nhất" if value is None else f"{value[:8]} · "
            f"{run_kind.get(value, 'Kiểm tra')} · "
            f"{runs.loc[runs['run_id'].astype(str) == value, 'status'].iloc[0]} · "
            f"{runs.loc[runs['run_id'].astype(str) == value, 'started_at'].iloc[0]}"
        ),
        key="selected_run_id",
    )
    selected_run_id = choice or run_ids[0]
    selected_run = runs.loc[runs["run_id"].astype(str) == selected_run_id].iloc[0]

    if selected_run["status"] == "FAILED":
        st.error(f"Lần chạy thất bại: {selected_run.get('error_message')}")

    tabs = st.tabs(["Tổng quan", "Danh sách vấn đề", "Hồ sơ dữ liệu", "Mô hình", "Quy tắc & lịch sử"])
    with tabs[0]:
        threshold = st.session_state.get("omop_gold_threshold") if demo_only else None
        gate = None
        if threshold is not None:
            from hf_omop_demo.gold import assess

            with engine.connect() as conn:
                current_gate = assess(conn, threshold)
            if current_gate and (choice is None or current_gate["run_id"] == selected_run_id):
                gate = current_gate
        render_overview(engine, selected_run_id, selected_run, gold_threshold=threshold, gold_gate=gate)
    with tabs[1]:
        render_issue_explorer(engine, selected_run_id)
    with tabs[2]:
        render_data_profile(engine, selected_run_id)
    with tabs[3]:
        render_models(engine, selected_run_id, selected_run)
    with tabs[4]:
        st.subheader("Danh mục quy tắc và kết quả thực thi")
        render_rule_catalog(engine, selected_run_id)
        st.subheader("Các lần chạy gần đây")
        history = runs.copy()
        history["run_id"] = history["run_id"].astype(str)
        st.dataframe(
            history[["run_id", "status", "started_at", "finished_at", "output_path", "error_message"]],
            use_container_width=True,
            hide_index=True,
        )
        groups = get_issue_groups(engine, selected_run_id)
        st.subheader("Nhóm vấn đề")
        if groups.empty:
            st.info("Chưa có nhóm vấn đề.")
        else:
            st.dataframe(groups, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    st.set_page_config(
        page_title="Heart Failure Registry · Data Quality",
        page_icon="🫀",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    render_dashboard()
