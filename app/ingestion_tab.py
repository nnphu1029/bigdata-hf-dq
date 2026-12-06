import random
import tempfile
import time
import pandas as pd
import streamlit as st
from generator import generate as gen
from loader import load_bronze as lb
from pipeline import demo
from demo_db import safe_query

# (mã lỗi, tên hiển thị, mô tả ngắn)
ERRORS = [
    ("missing",   "Thiếu giá trị",      "Xóa LVEF hoặc NT-proBNP (chia đều hai trường)"),
    ("range",     "Ngoài phạm vi",      "LVEF nhận giá trị 101–199 %"),
    ("unit",      "Sai đơn vị",         "Creatinine nhập nhầm mg/dL ↔ µmol/L (hệ số 88,4)"),
    ("temporal",  "Sai thời gian",      "Xuất viện hoặc tử vong trước ngày nhập viện"),
    ("coding",    "Sai mã ICD-10",      "Mã gõ sai, ví dụ I5O.9, 150.9, X50.9"),
    ("outlier",   "Ngoại lệ đa chiều",  "NT-proBNP rất thấp nhưng NYHA IV và LVEF thấp"),
    ("duplicate", "Trùng lặp",          "Sao chép bản ghi sang một mã bản ghi mới"),
]
HOSPITALS = [
    ("hospital_a", "Bệnh viện A", "CSV · ngày dd/mm/yyyy · NYHA chữ La Mã", "ma_ban_ghi"),
    ("hospital_b", "Bệnh viện B", "CSV · ngày ISO · creatinine µmol/L",      "record_id"),
    ("hospital_c", "Bệnh viện C", "JSON lines · giới 1/2 · ICD không dấu chấm", "id"),
]


def pct_to_rate(pct):
    return round(float(pct), 1) / 100


def set_all(v):
    for k, _, _ in ERRORS:
        st.session_state[f"use_{k}"] = v


def reset_rates():
    for k, _, _ in ERRORS:
        st.session_state[f"rate_{k}"] = round(gen.ERROR_RATES[k] * 100, 1)
        st.session_state[f"use_{k}"] = True


