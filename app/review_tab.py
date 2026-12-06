import streamlit as st
from execution import executor as ex
from demo_db import query


LIST_SQL = """
SELECT p.proposal_id, g.error_type, g.hospital, g.field, p.fix_template,
       p.confidence, p.risk, p.affected_rows, p.status
FROM proposals.proposals p JOIN dq.error_groups g USING (group_id)
{where} ORDER BY p.needs_human DESC, p.affected_rows DESC
"""

def render(reviewer):
    # ---- tổng quan ---------------------------------------------------------
    summary = query("SELECT status, count(*) AS so_de_xuat, sum(affected_rows) AS so_dong "
                    "FROM proposals.proposals GROUP BY status ORDER BY status")
    if summary.empty:
        st.warning("Chưa có đề xuất. Hãy chạy bước tạo đề xuất ở trên")
        return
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
        return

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
                            value=d["sql_preview"] or "", height=180, key=f"review_sql_{pid}")
    closed = d["status"] in ex.DONE
    b1, b2, b3 = st.columns(3)
    if b1.button("Chạy thử (không lưu)", disabled=closed or not sql_edit.strip()):
        try:
            st.info(f"Chạy thử OK: {ex.dry_run(int(pid), sql_edit)} dòng sẽ bị ảnh hưởng (đã hoàn tác).")
        except Exception as e:
            st.error(str(e))
    approve_label = "Duyệt sửa" if sql_edit.strip() or d["sql_preview"] else "Chấp nhận ngoại lệ"
    if b2.button(approve_label, type="primary", disabled=closed or not reviewer.strip()):
        try:
            apply(int(pid), reviewer, "approve", sql_edit)
        except Exception as e:
            st.error(str(e))
    if b3.button("Từ chối (Reject)", disabled=closed or not reviewer.strip()):
        try:
            apply(int(pid), reviewer, "reject")
        except Exception as e:
            st.error(str(e))


def apply(pid, reviewer, action, edited_sql=None):
    result = ex.apply(pid, reviewer, action, edited_sql)
    st.session_state.pop("gold_gate", None)
    st.session_state.pop("gold_check_attempt", None)
    st.session_state["review_notice"] = f"Đề xuất #{pid}: {result['status']}."
    st.rerun()
