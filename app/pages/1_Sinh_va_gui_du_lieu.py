"""
TRANG DEMO: sinh dữ liệu của 3 bệnh viện, chọn loại lỗi cần chèn, rồi GỬI vào kho chung (Bronze).
Đặt trong app/pages/ cạnh app/review_app.py; chạy:  streamlit run app/review_app.py

Luồng: cấu hình -> chọn lỗi -> Sinh dữ liệu -> xem trước từng bệnh viện -> Gửi vào Bronze.
Gửi = ghi 3 file bệnh viện vào bronze.hospital_a/b/c, nhãn lỗi và giá trị đúng vào eval.*
(ghi đè bộ dữ liệu cũ, giống bước 'load_bronze' của pipeline).
"""
import os, sys, pathlib, random, time
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pandas as pd
import streamlit as st
from generator import generate as gen
from loader import load_bronze as lb
from pipeline import demo

st.set_page_config(page_title="Sinh và gửi dữ liệu", layout="wide")

DEMO_DIR = ROOT / "data" / "demo"   # data/ đã nằm trong .gitignore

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


# ---- giá trị mặc định của các ô chọn ---------------------------------------
for k, _, _ in ERRORS:
    st.session_state.setdefault(f"use_{k}", True)
    st.session_state.setdefault(f"rate_{k}", round(gen.ERROR_RATES[k] * 100, 1))


def set_all(v):
    for k, _, _ in ERRORS:
        st.session_state[f"use_{k}"] = v


def reset_rates():
    for k, _, _ in ERRORS:
        st.session_state[f"rate_{k}"] = round(gen.ERROR_RATES[k] * 100, 1)
        st.session_state[f"use_{k}"] = True


def store_counts():
    """Số dòng hiện có trong kho chung; None nếu bảng chưa tồn tại. Ném lỗi nếu không kết nối được."""
    conn = lb.connect()
    out = {}
    try:
        cur = conn.cursor()
        for t in lb.TABLES:
            try:
                cur.execute(f"SELECT count(*) FROM {t}")
                out[t] = cur.fetchone()[0]
            except Exception:
                conn.rollback()
                out[t] = None
    finally:
        conn.close()
    return out


# ---- thanh bên: trạng thái kho chung ---------------------------------------
st.sidebar.header("Kho chung (PostgreSQL)")
st.sidebar.caption(f"{os.getenv('POSTGRES_HOST', 'localhost')}:{os.getenv('POSTGRES_PORT', 5432)}"
                   f" / {os.getenv('POSTGRES_DB', 'hfregistry')}")
st.sidebar.button("Làm mới")
try:
    cnt = store_counts()
    st.sidebar.dataframe(
        pd.DataFrame({"bảng": list(cnt), "số dòng": ["chưa có" if v is None else f"{v:,}" for v in cnt.values()]}),
        hide_index=True, use_container_width=True)
except Exception as e:
    st.sidebar.error("Không kết nối được Postgres. Hãy chạy `docker compose up -d` và đợi healthy.")
    st.sidebar.caption(str(e).strip().splitlines()[0][:200])

# ---- tiêu đề ----------------------------------------------------------------
st.title("Sinh dữ liệu và gửi vào kho chung")
st.caption("Mô phỏng 3 bệnh viện gửi dữ liệu suy tim theo 3 quy ước khác nhau về kho Bronze. "
           "Chọn loại lỗi cần chèn để pipeline phía sau phát hiện và sửa.")

# ---- 1. cấu hình -------------------------------------------------------------
st.subheader("1. Cấu hình")
c1, c2, c3 = st.columns([2, 2, 3])
n = c1.number_input("Số bản ghi gốc", min_value=1_000, max_value=200_000, value=10_000, step=1_000,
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
        st.session_state.pop("sent", None)

ds = st.session_state.get("ds")
if ds is None:
    st.stop()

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

# ---- 4. gửi -------------------------------------------------------------------
st.subheader("4. Gửi vào kho chung")
st.markdown(f"Đích: **bronze.hospital_a / b / c** (dữ liệu thô của 3 bệnh viện) và **eval.ground_truth / clean_truth** "
            f"(nhãn và giá trị đúng, chỉ dùng để đánh giá).")
st.warning("Gửi sẽ **ghi đè** dữ liệu Bronze và eval hiện có. Các tầng phía sau (Silver, dq, proposals, Gold) "
           "vẫn là dữ liệu của lần trước, nên nên reset chúng để tránh lẫn kết quả cũ.")
auto_reset = st.checkbox("Tự động reset Silver, dq, proposals, Gold sau khi gửi (nhật ký audit được giữ lại)", value=True)

send_ok = False
if st.button("Gửi đến kho chung (Bronze)", type="primary"):
    try:
        with st.spinner("Đang ghi file và nạp vào PostgreSQL..."):
            t0 = time.time()
            gen.write_dataset(files, truth, ds["clean"], str(DEMO_DIR))
            counts = lb.load_all(str(DEMO_DIR))
        st.session_state["sent"] = dict(counts=counts, seconds=time.time() - t0, rows=total_rows,
                                        gt=len(truth), n=ds["n"])
        send_ok = True
    except Exception as e:
        st.error("Gửi thất bại, kho chung giữ nguyên dữ liệu cũ. Kiểm tra Postgres đã chạy chưa "
                 "(`docker compose ps`).")
        st.code(str(e)[:600])
if send_ok:
    if auto_reset:
        try:
            demo.reset_downstream("demo-ui")
            st.session_state["sent"]["reset"] = True
        except Exception as e:
            st.session_state["sent"]["reset_error"] = str(e)[:300]
    st.rerun()   # để thanh bên cập nhật số dòng mới

sent = st.session_state.get("sent")
if sent:
    c = sent["counts"]
    got_rows = c["bronze.hospital_a"] + c["bronze.hospital_b"] + c["bronze.hospital_c"]
    ok = got_rows == sent["rows"] and c["eval.ground_truth"] == sent["gt"] and c["eval.clean_truth"] == sent["n"]
    (st.success if ok else st.error)(
        f"Đã gửi {got_rows:,} bản ghi vào Bronze trong {sent['seconds']:.1f}s"
        + (" · số dòng trong kho khớp số dòng đã sinh." if ok else " · SỐ DÒNG KHÔNG KHỚP, hãy kiểm tra lại."))
    st.dataframe(pd.DataFrame({"bảng": list(c), "số dòng trong kho": list(c.values())}),
                 hide_index=True, use_container_width=True)
    if sent.get("reset_error"):
        st.warning("Đã gửi xong nhưng reset các tầng sau Bronze bị lỗi: " + sent["reset_error"] +
                   ". Hãy reset thủ công ở trang Chay pipeline.")
    elif sent.get("reset"):
        st.caption("Đã reset Silver, dq, proposals, Gold.")
    st.info("Bước tiếp theo: sang trang **Chay pipeline** để chạy Silver, luật, Isolation Forest, gom nhóm và Agent.")
