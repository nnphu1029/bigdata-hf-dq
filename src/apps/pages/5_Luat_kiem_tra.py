import sys, pathlib, copy
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pandas as pd
import streamlit as st
from execution import executor as ex
from rules import engine

st.set_page_config(page_title="Luật kiểm tra", layout="wide")
st.title("Luật kiểm tra dữ liệu")
KNOWN_FIELDS = ["lvef", "nt_probnp", "creatinine", "potassium"]
EXAMPLE_SQL = """SELECT v.visit_source_value AS record_id, v.person_id, 'nt_probnp' AS field,
       m.value_as_number::text AS observed_value, 'NT-proBNP rất cao nhưng NYHA I' AS detail
FROM silver.measurement m
JOIN silver.visit_occurrence v ON v.visit_occurrence_id = m.visit_occurrence_id
JOIN silver.observation o ON o.visit_occurrence_id = m.visit_occurrence_id
WHERE m.measurement_key = 'nt_probnp' AND m.value_as_number > 10000 AND o.value_as_number = 1"""


def preview(sql):
    """Chạy thử SELECT tự viết (giao dịch chỉ đọc, tối đa 20 dòng)."""
    s = engine.validate_custom_sql(sql)
    conn = ex.connect()
    try:
        cur = conn.cursor()
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute(f"SELECT * FROM (\n{s}\n) x LIMIT 20")
        return pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description])
    finally:
        conn.rollback()
        conn.close()



def editor_key(name):
    return f"rules_{st.session_state.get('rules_editor_version', 0)}_{name}"


def persist(config, message):
    try:
        engine.update_config(config)
    except (ValueError, OSError) as exc:
        st.error(f"Chưa lưu được luật: {exc}")
        return
    for key in ("gold_gate", "gold_check_attempt", "gold_checked_at", "gold_check_error", "gold_notice"):
        st.session_state.pop(key, None)
    st.session_state["rules_editor_version"] = st.session_state.get("rules_editor_version", 0) + 1
    st.session_state["rules_saved"] = message
    st.rerun()


notice = st.session_state.pop("rules_saved", None)
if notice:
    st.success(notice)

cfg = engine.load_config()
rules = cfg["rules"]
st.write("Bật/tắt luật, đổi mức nghiêm trọng hoặc sửa tham số bên dưới. Bấm **Lưu thay đổi** để cập nhật backend.")
st.caption("Ví dụ: mở R3_RANGE, sửa cột max của lvef rồi lưu. Lần kiểm tra luật hoặc tái kiểm Gold tiếp theo sẽ dùng giá trị mới.")

df = pd.DataFrame([{"id": r["id"], "loai_luat": r["type"], "error_type": r["error_type"],
                    "muc_nghiem_trong": r["severity"], "bat": bool(r.get("enabled", True))} for r in rules])
edited = st.data_editor(
    df, hide_index=True, use_container_width=True, key=editor_key("rules_table"),
    disabled=["id", "loai_luat", "error_type"],
    column_config={"muc_nghiem_trong": st.column_config.SelectboxColumn(
        "Mức nghiêm trọng", options=engine.SEVERITIES),
        "bat": st.column_config.CheckboxColumn("Bật")})

