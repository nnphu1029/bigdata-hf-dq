"""
TRANG 5: Luật kiểm tra và chính sách Agent tùy chỉnh.
Lưu cấu hình vào config/rules.json (sinh lại sql/20_dq_rules.sql) và config/agent_policy.json.
"""
import sys, pathlib, copy
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pandas as pd
import streamlit as st
from execution import executor as ex
from rules import engine
from agent import policy as agent_policy

st.set_page_config(page_title="Luật và Agent", layout="wide")
st.title("Luật kiểm tra và chính sách Agent")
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


tab_rules, tab_agent = st.tabs(["Luật kiểm tra", "Chính sách Agent"])

# ====================================================================== LUẬT
with tab_rules:
    cfg = engine.load_config()
    rules = cfg["rules"]
    st.markdown("Mỗi luật là một khối cấu hình. Sau khi bấm **Lưu**, hệ thống sinh lại `sql/20_dq_rules.sql`. "
                "Để áp dụng, chạy lại từ bước **Kiểm tra bằng luật** ở trang Chạy pipeline.")

    df = pd.DataFrame([{"id": r["id"], "loai_luat": r["type"], "error_type": r["error_type"],
                        "muc_nghiem_trong": r["severity"], "bat": bool(r.get("enabled", True))} for r in rules])
    edited = st.data_editor(
        df, hide_index=True, use_container_width=True, key="rules_table",
        disabled=["id", "loai_luat", "error_type"],
        column_config={"muc_nghiem_trong": st.column_config.SelectboxColumn(
            "muc_nghiem_trong", options=engine.SEVERITIES),
            "bat": st.column_config.CheckboxColumn("bat")})

    new_params, delete_ids = {}, set()
    st.subheader("Tham số từng luật")
    for r in rules:
        rid, p = r["id"], r.get("params", {})
        if r["type"] == "required_measurement":
            with st.expander(f"{rid}: chỉ số bắt buộc phải có"):
                opts = sorted(set(KNOWN_FIELDS) | set(p.get("fields", [])))
                new_params[rid] = {"fields": st.multiselect("Các chỉ số bắt buộc", opts,
                                                            default=p.get("fields", []), key=f"req_{rid}")}
        elif r["type"] == "unit_factor":
            with st.expander(f"{rid}: sai đơn vị theo hệ số"):
                c = st.columns(4)
                new_params[rid] = {
                    "field": c[0].text_input("Trường", p["field"], key=f"uf_f_{rid}"),
                    "factor": c[1].number_input("Hệ số quy đổi", value=float(p["factor"]), key=f"uf_k_{rid}"),
                    "min": c[2].number_input("Giá trị hợp lý nhỏ nhất", value=float(p["min"]), key=f"uf_a_{rid}"),
                    "max": c[3].number_input("Giá trị hợp lý lớn nhất", value=float(p["max"]), key=f"uf_b_{rid}")}
        elif r["type"] == "range":
            with st.expander(f"{rid}: khoảng giá trị hợp lý (thêm, sửa, xóa dòng được)"):
                rdf = pd.DataFrame([{"truong": k, "min": float(t["min"]), "max": float(t["max"]),
                                     "don_vi": t.get("unit", "")} for k, t in p["fields"].items()])
                redit = st.data_editor(rdf, num_rows="dynamic", hide_index=True,
                                       use_container_width=True, key=f"range_{rid}")
                fields = {}
                for _, row in redit.iterrows():
                    name = str(row["truong"]).strip()
                    if name and name != "None" and name != "nan":
                        fields[name] = {"min": float(row["min"]), "max": float(row["max"]),
                                        "unit": "" if pd.isna(row["don_vi"]) else str(row["don_vi"])}
                new_params[rid] = {"fields": fields}
        elif r["type"] == "custom_sql":
            with st.expander(f"{rid}: luật tự viết ({r['error_type']})"):
                sql = st.text_area("SQL", p.get("sql", ""), height=170, key=f"cs_{rid}")
                new_params[rid] = {"sql": sql}
                c1, c2 = st.columns(2)
                if c1.button("Xem thử 20 dòng", key=f"pv_{rid}"):
                    try:
                        st.dataframe(preview(sql), use_container_width=True, hide_index=True)
                    except Exception as e:
                        st.error(str(e))
                if c2.checkbox("Xóa luật này khi lưu", key=f"del_{rid}"):
                    delete_ids.add(rid)

    st.subheader("Thêm luật tự viết")
    st.caption("SQL phải là một câu SELECT trả về các cột: record_id, person_id, field, observed_value, detail. "
               "Không dùng dấu ; và không dùng lệnh ghi hoặc xóa.")
    c1, c2, c3 = st.columns(3)
    new_id = c1.text_input("Mã luật mới (để trống nếu không thêm)", key="new_id", placeholder="C1_NTPROBNP_NYHA")
    new_et = c2.text_input("error_type", value="outlier", key="new_et")
    new_sev = c3.selectbox("Mức nghiêm trọng", engine.SEVERITIES, index=1, key="new_sev")
    new_sql = st.text_area("SQL", value=EXAMPLE_SQL, height=170, key="new_sql")
    if st.button("Xem thử luật mới (20 dòng)"):
        try:
            st.dataframe(preview(new_sql), use_container_width=True, hide_index=True)
        except Exception as e:
            st.error(str(e))

    b1, b2 = st.columns(2)
    if b1.button("Lưu cấu hình và sinh lại SQL", type="primary"):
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
        errs = engine.validate_config(new_cfg)
        if errs:
            st.error("Cấu hình chưa hợp lệ:\n- " + "\n- ".join(errs))
        else:
            engine.save_config(new_cfg)
            engine.write_sql(new_cfg)
            st.success("Đã lưu config/rules.json và sinh lại sql/20_dq_rules.sql. "
                       "Hãy chạy lại pipeline từ bước kiểm tra bằng luật.")
    if b2.button("Khôi phục cấu hình mặc định"):
        engine.save_config(engine.default_config())
        engine.write_sql()
        st.rerun()

    if engine.OUT.exists():
        with st.expander("Xem SQL đã sinh (sql/20_dq_rules.sql)"):
            st.code(engine.OUT.read_text(encoding="utf-8"), language="sql")

