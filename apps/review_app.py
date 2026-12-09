"""Điểm vào Streamlit cho demo Vietnam Heart Failure Registry."""
import pathlib
import sys
from datetime import datetime, timedelta, timezone
from html import escape

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import streamlit as st

st.set_page_config(
    page_title="Vietnam Heart Failure Registry",
    layout="wide",
)


def render_workspace(title, render_content):
    style = (HERE / "workspace.css").read_text(encoding="utf-8")
    st.html(f"<style>{style}</style>")
    workspace = st.container(key="workspace")
    navigation, content, logs = workspace.columns([0.9, 5, 1.4], gap="small")
    with navigation.container(key="workspace-nav", border=True):
        st.page_link(home_page, label="Màn hình chính")
        st.page_link(ingestion_page, label="Nạp & Harmonize")

    with logs.container(key="workspace-log", border=True):
        st.subheader("Nhật ký xử lý")
        log_output = st.empty()
    entries = st.session_state.setdefault("home_activity", [])

    def show_log():
        if not entries:
            log_output.info("Các bước xử lý sẽ xuất hiện ở đây.")
            return
        rows = []
        for entry in entries:
            timestamp, _, message = entry.partition("  ")
            rows.append(f"<tr><td>{escape(timestamp)}</td><td>{escape(message)}</td></tr>")
        log_output.html(
            '<table class="workspace-log-table"><thead><tr>'
            '<th scope="col">Giờ</th><th scope="col">Nội dung</th>'
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table>"
        )

    def report(message):
        timestamp = datetime.now(timezone(timedelta(hours=7))).strftime("%H:%M:%S")
        entries.append(f"{timestamp}  {message}")
        del entries[:-100]
        show_log()

    show_log()
    with content.container(key="workspace-content", border=True):
        if title:
            st.title(title)
        render_content(report)


def render_home_content(report):
    from apps.app import render_dashboard

    render_dashboard(report=report, demo_actions=True)
    render_review_content(report)


def render_home():
    render_workspace(None, render_home_content)


def render_ingestion_content(report):
    import ingestion_tab

    ingestion_tab.render(cdm=True, report=report)


def render_ingestion():
    render_workspace("Nạp & Harmonize dữ liệu", render_ingestion_content)


def render_review_content(report):
    incoming = st.session_state.get("cdm_ingestion")
    if st.session_state.get("cdm_dataset_pending") or (incoming and not incoming["silver_ready"]):
        return

    from agent.cdm_stub import review_proposal
    from apps.app import database_engine
    from demo_db import safe_query

    runs = safe_query("""
        SELECT r.run_id, r.started_at
        FROM analytics.dq_run r
        JOIN analytics.bronze_demo_load l
          ON (r.summary_json::jsonb ->> 'demo_revision') = (to_jsonb(l) ->> 'revision')
        WHERE r.status = 'COMPLETED'
          AND r.summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
        ORDER BY r.started_at DESC, r.run_id DESC
    """)
    if runs is None or runs.empty:
        return

    latest = runs.iloc[0]["run_id"]
    st.divider()
    st.subheader("Phê duyệt đề xuất")
    run_labels = dict(zip(runs["run_id"], runs["started_at"]))
    selected_run = st.selectbox(
        "Lần kiểm tra để xem đề xuất", [None, *run_labels],
        format_func=lambda run_id: "Mới nhất" if run_id is None else f"{run_id[:8]} · {run_labels[run_id]}",
        key="cdm_review_run_id",
    )
    run_id = selected_run or latest
    proposals = safe_query("""
        SELECT p.run_id, p.group_id, g.rule_id, g.severity, g.table_name,
               g.issue_count, p.recommendation, p.status, p.reviewer, p.reviewed_at,
               to_jsonb(p) ->> 'sql_preview' AS sql_preview
        FROM analytics.cdm_proposal p JOIN analytics.issue_group g USING (run_id, group_id)
        WHERE p.run_id = %s
        ORDER BY (p.status = 'pending') DESC, (to_jsonb(p) ->> 'sql_preview' IS NOT NULL) DESC,
                 g.rule_id, p.group_id
    """, (run_id,))
    if proposals is None or proposals.empty:
        st.info("Lần kiểm tra này chưa có đề xuất.")
        return

    notice = st.session_state.pop("cdm_review_notice", None)
    if notice:
        st.success(notice)
    st.dataframe(
        proposals.drop(columns="sql_preview").assign(**{"Có SQL": proposals["sql_preview"].notna()}),
        hide_index=True,
    )
    if run_id != latest:
        st.caption("Đang xem lịch sử. Chọn Mới nhất để ghi quyết định rà soát.")
    proposals = proposals.set_index("group_id")
    selected = st.selectbox(
        "Chọn đề xuất", proposals.index.tolist(),
        format_func=lambda group: f"{proposals.at[group, 'rule_id']} · {group[:8]}",
        key="cdm_review_selection" if run_id == latest else f"cdm_review_history_{run_id}", index=None,
    )
    if selected not in proposals.index:
        return
    proposal = proposals.loc[selected]
    st.write(proposal["recommendation"])
    if proposal["sql_preview"]:
        st.markdown("**SQL xem trước**")
        st.code(proposal["sql_preview"], language="sql")
    else:
        st.caption("Đề xuất này cần đối chiếu hồ sơ nguồn trước khi lập lệnh sửa.")
    if run_id != latest or proposal["status"] != "pending":
        return
    reviewer = st.text_input("Tên người duyệt", value="bacsi01")
    st.caption("Nút duyệt ghi nhận quyết định rà soát. SQL ở trên dùng để xem trước.")
    approve, reject = st.columns(2)
    approved = approve.button("Duyệt đề xuất", key=f"approve_{run_id}_{selected}", disabled=not reviewer.strip())
    rejected = reject.button("Từ chối đề xuất", key=f"reject_{run_id}_{selected}", disabled=not reviewer.strip())
    if approved or rejected:
        decision = "approved" if approved else "rejected"
        try:
            saved = review_proposal(database_engine(), run_id, selected, reviewer, decision)
        except Exception as exc:
            st.error(f"Lưu quyết định thất bại: {exc}")
        else:
            if saved:
                message = "Đã duyệt đề xuất OMOP." if approved else "Đã từ chối đề xuất OMOP."
            else:
                message = "Đề xuất đã được xử lý hoặc không còn thuộc lần kiểm tra mới nhất."
            report(message)
            st.session_state["cdm_review_notice"] = message
            st.rerun()


home_page = st.Page(render_home, title="Màn hình chính", default=True)
ingestion_page = st.Page(render_ingestion, title="Sinh dữ liệu", url_path="sinh-du-lieu")
st.navigation([home_page, ingestion_page], position="hidden").run()
