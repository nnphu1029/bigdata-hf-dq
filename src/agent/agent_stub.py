"""
AGENT GIẢ (stub, KHÔNG dùng LLM): mô phỏng đầu vào/đầu ra của Autonomous AI Agent.

Đầu vào : từng nhóm lỗi trong dq.error_groups (+ vài ví dụ từ dq.findings)
Đầu ra  : một đề xuất / nhóm, ghi vào proposals.proposals theo đúng định dạng
          mà Agent LLM thật sẽ trả về. Sau này chỉ cần thay hàm decide().

Chạy:  python src/agent/agent_stub.py
"""
import json, os
import psycopg2
from psycopg2.extras import Json
from dotenv import load_dotenv
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from policy import load_policy, apply_policy


load_dotenv()

AUTO_CONFIDENCE = 0.95   # >= ngưỡng này và mẫu sửa tất định thì tự áp dụng
FACTOR = 88.4            # mg/dL <-> µmol/L (creatinine)

DDL = """
CREATE TABLE IF NOT EXISTS proposals.proposals (
    proposal_id   SERIAL PRIMARY KEY,
    group_id      INT,
    agent_name    TEXT,
    root_cause    TEXT,
    explanation   TEXT,
    fix_template  TEXT,
    params        JSONB,
    sql_preview   TEXT,
    affected_rows INT,
    confidence    NUMERIC,
    risk          TEXT,
    needs_human   BOOLEAN,
    status        TEXT DEFAULT 'pending',   -- pending | approved | rejected | edited | auto_applied
    agent_input   JSONB,
    reviewer      TEXT,
    reviewed_at   TIMESTAMP,
    created_at    TIMESTAMP DEFAULT now()
)"""

HOSP = {"A": "Bệnh viện A", "B": "Bệnh viện B", "C": "Bệnh viện C"}


def suggest_icd(raw, valid):
    """Thử sửa các lỗi gõ phổ biến: nhầm chữ O với số 0, số 1 với chữ I, thừa/thiếu dấu chấm, thừa chữ số."""
    s = (raw or "").strip().upper()
    if len(s) < 3:
        return None
    if s[0] == "1":
        s = "I" + s[1:]
    s = s[0] + s[1:].replace("O", "0")
    compact = s.replace(".", "")
    norm = compact[:3] + "." + compact[3:] if len(compact) > 3 else compact
    for cand in (norm, norm[:5]):
        if cand in valid:
            return cand
    return None


