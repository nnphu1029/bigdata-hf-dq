import time
from datetime import datetime, timezone, timedelta

import streamlit as st
from demo_db import safe_query
from pipeline import gold


def render(reviewer, ready):
    if not ready:
        st.info("Hãy hoàn tất bước tạo đề xuất trong phần Phê duyệt đề xuất ở cuối Màn hình chính.")
        return

    controls = st.columns(3)
    auto = controls[0].checkbox("Tự tái kiểm", value=True)
    minutes = controls[1].number_input("Chu kỳ tái kiểm (phút)", min_value=1, value=5, step=1, disabled=not auto)
    minimum = controls[2].number_input("Ngưỡng đủ điều kiện (%)", min_value=0, max_value=100, value=90, step=1)
    st.caption("Ngưỡng áp dụng cho tỷ lệ lượt khám đủ điều kiện trong Silver. Khi đạt, chỉ các lượt đủ điều kiện mới lên Gold.")
    if auto:
        st.caption("Tái kiểm định kỳ khi phiên demo Streamlit còn mở.")
    st.fragment(render_gate, run_every=minutes * 60 if auto else None)(reviewer, minimum, minutes if auto else None)


def render_gate(reviewer, minimum_percent, interval_minutes):
    assess_threshold = getattr(gold, "assess_threshold", None)
    if not callable(assess_threshold):
        st.error("Streamlit đang dùng phiên bản cũ của module Gold. Dừng Streamlit rồi chạy lại src/apps/review_app.py.")
        return

    notice = st.session_state.pop("gold_notice", None)
    if notice:
        getattr(st, notice[0])(notice[1])
    st.markdown(
        "Mỗi lần khám trong Silver có một trạng thái:\n"
        "- **clean**: chưa từng có vấn đề\n"
        "- **corrected**: từng có vấn đề, kiểm tra lại bằng luật và ML không còn phát hiện lỗi\n"
        "- **accepted_with_flag**: còn vấn đề nhưng người duyệt đã xác nhận chấp nhận\n"
        "- **blocked**: còn vấn đề chưa xử lý, **chưa được** lên Gold")
    manual = st.button("Chạy re-check và tính cổng chất lượng", type="primary")
    now = time.monotonic()
    last_attempt = st.session_state.get("gold_check_attempt")
    due = interval_minutes is not None and (
        last_attempt is None or now - last_attempt >= interval_minutes * 60
    )
    if manual or due:
        with st.spinner("Đang chạy lại luật và Isolation Forest trên Silver..."):
            st.session_state["gold_check_attempt"] = now
            st.session_state.pop("gold_gate", None)
            try:
                st.session_state["gold_gate"] = gold.refresh_gate()
                st.session_state["gold_checked_at"] = datetime.now(timezone(timedelta(hours=7)))
                st.session_state.pop("gold_check_error", None)
            except Exception as e:
                st.session_state["gold_check_error"] = str(e)
    if st.session_state.get("gold_check_error"):
        st.error(f"Tái kiểm thất bại: {st.session_state['gold_check_error']}")

    counts = st.session_state.get("gold_gate")
    assessment = assess_threshold(counts or {}, minimum_percent)
    gate = safe_query("""SELECT cs.care_site_name AS benh_vien, g.quality_status, count(*) AS n
                         FROM dq.visit_gate g JOIN silver.care_site cs USING (care_site_id)
                         GROUP BY 1, 2""") if "gold_gate" in st.session_state else None
    if gate is None or gate.empty:
        st.info("Chưa có kết quả tái kiểm cho lượt khám.")
    else:
        checked_at = st.session_state.get("gold_checked_at")
        if checked_at:
            st.caption(f"Tái kiểm gần nhất: {checked_at:%H:%M:%S %d/%m/%Y} (UTC+7)")
        message = f"{assessment['percent']:.2f}% đủ điều kiện · ngưỡng {minimum_percent}%"
        if assessment["passed"]:
            st.success(f"Đạt — {message}")
        else:
            st.warning(f"Chưa đạt — {message}")
        total = int(gate["n"].sum())
        by_status = gate.groupby("quality_status")["n"].sum()
        cols = st.columns(5)
        cols[0].metric("Tổng lần khám", f"{total:,}")
        for c, s in zip(cols[1:], ["clean", "corrected", "accepted_with_flag", "blocked"]):
            c.metric(s, f"{int(by_status.get(s, 0)):,}")
        pivot = gate.pivot_table(index="benh_vien", columns="quality_status", values="n", fill_value=0)
        st.bar_chart(pivot)
        blockers = safe_query("""
            SELECT i.error_type, i.pstatus AS trang_thai_de_xuat, count(DISTINCT i.record_id) AS so_lan_kham
            FROM dq.current_issues i
            WHERE i.pstatus <> 'acknowledged'
              AND i.record_id IN (SELECT record_id FROM dq.visit_gate WHERE quality_status = 'blocked')
            GROUP BY 1, 2 ORDER BY 3 DESC""")
        st.subheader("Điều gì đang chặn các lần khám lên Gold")
        st.dataframe(blockers, use_container_width=True, hide_index=True)
        st.caption("Xử lý các đề xuất ở cuối Màn hình chính, rồi chạy lại re-check.")

    st.subheader("Phát hành lên Gold")
    if gate is None or gate.empty:
        st.info("Hãy chạy re-check trước khi phát hành.")
    else:
        relation = safe_query("SELECT to_regclass('gold.visit_occurrence') IS NOT NULL AS present")
        if relation is not None and relation.iloc[0]["present"]:
            pending = safe_query("""SELECT g.quality_status, count(*) AS n FROM dq.visit_gate g
                WHERE g.quality_status IN %s
                  AND NOT EXISTS (SELECT 1 FROM gold.visit_occurrence gv
                                  WHERE gv.visit_occurrence_id = g.visit_occurrence_id)
                GROUP BY 1""", (gold.ELIGIBLE,))
        else:
            pending = safe_query("""SELECT quality_status, count(*) AS n FROM dq.visit_gate
                WHERE quality_status IN %s GROUP BY 1""", (gold.ELIGIBLE,))
        n_pending = int(pending["n"].sum()) if pending is not None and not pending.empty else 0
        st.metric("Lần khám đủ điều kiện, chưa có trong Gold", f"{n_pending:,}")
        if n_pending:
            st.dataframe(pending, use_container_width=True, hide_index=True)
        note = st.text_input("Ghi chú cho bản phát hành", value="")
        if st.button("Phát hành lên Gold", type="primary",
                     disabled=not assessment["passed"] or n_pending == 0 or not reviewer.strip()):
            try:
                st.session_state.pop("gold_gate", None)
                st.session_state["gold_check_attempt"] = time.monotonic()
                release = gold.release(reviewer, note, minimum_percent=minimum_percent)
                st.session_state["gold_gate"] = release["counts"]
                st.session_state["gold_checked_at"] = datetime.now(timezone(timedelta(hours=7)))
                st.session_state.pop("gold_check_error", None)
                if not release["passed"]:
                    st.session_state["gold_notice"] = ("warning", "Kết quả tái kiểm mới chưa đạt ngưỡng.")
                elif release["n_visits"]:
                    st.session_state["gold_notice"] = ("success", f"Đã phát hành {release['n_visits']:,} lượt khám.")
                else:
                    st.session_state["gold_notice"] = ("info", "Đã đạt ngưỡng. Hiện chưa có lượt khám mới để phát hành.")
                st.rerun()
            except Exception as e:
                st.error(str(e))
    st.subheader("Các bản phát hành")
    st.dataframe(safe_query("SELECT * FROM gold.releases ORDER BY release_id DESC"),
                 use_container_width=True, hide_index=True)
    gs = safe_query("""SELECT quality_status, count(*) AS so_lan_kham FROM gold.visit_occurrence GROUP BY 1""")
    st.subheader("Nội dung Gold hiện tại")
    st.dataframe(gs, use_container_width=True, hide_index=True)

    with st.expander("Kết quả đo"):
        st.subheader("Phát hiện lỗi (Precision / Recall)")
        st.dataframe(safe_query("""SELECT run_label, error_type, tp, fp, fn, precision, recall
                                   FROM eval.detection_results WHERE error_type = 'ALL' ORDER BY created_at DESC"""),
                     use_container_width=True, hide_index=True)
        st.subheader("Sửa lỗi (độ chính xác / độ phủ)")
        st.dataframe(safe_query("""SELECT run_label, error_type, n_errors, n_fixed_correct, n_applied,
                                   n_applied_correct, accuracy, coverage FROM eval.correction_results
                                   ORDER BY created_at DESC, error_type"""),
                     use_container_width=True, hide_index=True)
        st.subheader("Human-review rate")
        hr = safe_query("""SELECT sum(affected_rows) FILTER (WHERE needs_human) AS can_duyet,
                                  sum(affected_rows) AS tong,
                                  count(*) FILTER (WHERE needs_human) AS nhom_can_duyet, count(*) AS tong_nhom
                           FROM proposals.proposals""")
        if hr is not None and not hr.empty and hr.iloc[0]["tong"]:
            r = hr.iloc[0]
            c1, c2 = st.columns(2)
            c1.metric("Theo số phát hiện", f"{float(r['can_duyet']) / float(r['tong']):.1%}")
            c2.metric("Theo số nhóm (số quyết định)", f"{int(r['nhom_can_duyet']) / int(r['tong_nhom']):.1%}")
        st.subheader("Hiệu năng (benchmark)")
        st.dataframe(safe_query("SELECT label, n_records, stage, seconds FROM eval.benchmark_stages ORDER BY label, stage"),
                     use_container_width=True, hide_index=True)
