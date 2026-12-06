"""
TRANG: chạy pipeline sau Bronze (Silver -> luật -> Isolation Forest -> gom nhóm -> Agent -> tự sửa -> đánh giá)
và reset các tầng phía sau Bronze. Đặt trong app/pages/; chạy:  streamlit run app/review_app.py

Luồng demo: trang 1 (gửi dữ liệu vào Bronze) -> trang này -> trang chính (duyệt đề xuất) -> trang 3 (Gold).
"""
import sys, pathlib, time
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pandas as pd
import streamlit as st
from execution import executor as ex
from pipeline import demo

st.set_page_config(page_title="Chạy pipeline", layout="wide")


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


LABELS = {k: lbl for k, lbl, _ in demo.STEPS}

# ---- thanh bên: số dòng từng tầng ------------------------------------------
st.sidebar.header("Số dòng hiện có")
st.sidebar.button("Làm mới")
try:
    counts = demo.layer_counts()
    st.sidebar.dataframe(pd.DataFrame({"tầng": [c[0] for c in counts],
                                       "số dòng": ["chưa có" if c[1] is None else f"{c[1]:,}" for c in counts]}),
                         hide_index=True, use_container_width=True)
except Exception as e:
    counts = None
    st.sidebar.error("Không kết nối được Postgres. Hãy chạy `docker compose up -d` và đợi healthy.")
    st.sidebar.caption(str(e).strip().splitlines()[0][:200])
bronze_ready = bool(counts) and all((c[1] or 0) > 0 for c in counts[:3])

st.title("Chạy pipeline xử lý chất lượng dữ liệu")
st.caption("Chạy các bước sau Bronze trên dữ liệu đã gửi. Mỗi bước là một script có sẵn của pipeline.")
if st.session_state.get("reset_msg"):
    st.success(st.session_state.pop("reset_msg"))

# ---- 1. chạy ---------------------------------------------------------------
st.subheader("1. Chạy")
st.markdown("\n".join(f"{i}. {lbl}" for i, (_, lbl, _) in enumerate(demo.STEPS, 1)))
if counts is not None and not bronze_ready:
    st.warning("Bronze chưa có dữ liệu. Hãy gửi dữ liệu ở trang **Sinh va gui du lieu** trước.")
start = st.selectbox("Chạy từ bước", demo.STEP_KEYS, index=0, format_func=lambda k: LABELS[k],
                     help="Bước 1 (Silver) tạo lại toàn bộ Silver. Chọn bước sau để giữ Silver hiện tại và chạy lại phần còn lại.")
if st.button("Chạy pipeline", type="primary", disabled=not bronze_ready):
    steps = demo.STEPS[demo.STEP_KEYS.index(start):]
    done, t_all = [], time.time()
    with st.status("Đang chạy pipeline...", expanded=True) as status:
        for key, label, _ in steps:
            slot = st.empty()
            slot.markdown(f"⏳ {label}...")
            r = demo.run_step(key)
            done.append(dict(key=key, label=label, **r))
            slot.markdown(f"{'✅' if r['ok'] else '❌'} **{label}** · {r['seconds']:.1f}s")
            if not r["ok"]:
                break
        failed = not done[-1]["ok"]
        status.update(label=(f"Lỗi ở bước: {done[-1]['label']}" if failed
                             else f"Xong {len(done)} bước trong {time.time() - t_all:.1f}s"),
                      state="error" if failed else "complete")
    st.session_state["last_run"] = done
    st.rerun()   # để thanh bên và phần kết quả cập nhật

last = st.session_state.get("last_run")
if last:
    ok = all(s["ok"] for s in last)
    (st.success if ok else st.error)(
        f"Lần chạy gần nhất: {len(last)} bước, {sum(s['seconds'] for s in last):.1f}s"
        + ("" if ok else f" · dừng ở bước «{last[-1]['label']}»"))
    st.dataframe(pd.DataFrame([{"bước": s["label"], "kết quả": "OK" if s["ok"] else "LỖI",
                                "giây": round(s["seconds"], 1)} for s in last]),
                 hide_index=True, use_container_width=True)
    with st.expander("Nhật ký từng bước", expanded=not ok):
        for s in last:
            st.markdown(f"**{s['label']}**")
            st.code(s["output"][-3000:] or "(không có đầu ra)")