def decide(g, valid_icd):
    """Trái tim của agent. Agent LLM thật sẽ thay hàm này (nhưng giữ nguyên định dạng trả về)."""
    et, gid, hosp, field, var, n = (g["error_type"], g["group_id"], g["hospital"],
                                    g["field"], g["variant"], g["n_findings"])
    h = HOSP.get(hosp, hosp)
    base = dict(fix_template="FLAG_FOR_REVIEW", params={}, sql_preview=None,
                confidence=0.50, risk="high", needs_human=True)

    if et == "unit" and var == "high":
        return dict(base, root_cause=f"{h} nhập creatinine theo µmol/L vào trường đơn vị mg/dL",
            explanation=f"{n} giá trị creatinine lớn hơn 15 mg/dL. Chia cho {FACTOR} đưa về khoảng sinh lý hợp lý (0,2–15 mg/dL).",
            fix_template="DIVIDE_BY_FACTOR", params={"field": "creatinine", "factor": FACTOR},
            sql_preview=("UPDATE silver.measurement m SET value_as_number = round(m.value_source_value::numeric / 88.4, 2)\n"
                         "FROM dq.findings f JOIN silver.visit_occurrence v ON v.visit_source_value = f.record_id\n"
                         f"WHERE f.group_id = {gid} AND m.visit_occurrence_id = v.visit_occurrence_id\n"
                         "  AND m.measurement_key = 'creatinine';"),
            confidence=0.97, risk="low", needs_human=False)

    if et == "unit" and var == "low":
        return dict(base, root_cause=f"{h} ghi creatinine theo mg/dL vào trường vốn quy ước µmol/L",
            explanation=f"{n} giá trị creatinine nhỏ hơn 0,2 mg/dL sau khi đổi đơn vị. Giá trị gốc nằm trong khoảng sinh lý nếu hiểu là mg/dL, nên cần dùng lại giá trị gốc.",
            fix_template="REINTERPRET_SOURCE_UNIT", params={"field": "creatinine", "source_unit": "mg/dL"},
            sql_preview=("UPDATE silver.measurement m SET value_as_number = round(m.value_source_value::numeric, 2)\n"
                         "FROM dq.findings f JOIN silver.visit_occurrence v ON v.visit_source_value = f.record_id\n"
                         f"WHERE f.group_id = {gid} AND m.visit_occurrence_id = v.visit_occurrence_id\n"
                         "  AND m.measurement_key = 'creatinine';"),
            confidence=0.97, risk="low", needs_human=False)

    if et == "duplicate":
        ids = (f"SELECT v.visit_occurrence_id FROM silver.visit_occurrence v "
               f"JOIN dq.findings f ON f.record_id = v.visit_source_value WHERE f.group_id = {gid}")
        return dict(base, root_cause=f"{h} gửi trùng bản ghi (cùng bệnh nhân, cùng ngày nhập/xuất viện)",
            explanation=f"{n} bản ghi trùng hoàn toàn với một bản ghi đến trước. Loại bỏ bản ghi đến sau, giữ bản gốc.",
            fix_template="DELETE_DUPLICATE", params={"keep": "earliest_record_id"},
            sql_preview=(f"DELETE FROM silver.measurement WHERE visit_occurrence_id IN ({ids});\n"
                         f"DELETE FROM silver.observation WHERE visit_occurrence_id IN ({ids});\n"
                         f"DELETE FROM silver.condition_occurrence WHERE visit_occurrence_id IN ({ids});\n"
                         f"DELETE FROM silver.visit_occurrence WHERE visit_occurrence_id IN ({ids});"),
            confidence=0.96, risk="medium", needs_human=False)

    if et == "coding":
        cand = suggest_icd(var, valid_icd)
        if cand:
            return dict(base, root_cause=f"{h} gõ sai mã ICD-10 \"{var}\"",
                explanation=f"Mã \"{var}\" không có trong bảng ánh xạ. Sửa lỗi gõ phổ biến cho ra \"{cand}\" hợp lệ.",
                fix_template="REPLACE_CODE", params={"from": var, "to": cand},
                sql_preview=("UPDATE silver.condition_occurrence c SET condition_source_value = '" + cand + "',\n"
                             "  condition_concept_name = (SELECT standard_name FROM vocab.icd_map WHERE icd10 = '" + cand + "')\n"
                             "FROM dq.findings f JOIN silver.visit_occurrence v ON v.visit_source_value = f.record_id\n"
                             f"WHERE f.group_id = {gid} AND c.visit_occurrence_id = v.visit_occurrence_id;"),
                confidence=0.85, risk="medium", needs_human=True)
        return dict(base, root_cause=f"{h} dùng mã ICD-10 \"{var}\" không hợp lệ",
            explanation=f"Không suy ra được mã đúng từ \"{var}\". Cần chuyên viên xác định.", confidence=0.30)

    texts = {
        "missing":  (f"{h} thiếu chỉ số bắt buộc {field}",
                     f"{n} lần khám không có {field}. Không thể đoán giá trị; cần bổ sung từ hồ sơ gốc."),
        "range":    (f"{h}: {field} nằm ngoài khoảng hợp lý",
                     f"{n} giá trị {field} ngoài khoảng sinh lý. Có thể là lỗi nhập hoặc ca bệnh thực sự cực đoan; cần chuyên gia xác nhận."),
        "temporal": (f"{h}: mâu thuẫn thứ tự thời gian ở {field}",
                     f"{n} bản ghi có {field} sớm hơn ngày nhập viện. Không xác định được ngày đúng; cần đối chiếu hồ sơ gốc."),
        "outlier":  (f"{h}: tổ hợp LVEF/NT-proBNP/NYHA bất thường",
                     f"{n} bản ghi có tổ hợp chỉ số hiếm gặp (ví dụ NT-proBNP rất thấp nhưng NYHA IV). Có thể sai nhập hoặc ca bệnh thật; cần bác sĩ đánh giá."),
    }
    rc, ex = texts.get(et, (f"{h}: lỗi {et}", f"{n} phát hiện loại {et}; cần người xem xét."))
    return dict(base, root_cause=rc, explanation=ex)


