import streamlit as st
from demo_db import safe_query
from execution import executor as ex
from pipeline import demo
import review_tab


def render(reviewer):
    ingestion = st.session_state.get("ingestion_result")
    silver = safe_query("SELECT 1 FROM silver.visit_occurrence LIMIT 1")
    if (ingestion and not ingestion.get("silver_ready")) or silver is None or silver.empty:
        st.info("Hãy mở Sinh dữ liệu, chọn luồng Bronze → Gold, rồi gửi và chuẩn hóa.")
        return False

    prior = safe_query("SELECT 1 FROM proposals.proposals LIMIT 1")
    previous = st.session_state.get("detection_run")
    ready = prior is not None and (previous is None or previous["ready"])
    if st.button("Phát hiện lỗi và tạo đề xuất", type="primary", disabled=ready):
        st.session_state.pop("gold_gate", None)
        st.session_state.pop("gold_check_attempt", None)
        run = {"ready": False, "steps": []}
        st.session_state["detection_run"] = run
        with st.spinner("Đang chạy luật, ML và Agent stub…"):
            for key, label, _ in demo.STEPS:
                if key not in ("rules", "ml", "group", "agent", "eval"):
                    continue
                result = demo.run_step(key)
                run["steps"].append((label, result))
                if key == "agent" and result["ok"]:
                    run["ready"] = True
                if not result["ok"]:
                    break
        st.rerun()

    if previous:
        failed = any(not result["ok"] for _, result in previous["steps"])
        with st.expander("Nhật ký phát hiện", expanded=failed):
            for label, result in previous["steps"]:
                st.write(f"{label} · {result['seconds']:.1f}s · {'Xong' if result['ok'] else 'Lỗi'}")
                st.code(result["output"][-2000:])
    if not ready:
        return False

    stats = safe_query("SELECT detected_by, count(*) AS so_phat_hien FROM dq.findings GROUP BY 1")
    if stats is not None:
        st.dataframe(stats, hide_index=True)
    queues = safe_query("SELECT status, count(*) AS n FROM proposals.proposals GROUP BY 1")
    if queues is None:
        st.error("Không đọc được các đề xuất.")
        return False
    counts = dict(queues.itertuples(index=False, name=None))
    auto, human = st.columns(2)
    auto.metric("Đủ điều kiện tự áp dụng", counts.get("auto_pending", 0))
    human.metric("Cần người duyệt", counts.get("pending", 0))
    notice = st.session_state.pop("review_notice", None)
    if notice:
        st.success(notice)
    if st.button("Áp dụng các đề xuất tự động", disabled=not counts.get("auto_pending")):
        st.session_state.pop("gold_gate", None)
        st.session_state.pop("gold_check_attempt", None)
        try:
            results = ex.apply_auto()
        except Exception as exc:
            st.error(str(exc))
        else:
            failed = [r for r in results if "error" in r]
            if failed:
                st.warning(f"Đã áp dụng {len(results) - len(failed)} đề xuất, lỗi {len(failed)}.")
                st.dataframe(failed, hide_index=True)
            else:
                st.session_state["review_notice"] = f"Đã tự áp dụng {len(results)} đề xuất."
                st.rerun()
    review_tab.render(reviewer)
    return True