# ---- 2. kết quả ---------------------------------------------------------------
st.subheader("2. Kết quả")
nf = safe_query("SELECT count(*) AS n FROM dq.findings")
if nf is None:
    st.info("Chưa có kết quả. Chạy pipeline ở trên.")
else:
    props = safe_query("""SELECT status, needs_human, count(*) AS so_de_xuat, coalesce(sum(affected_rows), 0) AS so_phat_hien
                          FROM proposals.proposals GROUP BY 1, 2 ORDER BY 1, 2""")
    ng = safe_query("SELECT count(*) AS n FROM dq.error_groups")

    def n_prop(status):
        return 0 if props is None or props.empty else int(props.loc[props.status == status, "so_de_xuat"].sum())

    m = st.columns(4)
    m[0].metric("Phát hiện lỗi", f"{int(nf.iloc[0]['n']):,}")
    m[1].metric("Nhóm lỗi", "—" if ng is None else f"{int(ng.iloc[0]['n']):,}")
    m[2].metric("Đề xuất đã tự áp dụng", f"{n_prop('auto_applied'):,}")
    m[3].metric("Đề xuất chờ người duyệt", f"{n_prop('pending'):,}")

    cmp_df = safe_query("""
        WITH gt AS (SELECT error_type, count(DISTINCT record_id) AS n FROM eval.ground_truth GROUP BY 1),
             f  AS (SELECT error_type, count(DISTINCT record_id) AS n FROM dq.findings GROUP BY 1)
        SELECT coalesce(gt.error_type, f.error_type) AS loai_loi,
               coalesce(gt.n, 0) AS loi_that_da_chen, coalesce(f.n, 0) AS ban_ghi_bi_gan_co
        FROM gt FULL JOIN f ON gt.error_type = f.error_type ORDER BY 1""")
    pr = safe_query("""SELECT error_type AS loai_loi, tp, fp, fn, precision, recall
                       FROM eval.detection_results WHERE run_label = 'demo' ORDER BY (error_type = 'ALL'), error_type""")
    left, right = st.columns(2)
    with left:
        st.markdown("**Lỗi đã chèn so với số bản ghi bị gắn cờ**")
        st.dataframe(cmp_df, hide_index=True, use_container_width=True)
        st.caption("Số bị gắn cờ có thể lớn hơn số lỗi thật nếu có báo động giả (ví dụ outlier, range).")
    with right:
        st.markdown("**Precision / Recall** (bước đánh giá)")
        if pr is None or pr.empty:
            st.caption("Chưa có. Chạy bước «Đánh giá phát hiện».")
        else:
            st.dataframe(pr, hide_index=True, use_container_width=True)
    if props is not None and not props.empty:
        st.markdown("**Đề xuất của Agent theo trạng thái**")
        st.dataframe(props.rename(columns={"status": "trạng thái", "needs_human": "cần người duyệt"}),
                     hide_index=True, use_container_width=True)
    st.info("Bước tiếp theo: vào trang chính **review app** để duyệt các đề xuất chờ duyệt, "
            "rồi sang trang **Chat luong Gold** để chạy cổng chất lượng và phát hành.")

# ---- 3. reset --------------------------------------------------------------------
with st.expander("3. Reset các tầng phía sau Bronze"):
    st.markdown("Xóa **Silver, dq, proposals, Gold** để chạy lại từ đầu. **Giữ nguyên** Bronze, nhãn lỗi (eval) và "
                "nhật ký audit (append-only; chỉ ghi thêm một dòng `demo_reset` để phân tách các lần chạy).")
    sure = st.checkbox("Tôi hiểu: dữ liệu Silver, đề xuất và Gold hiện có sẽ bị xóa")
    if st.button("Reset", disabled=not sure):
        try:
            demo.reset_downstream("demo-ui")
            st.session_state.pop("last_run", None)
            st.session_state["reset_msg"] = "Đã reset Silver, dq, proposals, Gold."
            ok_reset = True
        except Exception as e:
            ok_reset = False
            st.error(str(e)[:400])
        if ok_reset:
            st.rerun()