new_params, delete_ids = {}, set()
st.subheader("Tham số từng luật")
for r in rules:
    rid, p = r["id"], r.get("params", {})
    if r["type"] == "required_measurement":
        with st.expander(f"{rid}: chỉ số bắt buộc phải có"):
            opts = sorted(set(KNOWN_FIELDS) | set(p.get("fields", [])))
            new_params[rid] = {"fields": st.multiselect("Các chỉ số bắt buộc", opts,
                                                        default=p.get("fields", []), key=editor_key(f"req_{rid}"))}
    elif r["type"] == "unit_factor":
        with st.expander(f"{rid}: sai đơn vị theo hệ số"):
            c = st.columns(4)
            new_params[rid] = {
                "field": c[0].text_input("Trường", p["field"], key=editor_key(f"uf_f_{rid}")),
                "factor": c[1].number_input("Hệ số quy đổi", value=float(p["factor"]), key=editor_key(f"uf_k_{rid}")),
                "min": c[2].number_input("Giá trị hợp lý nhỏ nhất", value=float(p["min"]), key=editor_key(f"uf_a_{rid}")),
                "max": c[3].number_input("Giá trị hợp lý lớn nhất", value=float(p["max"]), key=editor_key(f"uf_b_{rid}"))}
    elif r["type"] == "range":
        with st.expander(f"{rid}: khoảng giá trị hợp lý (thêm, sửa, xóa dòng được)"):
            rdf = pd.DataFrame([{"truong": k, "min": float(t["min"]), "max": float(t["max"]),
                                 "don_vi": t.get("unit", "")} for k, t in p["fields"].items()])
            redit = st.data_editor(rdf, num_rows="dynamic", hide_index=True,
                                   use_container_width=True, key=editor_key(f"range_{rid}"))
            fields = {}
            for _, row in redit.iterrows():
                name = str(row["truong"]).strip()
                if name and name != "None" and name != "nan":
                    fields[name] = {"min": float(row["min"]), "max": float(row["max"]),
                                    "unit": "" if pd.isna(row["don_vi"]) else str(row["don_vi"])}
            new_params[rid] = {"fields": fields}
    elif r["type"] == "custom_sql":
        with st.expander(f"{rid}: luật tự viết ({r['error_type']})"):
            sql = st.text_area("SQL", p.get("sql", ""), height=170, key=editor_key(f"cs_{rid}"))
            new_params[rid] = {"sql": sql}
            c1, c2 = st.columns(2)
            if c1.button("Xem thử 20 dòng", key=editor_key(f"pv_{rid}")):
                try:
                    st.dataframe(preview(sql), use_container_width=True, hide_index=True)
                except Exception as e:
                    st.error(str(e))
            if c2.checkbox("Xóa luật này khi lưu", key=editor_key(f"del_{rid}")):
                delete_ids.add(rid)

st.subheader("Thêm luật SQL (nâng cao)")
st.caption("SQL phải là một câu SELECT trả về các cột: record_id, person_id, field, observed_value, detail. "
           "Không dùng dấu ; và không dùng lệnh ghi hoặc xóa.")
c1, c2, c3 = st.columns(3)
new_id = c1.text_input("Mã luật mới (để trống nếu không thêm)", key=editor_key("new_id"), placeholder="C1_NTPROBNP_NYHA")
new_et = c2.text_input("error_type", value="outlier", key=editor_key("new_et"))
new_sev = c3.selectbox("Mức nghiêm trọng", engine.SEVERITIES, index=1, key=editor_key("new_sev"))
new_sql = st.text_area("SQL", value=EXAMPLE_SQL, height=170, key=editor_key("new_sql"))
if st.button("Xem thử luật mới (20 dòng)"):
    try:
        st.dataframe(preview(new_sql), use_container_width=True, hide_index=True)
    except Exception as e:
        st.error(str(e))

b1, b2 = st.columns(2)
if b1.button("Lưu thay đổi", type="primary"):
    new_cfg = copy.deepcopy(cfg)
    for i, r in enumerate(new_cfg["rules"]):
        row = edited.iloc[i]
        r["enabled"] = bool(row["bat"])
        r["severity"] = str(row["muc_nghiem_trong"])
        if r["id"] in new_params:
            r["params"] = new_params[r["id"]]
    new_cfg["rules"] = [r for r in new_cfg["rules"] if r["id"] not in delete_ids]
    if new_id.strip():
        new_cfg["rules"].append({"id": new_id.strip(), "type": "custom_sql", "enabled": True,
                                 "error_type": new_et.strip(), "severity": new_sev,
                                 "params": {"sql": new_sql}})
    persist(new_cfg, "Đã lưu luật. Backend sẽ dùng cấu hình mới ở lần kiểm tra tiếp theo.")
if b2.button("Khôi phục cấu hình mặc định"):
    persist(engine.default_config(), "Đã khôi phục và lưu bộ luật mặc định.")

if engine.OUT.exists():
    with st.expander("Xem SQL đã sinh (src/rules/20_dq_rules.sql)"):
        st.code(engine.OUT.read_text(encoding="utf-8"), language="sql")
