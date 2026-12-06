"""Cấu hình chính sách của Agent stub trong demo."""
import streamlit as st

from agent import policy


st.title("Cấu hình Agent")
st.caption("Demo dùng Agent stub và áp dụng chính sách này khi tạo đề xuất. Các đề xuất đã sinh giữ trạng thái của lần chạy trước.")

active_policy = policy.load_policy()
templates = [name for name in policy.ALL_TEMPLATES if name != "FLAG_FOR_REVIEW"]
notice = st.session_state.pop("agent_policy_saved", None)
if notice:
    st.success(notice)

with st.form("agent_policy"):
    confidence = st.slider("Độ tin cậy tối thiểu để tự áp dụng", 0.0, 1.0,
                           float(active_policy["auto_confidence_threshold"]), 0.01)
    allowed = st.multiselect("Mẫu được phép tự áp dụng", templates,
                             default=[name for name in active_policy["auto_templates"] if name in templates])
    limit = st.number_input("Số phát hiện tối đa cho một đề xuất tự áp dụng", min_value=0,
                            value=int(active_policy["max_auto_affected_rows"] or 0),
                            help="Nhập 0 để không giới hạn số phát hiện.")
    disabled = st.multiselect("Mẫu chỉ cảnh báo và chuyển người duyệt", templates,
                              default=[name for name in active_policy["disabled_templates"] if name in templates],
                              help="Danh sách này được ưu tiên nếu một mẫu cũng xuất hiện trong danh sách tự áp dụng.")
    submit = st.form_submit_button("Lưu chính sách Agent", type="primary")

if submit:
    try:
        policy.save_policy({
            "auto_confidence_threshold": round(confidence, 2),
            "auto_templates": allowed,
            "max_auto_affected_rows": int(limit) or None,
            "disabled_templates": disabled,
        })
    except OSError as exc:
        st.error(f"Chưa lưu được chính sách: {exc}")
    else:
        st.session_state["agent_policy_saved"] = "Đã lưu chính sách. Agent sẽ dùng cấu hình mới ở lần tạo đề xuất tiếp theo."
        st.rerun()
