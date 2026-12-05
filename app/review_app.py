"""
GIAO DIỆN DUYỆT (Human-in-the-Loop) bằng Streamlit.
Chạy:  streamlit run app/review_app.py
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pandas as pd
import streamlit as st
from execution import executor as ex

st.set_page_config(page_title="Duyệt đề xuất sửa lỗi", layout="wide")


def query(sql, params=None):
    conn = ex.connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)
    finally:
        conn.close()


LIST_SQL = """
SELECT p.proposal_id, g.error_type, g.hospital, g.field, p.fix_template,
       p.confidence, p.risk, p.affected_rows, p.status
FROM proposals.proposals p JOIN dq.error_groups g USING (group_id)
{where} ORDER BY p.needs_human DESC, p.affected_rows DESC
"""

st.title("Duyệt đề xuất sửa lỗi dữ liệu - Vietnam Heart Failure Registry")

# ---- thanh bên -------------------------------------------------------
st.sidebar.header("Tác vụ")
if st.sidebar.button("Áp dụng các đề xuất tự động"):
    res = ex.apply_auto()
    st.sidebar.success(f"Đã xử lý {len(res)} đề xuất tự động")
    for r in res:
        st.sidebar.write(r)
reviewer = st.sidebar.text_input("Tên người duyệt", value="bacsi01")

# ---- tổng quan ---------------------------------------------------------
summary = query("SELECT status, count(*) AS so_de_xuat, sum(affected_rows) AS so_dong "
                "FROM proposals.proposals GROUP BY status ORDER BY status")
if summary.empty:
    st.warning("Chưa có đề xuất. Hãy chạy python agent/agent_stub.py")
    st.stop()
st.subheader("Tổng quan")
st.dataframe(summary, use_container_width=True, hide_index=True)

# ---- danh sách ---------------------------------------------------------
status_filter = st.selectbox("Lọc theo trạng thái", ["pending", "auto_pending", "Tất cả",
                             "approved", "edited", "rejected", "acknowledged", "auto_applied"])
where = "" if status_filter == "Tất cả" else "WHERE p.status = %s"
df = query(LIST_SQL.format(where=where), None if status_filter == "Tất cả" else (status_filter,))
st.subheader(f"Danh sách đề xuất ({len(df)})")
st.dataframe(df, use_container_width=True, hide_index=True)
if df.empty:
    st.stop()

# ---- chi tiết + hành động ------------------------------------------
pid = st.selectbox("Chọn đề xuất để xem", df["proposal_id"].tolist())
d = query("SELECT * FROM proposals.proposals WHERE proposal_id = %s", (int(pid),)).iloc[0]

st.markdown(f"### Đề xuất #{pid}: {d['root_cause']}")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Độ tin cậy", f"{float(d['confidence']):.2f}")
c2.metric("Rủi ro", d["risk"])
c3.metric("Số dòng ảnh hưởng", int(d["affected_rows"]))
c4.metric("Trạng thái", d["status"])
st.write("**Giải thích:**", d["explanation"])
st.write("**Mẫu sửa:**", d["fix_template"], "| **Tham số:**", d["params"])

with st.expander("Ví dụ bản ghi trong nhóm"):
    st.json(d["agent_input"].get("sample_findings", []) if d["agent_input"] else [])

sql_edit = st.text_area("SQL sẽ thực thi (có thể sửa tay trước khi duyệt)",
                        value=d["sql_preview"] or "", height=180)
closed = d["status"] in ex.DONE
b1, b2, b3 = st.columns(3)
if b1.button("Chạy thử (không lưu)", disabled=closed or not sql_edit.strip()):
    try:
        st.info(f"Chạy thử OK: {ex.dry_run(int(pid), sql_edit)} dòng sẽ bị ảnh hưởng (đã hoàn tác).")
    except Exception as e:
        st.error(str(e))
if b2.button("Duyệt (Approve)", type="primary", disabled=closed):
    try:
        st.success(str(ex.apply(int(pid), reviewer, "approve", sql_edit)))
    except Exception as e:
        st.error(str(e))
if b3.button("Từ chối (Reject)", disabled=closed):
    try:
        st.warning(str(ex.apply(int(pid), reviewer, "reject")))
    except Exception as e:
        st.error(str(e))
st.caption("Sau khi bấm, tải lại trang (hoặc đổi bộ lọc) để thấy trạng thái mới.")