def render():
    for k, _, _ in ERRORS:
        st.session_state.setdefault(f"use_{k}", True)
        st.session_state.setdefault(f"rate_{k}", round(gen.ERROR_RATES[k] * 100, 1))


    # ---- tiêu đề ----------------------------------------------------------------
    st.caption("Mô phỏng 3 bệnh viện gửi dữ liệu suy tim theo 3 quy ước khác nhau về kho Bronze. "
               "Chọn loại lỗi cần chèn để pipeline phía sau phát hiện và sửa.")

    # ---- 1. cấu hình -------------------------------------------------------------
    st.subheader("1. Cấu hình")
    c1, c2, c3 = st.columns([2, 2, 3])
    n = c1.number_input("Số bản ghi gốc", min_value=1_000, max_value=200_000, value=1_000, step=1_000,
                        help="Chưa tính các bản ghi trùng lặp được thêm vào.")
    rand_seed = c3.checkbox("Dùng seed ngẫu nhiên mỗi lần sinh", value=False)
    seed = c2.number_input("Seed", min_value=0, max_value=2**31 - 1, value=42, step=1, disabled=rand_seed,
                           help="Cùng seed và cùng cấu hình sẽ cho đúng cùng dữ liệu.")

    # ---- 2. chọn lỗi --------------------------------------------------------------
    st.subheader("2. Chọn lỗi cần chèn")
    b1, b2, b3, _ = st.columns([1, 1, 1, 4])
    b1.button("Chọn tất cả", on_click=set_all, args=(True,), use_container_width=True)
    b2.button("Bỏ chọn tất cả", on_click=set_all, args=(False,), use_container_width=True)
    b3.button("Về mặc định", on_click=reset_rates, use_container_width=True)

    h1, h2, h3, h4 = st.columns([3, 5, 2, 2])
    h1.markdown("**Loại lỗi**"); h2.markdown("**Cách chèn**")
    h3.markdown("**Tỷ lệ (% số dòng gốc)**"); h4.markdown("**Số lỗi dự kiến**")

    rates = {}
    for k, name, desc in ERRORS:
        c1, c2, c3, c4 = st.columns([3, 5, 2, 2])
        use = c1.checkbox(name, key=f"use_{k}")
        c2.caption(desc)
        pct = c3.number_input(f"Tỷ lệ {name}", min_value=0.0, max_value=30.0, step=0.1, format="%.1f",
                              key=f"rate_{k}", disabled=not use, label_visibility="collapsed")
        if use and pct > 0:
            rates[k] = pct_to_rate(pct)
        c4.write(f"~{int(n * rates[k]):,}" if k in rates else "không chèn")

    total_rate = sum(rates.values())
    if not rates:
        st.info("Chưa chọn lỗi nào: dữ liệu sinh ra sẽ hoàn toàn sạch.")
    elif total_rate > 0.5:
        st.warning(f"Tổng tỷ lệ lỗi là {total_rate:.1%}, khá cao so với thực tế. Một bản ghi chỉ mang tối đa một loại lỗi.")

    if st.button("Sinh dữ liệu", type="primary"):
        used_seed = random.randint(0, 2**31 - 1) if rand_seed else int(seed)
        with st.spinner(f"Đang sinh {int(n):,} bản ghi..."):
            t0 = time.time()
            files, truth, clean, dup = gen.build_dataset(int(n), used_seed, rates)
            st.session_state["ds"] = dict(files=files, truth=truth, clean=clean, n=int(n), seed=used_seed,
                                          rates=dict(rates), n_dup=len(dup), seconds=time.time() - t0)

    ds = st.session_state.get("ds")
    if ds is None:
        return

    # ---- 3. kết quả sinh + xem trước ---------------------------------------------
    st.subheader("3. Dữ liệu vừa sinh")
    files, truth = ds["files"], ds["truth"]
    total_rows = sum(len(v) for v in files.values())
    m = st.columns(5)
    m[0].metric("Bản ghi gốc", f"{ds['n']:,}")
    m[1].metric("Bản ghi trùng thêm", f"{ds['n_dup']:,}")
    m[2].metric("Tổng sẽ gửi", f"{total_rows:,}")
    m[3].metric("Lỗi đã chèn", f"{len(truth):,}")
    m[4].metric("Seed / thời gian", f"{ds['seed']} / {ds['seconds']:.1f}s")

    left, right = st.columns(2)
    with left:
        st.markdown("**Theo bệnh viện**")
        st.dataframe(pd.DataFrame([{"bệnh viện": nm, "định dạng": fmt, "số dòng": len(files[key])}
                                   for key, nm, fmt, _ in HOSPITALS]),
                     hide_index=True, use_container_width=True)
    with right:
        st.markdown("**Theo loại lỗi**")
        got = truth.error_type.value_counts() if len(truth) else pd.Series(dtype=int)
        names = {k: nm for k, nm, _ in ERRORS}
        st.dataframe(pd.DataFrame([{"loại lỗi": names[k], "tỷ lệ cấu hình": f"{ds['rates'][k]:.1%}" if k in ds["rates"] else "—",
                                    "số lỗi đã chèn": int(got.get(k, 0))} for k, _, _ in ERRORS]),
                     hide_index=True, use_container_width=True)

    only_err = st.checkbox("Chỉ xem các dòng có lỗi (cột loi_chen_vao cho biết loại lỗi, cột này không được gửi đi)", value=True)
    label = (truth.assign(lbl=truth.error_type + " (" + truth.field + ")")
             .groupby("record_id")["lbl"].agg("; ".join)) if len(truth) else pd.Series(dtype=str)
    tabs = st.tabs([nm for _, nm, _, _ in HOSPITALS] + ["Nhãn lỗi (ground truth)"])
    for tab, (key, nm, fmt, idcol) in zip(tabs, HOSPITALS):
        with tab:
            st.caption(fmt)
            df = files[key]
            if only_err:
                df = df[df[idcol].isin(label.index)]
            view = df.head(100).copy()
            view.insert(0, "loi_chen_vao", view[idcol].map(label))
            st.dataframe(view, hide_index=True, use_container_width=True)
            st.caption(f"Hiển thị {len(view)} / {len(df):,} dòng.")
    with tabs[-1]:
        st.caption("Nhãn thật dùng để chấm Precision/Recall ở bước đánh giá; được gửi vào eval.ground_truth.")
        st.dataframe(truth.head(200), hide_index=True, use_container_width=True)

    st.subheader("4. Gửi Bronze và chuẩn hóa Silver")
    st.caption("Trong bản demo, gửi lô mới thay thế Bronze, Silver, phát hiện, đề xuất và Gold của lô trước.")
    if st.button("Gửi và chuẩn hóa", type="primary"):
        try:
            with st.spinner("Đang nạp dữ liệu vào Bronze…"):
                with tempfile.TemporaryDirectory() as folder:
                    gen.write_dataset(files, truth, ds["clean"], folder)
                    counts = lb.load_all(folder)
        except Exception as exc:
            st.error(f"Nạp Bronze thất bại: {exc}")
        else:
            for key in ("detection_run", "gold_gate", "gold_notice", "review_notice",
                        "gold_check_attempt", "gold_check_error", "gold_checked_at"):
                st.session_state.pop(key, None)
            st.session_state["ingestion_result"] = {"counts": counts}
            normalize()

    result = st.session_state.get("ingestion_result")
    if not result:
        return
    st.success(f"Bronze đã nạp {sum(result['counts'][f'bronze.{key}'] for key, *_ in HOSPITALS):,} dòng.")
    st.dataframe(pd.DataFrame(result["counts"].items(), columns=["Bảng", "Số dòng"]), hide_index=True)
    error = result.get("silver_error")
    if error:
        st.error(f"Bronze đã nạp. Chuẩn hóa Silver thất bại: {error}")
        if st.button("Thử lại chuẩn hóa"):
            normalize()
            st.rerun()
    elif result.get("silver_ready"):
        st.success("Silver sẵn sàng. Mở tab Phát hiện và xử lý lỗi.")
        example = safe_query("""
            SELECT b.ma_ban_ghi AS ma_nguon, b.ngay_nhap AS ngay_goc,
                   v.visit_start_date AS ngay_chuan_hoa
            FROM bronze.hospital_a b
            JOIN silver.visit_occurrence v ON v.visit_source_value = b.ma_ban_ghi
            ORDER BY b.ma_ban_ghi LIMIT 5
        """)
        if example is not None and not example.empty:
            st.dataframe(example, hide_index=True)


def normalize():
    result = st.session_state["ingestion_result"]
    result["silver_ready"] = False
    with st.spinner("Đang chuẩn hóa OMOP sang Silver…"):
        try:
            demo.reset_downstream("demo-ui")
            step = demo.run_step("silver")
            if not step["ok"]:
                raise RuntimeError(step["output"][-1500:])
        except Exception as exc:
            result["silver_error"] = str(exc)
        else:
            result.pop("silver_error", None)
            result["silver_ready"] = True
