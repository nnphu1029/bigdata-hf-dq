"""
TRANG: Chất lượng dữ liệu và duyệt lên Gold (cổng Silver -> Gold) + kết quả đo.
Đặt trong app/pages/ cạnh app/review_app.py; chạy:  streamlit run app/review_app.py
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import pandas as pd
import streamlit as st
from execution import executor as ex
from pipeline import gold

st.set_page_config(page_title="Chất lượng và Gold", layout="wide")


def query(sql, params=None):
    conn = ex.connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)
    finally:
        conn.close()


def safe_query(sql, params=None):
    try:
        return query(sql, params)
    except Exception:
        return None


st.title("Chất lượng dữ liệu và duyệt lên Gold")
reviewer = st.sidebar.text_input("Tên người duyệt", value="bacsi01")
tab1, tab2, tab3 = st.tabs(["Cổng chất lượng Silver → Gold", "Phát hành lên Gold", "Kết quả đo"])

# ------------------------------------------------------------------ TAB 1
with tab1:
    st.markdown(
        "Mỗi lần khám trong Silver có một trạng thái:\n"
        "- **clean**: chưa từng có vấn đề\n"
        "- **corrected**: đã được sửa, re-check bằng luật không còn thấy lỗi\n"
        "- **accepted_with_flag**: còn vấn đề nhưng người duyệt đã xác nhận chấp nhận\n"
        "- **blocked**: còn vấn đề chưa xử lý, **chưa được** lên Gold")
    if st.button("Chạy re-check và tính cổng chất lượng", type="primary"):
        with st.spinner("Đang chạy lại luật trên Silver..."):
            try:
                st.success(f"Xong: {gold.refresh_gate()}")
            except Exception as e:
                st.error(str(e))

    gate = safe_query("""SELECT cs.care_site_name AS benh_vien, g.quality_status, count(*) AS n
                         FROM dq.visit_gate g JOIN silver.care_site cs USING (care_site_id)
                         GROUP BY 1, 2""")
    if gate is None or gate.empty:
        st.info("Chưa có dữ liệu cổng. Bấm nút phía trên (cần đã chạy pipeline đến bước Agent).")
    else:
        total = int(gate["n"].sum())
        by_status = gate.groupby("quality_status")["n"].sum()
        eligible = int(sum(by_status.get(s, 0) for s in gold.ELIGIBLE))
        cols = st.columns(5)
        cols[0].metric("Tổng lần khám", f"{total:,}")
        for c, s in zip(cols[1:], ["clean", "corrected", "accepted_with_flag", "blocked"]):
            c.metric(s, f"{int(by_status.get(s, 0)):,}")
        st.metric("Data Quality Score (tỷ lệ đủ điều kiện lên Gold)", f"{eligible / total:.1%}")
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
        st.caption("Muốn mở khóa: vào trang Duyệt, xử lý các nhóm tương ứng "
                   "(sửa, hoặc xác nhận đã xem với nhóm chỉ cảnh báo), rồi quay lại bấm re-check.")

# ------------------------------------------------------------------ TAB 2
with tab2:
    try:
        _c = ex.connect(); gold.ensure_tables(_c); _c.close()
    except Exception as e:
        st.error(f"Chưa tạo được bảng Gold (cần chạy pipeline đến Silver trước): {e}")
        st.stop()
    gate_ok = safe_query("SELECT quality_status, count(*) AS n FROM dq.visit_gate GROUP BY 1")
    if gate_ok is None or gate_ok.empty:
        st.info("Hãy chạy re-check ở tab đầu tiên trước.")
    else:
        pending = safe_query("""SELECT g.quality_status, count(*) AS n FROM dq.visit_gate g
            WHERE g.quality_status IN ('clean','corrected','accepted_with_flag')
              AND NOT EXISTS (SELECT 1 FROM gold.visit_occurrence gv
                              WHERE gv.visit_occurrence_id = g.visit_occurrence_id)
            GROUP BY 1""")
        n_pending = int(pending["n"].sum()) if pending is not None and not pending.empty else 0
        st.metric("Lần khám đủ điều kiện, chưa có trong Gold", f"{n_pending:,}")
        if n_pending:
            st.dataframe(pending, use_container_width=True, hide_index=True)
        note = st.text_input("Ghi chú cho bản phát hành", value="")
        if st.button("Phát hành lên Gold", type="primary", disabled=n_pending == 0):
            try:
                st.success(str(gold.release(reviewer, note)))
            except Exception as e:
                st.error(str(e))
    st.subheader("Các bản phát hành")
    st.dataframe(safe_query("SELECT * FROM gold.releases ORDER BY release_id DESC"),
                 use_container_width=True, hide_index=True)
    gs = safe_query("""SELECT quality_status, count(*) AS so_lan_kham FROM gold.visit_occurrence GROUP BY 1""")
    st.subheader("Nội dung Gold hiện tại")
    st.dataframe(gs, use_container_width=True, hide_index=True)

# ------------------------------------------------------------------ TAB 3
with tab3:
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