# ====================================================================== AGENT
with tab_agent:
    pol = agent_policy.load_policy()
    st.markdown(
        "**Chính sách có quyền cao hơn Agent.** Agent chỉ đề xuất; chính sách quyết định đề xuất nào được "
        "tự động áp dụng, đề xuất nào bắt buộc qua người duyệt. Chính sách có hiệu lực ở lần chạy Agent tiếp theo "
        "(bước *Agent phân tích và đề xuất* ở trang Chạy pipeline).")
    fixable = [t for t in agent_policy.ALL_TEMPLATES if t != "FLAG_FOR_REVIEW"]
    thr = st.slider("Độ tin cậy tối thiểu để tự động áp dụng", 0.50, 1.00,
                    float(pol["auto_confidence_threshold"]), 0.01)
    auto_t = st.multiselect("Mẫu sửa được phép tự động áp dụng", fixable,
                            default=[t for t in pol["auto_templates"] if t in fixable])
    limit_on = st.checkbox("Giới hạn số dòng tối đa của một đề xuất tự động",
                           value=pol["max_auto_affected_rows"] is not None)
    limit = st.number_input("Số dòng tối đa", min_value=1, max_value=10_000_000,
                            value=int(pol["max_auto_affected_rows"] or 1000), disabled=not limit_on)
    disabled_t = st.multiselect("Tắt hẳn các mẫu sửa (luôn chuyển sang người duyệt)", fixable,
                                default=[t for t in pol["disabled_templates"] if t in fixable])
    if st.button("Lưu chính sách", type="primary"):
        agent_policy.save_policy({"auto_confidence_threshold": round(float(thr), 2),
                                  "auto_templates": auto_t,
                                  "max_auto_affected_rows": int(limit) if limit_on else None,
                                  "disabled_templates": disabled_t})
        st.success("Đã lưu config/agent_policy.json")

    with st.expander("Chuẩn đầu vào / đầu ra của Agent"):
        st.markdown(
            "**Đầu vào (mỗi nhóm lỗi):** group_id, error_type, rule_id, field, hospital, variant, n_findings, "
            "example_record, sample_findings (tối đa 3 phần tử: record_id, observed_value, detail).\n\n"
            "**Đầu ra (mỗi nhóm một đề xuất):** root_cause, explanation, fix_template, params, sql_preview, "
            "confidence (0..1), risk (low/medium/high), needs_human (do chính sách quyết định).\n\n"
            "**Mẫu sửa:** DIVIDE_BY_FACTOR, REINTERPRET_SOURCE_UNIT, DELETE_DUPLICATE, REPLACE_CODE, "
            "FLAG_FOR_REVIEW (không đoán giá trị).")
    st.json(agent_policy.load_policy())