def main():
    conn = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))
    cur = conn.cursor()
    cur.execute(DDL)
    cur.execute("SELECT icd10 FROM vocab.icd_map")
    valid_icd = {r[0] for r in cur.fetchall()}

    cur.execute("SELECT group_id, error_type, rule_id, field, hospital, variant, n_findings, example_record "
                "FROM dq.error_groups ORDER BY group_id")
    cols = ["group_id", "error_type", "rule_id", "field", "hospital", "variant", "n_findings", "example_record"]
    groups = [dict(zip(cols, r)) for r in cur.fetchall()]
    if not groups:
        raise SystemExit("dq.error_groups trống. Hãy chạy src/sql/30_error_groups.sql trước.")

    policy = load_policy()
    cur.execute("DELETE FROM proposals.proposals WHERE agent_name = 'stub'")
    stats = {}
    for g in groups:
        cur.execute("SELECT record_id, observed_value, detail FROM dq.findings "
                    "WHERE group_id = %s ORDER BY finding_id LIMIT 3", (g["group_id"],))
        samples = [{"record_id": a, "observed_value": b, "detail": c} for a, b, c in cur.fetchall()]
        agent_input = dict(g, sample_findings=samples, policy=policy)
        p = apply_policy(decide(g, valid_icd), g, policy)
        cur.execute("""INSERT INTO proposals.proposals
            (group_id, agent_name, root_cause, explanation, fix_template, params, sql_preview,
             affected_rows, confidence, risk, needs_human, status, agent_input)
            VALUES (%s,'stub',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (g["group_id"], p["root_cause"], p["explanation"], p["fix_template"], Json(p["params"]),
             p["sql_preview"], g["n_findings"], p["confidence"], p["risk"], p["needs_human"],
             "pending" if p["needs_human"] else "auto_pending", Json(agent_input, dumps=lambda o: json.dumps(o, default=str))))
        s = stats.setdefault(g["error_type"], [0, 0, 0, 0])
        s[0] += 1; s[1] += g["n_findings"]
        if p["needs_human"]:
            s[2] += 1; s[3] += g["n_findings"]
    conn.commit(); conn.close()

    print(f"\n{'Loại lỗi':<11}{'Nhóm':>6}{'Phát hiện':>11}{'Nhóm cần duyệt':>16}{'Phát hiện cần duyệt':>21}")
    print("-" * 65)
    T = [0, 0, 0, 0]
    for et, s in sorted(stats.items()):
        print(f"{et:<11}{s[0]:>6}{s[1]:>11}{s[2]:>16}{s[3]:>21}")
        T = [a + b for a, b in zip(T, s)]
    print("-" * 65)
    print(f"{'TỔNG':<11}{T[0]:>6}{T[1]:>11}{T[2]:>16}{T[3]:>21}")
    print(f"\nHuman-review rate theo phát hiện : {T[3] / T[1]:.1%}")
    print(f"Human-review rate theo nhóm      : {T[2] / T[0]:.1%}  (số quyết định con người phải đưa ra)")

if __name__ == "__main__":
    main()