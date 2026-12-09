"""
BỘ SINH LUẬT: đọc src/rules/rules.json và sinh ra src/rules/20_dq_rules.sql.
Mọi bước khác (chạy pipeline, re-check, benchmark) vẫn dùng file src/rules/20_dq_rules.sql như cũ.

CLI:
  python src/rules/engine.py            # sinh src/rules/20_dq_rules.sql từ config (tạo config mặc định nếu chưa có)
  python src/rules/engine.py --reset    # ghi lại cấu hình mặc định rồi sinh SQL
"""
import json, math, pathlib, re, sys
from tempfile import NamedTemporaryFile

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONFIG = ROOT / "rules" / "rules.json"
OUT = ROOT / "rules" / "20_dq_rules.sql"

RULE_TYPES = ["required_measurement", "unit_factor", "range", "discharge_before_admit",
              "death_before_visit", "icd_unmapped", "duplicate_visit", "custom_sql"]
SEVERITIES = ["critical", "high", "medium"]
IDENT = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
FORBIDDEN_CUSTOM = re.compile(
    r"\b(DROP|DELETE|UPDATE|INSERT|TRUNCATE|ALTER|CREATE|GRANT|REVOKE|COPY)\b|;", re.I)


def default_config():
    return {"rules": [
        {"id": "R1_MISSING_REQUIRED", "type": "required_measurement", "enabled": True,
         "error_type": "missing", "severity": "medium", "params": {"fields": ["lvef", "nt_probnp"]}},
        {"id": "R2_UNIT_CREATININE", "type": "unit_factor", "enabled": True,
         "error_type": "unit", "severity": "critical",
         "params": {"field": "creatinine", "factor": 88.4, "min": 0.2, "max": 15}},
        {"id": "R3_RANGE", "type": "range", "enabled": True, "error_type": "range", "severity": "critical",
         "params": {"fields": {
             "lvef": {"min": 10, "max": 80, "unit": "%"},
             "nt_probnp": {"min": 5, "max": 35000, "unit": "pg/mL"},
             "creatinine": {"min": 0.2, "max": 15, "unit": "mg/dL"},
             "potassium": {"min": 2.0, "max": 8.0, "unit": "mmol/L"}}}},
        {"id": "R4_DISCHARGE_BEFORE_ADMIT", "type": "discharge_before_admit", "enabled": True,
         "error_type": "temporal", "severity": "critical", "params": {}},
        {"id": "R5_DEATH_BEFORE_VISIT", "type": "death_before_visit", "enabled": True,
         "error_type": "temporal", "severity": "critical", "params": {}},
        {"id": "R6_UNMAPPED_ICD", "type": "icd_unmapped", "enabled": True,
         "error_type": "coding", "severity": "medium", "params": {}},
        {"id": "R7_DUPLICATE_VISIT", "type": "duplicate_visit", "enabled": True,
         "error_type": "duplicate", "severity": "medium", "params": {}},
    ]}


def load_config():
    if not CONFIG.exists():
        save_config(default_config())
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def save_config(cfg):
    _write_text(CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2))


def _write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        staged = pathlib.Path(temp.name)
        try:
            temp.write(content)
        except Exception:
            temp.close()
            staged.unlink()
            raise
    try:
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


# ------------------------------------------------------------------ kiểm tra
def validate_custom_sql(sql):
    s = (sql or "").strip()
    if not re.match(r"^(SELECT|WITH)\b", s, re.I):
        raise ValueError("SQL tự viết phải bắt đầu bằng SELECT hoặc WITH")
    if FORBIDDEN_CUSTOM.search(s):
        raise ValueError("SQL tự viết không được chứa dấu ; hoặc lệnh ghi/xóa (DROP, DELETE, UPDATE, INSERT, ...)")
    return s


def validate_config(cfg):
    """Trả về danh sách lỗi (rỗng nếu hợp lệ)."""
    errs, seen = [], set()
    for r in cfg.get("rules", []):
        rid = r.get("id", "")
        if not IDENT.match(rid):
            errs.append(f"Mã luật không hợp lệ: '{rid}' (chỉ chữ, số, gạch dưới; bắt đầu bằng chữ)")
        if rid in seen:
            errs.append(f"Trùng mã luật: {rid}")
        seen.add(rid)
        if r.get("type") not in RULE_TYPES:
            errs.append(f"{rid}: loại luật không hỗ trợ ({r.get('type')})")
        if r.get("severity") not in SEVERITIES:
            errs.append(f"{rid}: mức nghiêm trọng phải thuộc {SEVERITIES}")
        if not IDENT.match(str(r.get("error_type", ""))):
            errs.append(f"{rid}: error_type không hợp lệ")
        p = r.get("params", {})
        try:
            if r["type"] == "required_measurement":
                assert p["fields"] and all(IDENT.match(f) for f in p["fields"]), "danh sách trường không hợp lệ"
            elif r["type"] == "unit_factor":
                assert IDENT.match(p["field"]), "tên trường không hợp lệ"
                factor, lo, hi = (float(p[key]) for key in ("factor", "min", "max"))
                assert all(map(math.isfinite, (factor, lo, hi))) and factor > 0 and lo < hi, "cần số hữu hạn, hệ số > 0 và min < max"
            elif r["type"] == "range":
                assert p["fields"], "chưa có trường nào"
                for f, t in p["fields"].items():
                    assert IDENT.match(f), f"tên trường không hợp lệ: {f}"
                    lo, hi = float(t["min"]), float(t["max"])
                    assert math.isfinite(lo) and math.isfinite(hi) and lo < hi, f"{f}: cần giới hạn hữu hạn và min < max"
            elif r["type"] == "custom_sql":
                validate_custom_sql(p.get("sql"))
        except (AssertionError, KeyError, ValueError, TypeError) as e:
            errs.append(f"{rid}: {e}")
    return errs


# ------------------------------------------------------------------ sinh SQL
def q(s):
    return "'" + str(s).replace("'", "''") + "'"


def num(x):
    return f"{float(x):g}"


COLS = "(record_id, person_id, rule_id, error_type, field, severity, observed_value, detail)"


def t_required(r):
    p = r["params"]
    vals = ", ".join(f"({q(f)})" for f in p["fields"])
    return f"""-- {r['id']}: thiếu chỉ số bắt buộc
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, detail)
SELECT v.visit_source_value, v.person_id, {q(r['id'])}, {q(r['error_type'])}, k.key, {q(r['severity'])},
       'Thiếu chỉ số bắt buộc ' || k.key
FROM silver.visit_occurrence v
CROSS JOIN (VALUES {vals}) AS k(key)
LEFT JOIN silver.measurement m
       ON m.visit_occurrence_id = v.visit_occurrence_id AND m.measurement_key = k.key
WHERE m.measurement_id IS NULL;"""


def t_unit(r):
    p = r["params"]
    f, lo, hi = num(p["factor"]), num(p["min"]), num(p["max"])
    return f"""-- {r['id']}: sai đơn vị (giá trị chỉ hợp lý nếu nhân hoặc chia {f})
INSERT INTO dq.findings {COLS}
SELECT v.visit_source_value, v.person_id, {q(r['id'])}, {q(r['error_type'])}, {q(p['field'])}, {q(r['severity'])},
       m.value_as_number::text,
       CASE WHEN m.value_as_number > {hi}
            THEN 'Nghi sai đơn vị: chia {f} sẽ hợp lý'
            ELSE 'Nghi sai đơn vị: nhân {f} sẽ hợp lý' END
FROM silver.measurement m
JOIN silver.visit_occurrence v USING (visit_occurrence_id)
WHERE m.measurement_key = {q(p['field'])}
  AND ( (m.value_as_number > {hi} AND m.value_as_number / {f} BETWEEN {lo} AND {hi})
     OR (m.value_as_number < {lo} AND m.value_as_number * {f} BETWEEN {lo} AND {hi}) );"""


def t_range(r):
    rows = ", ".join(f"({q(k)}, {num(t['min'])}, {num(t['max'])}, {q(t.get('unit', ''))})"
                     for k, t in r["params"]["fields"].items())
    return f"""-- {r['id']}: ngoài khoảng hợp lý (loại trừ các ca đã giải thích được bằng sai đơn vị)
INSERT INTO dq.findings {COLS}
SELECT v.visit_source_value, v.person_id, {q(r['id'])}, {q(r['error_type'])}, m.measurement_key, {q(r['severity'])},
       m.value_as_number::text,
       'Ngoài khoảng hợp lý [' || mp.lo || ', ' || mp.hi || '] ' || mp.unit
FROM silver.measurement m
JOIN silver.visit_occurrence v USING (visit_occurrence_id)
JOIN (VALUES {rows}) AS mp(measurement_key, lo, hi, unit) ON mp.measurement_key = m.measurement_key
WHERE (m.value_as_number < mp.lo OR m.value_as_number > mp.hi)
  AND NOT EXISTS (SELECT 1 FROM dq.findings f
                  WHERE f.record_id = v.visit_source_value AND f.error_type = 'unit');"""


def t_discharge(r):
    return f"""-- {r['id']}: xuất viện trước nhập viện
INSERT INTO dq.findings {COLS}
SELECT visit_source_value, person_id, {q(r['id'])}, {q(r['error_type'])}, 'discharge_date', {q(r['severity'])},
       visit_end_date::text, 'Ngày xuất viện ' || visit_end_date || ' trước ngày nhập viện ' || visit_start_date
FROM silver.visit_occurrence
WHERE visit_end_date < visit_start_date;"""


def t_death(r):
    return f"""-- {r['id']}: tử vong trước nhập viện
INSERT INTO dq.findings {COLS}
SELECT v.visit_source_value, v.person_id, {q(r['id'])}, {q(r['error_type'])}, 'death_date', {q(r['severity'])},
       d.death_date::text, 'Ngày tử vong ' || d.death_date || ' trước ngày nhập viện ' || v.visit_start_date
FROM silver.visit_occurrence v
JOIN silver.death d ON d.person_id = v.person_id
WHERE d.death_date < v.visit_start_date;"""


def t_icd(r):
    return f"""-- {r['id']}: mã ICD-10 không ánh xạ được sang khái niệm chuẩn
INSERT INTO dq.findings {COLS}
SELECT v.visit_source_value, v.person_id, {q(r['id'])}, {q(r['error_type'])}, 'icd10', {q(r['severity'])},
       c.condition_source_raw, 'Mã ICD-10 "' || c.condition_source_raw || '" không có trong bảng ánh xạ'
FROM silver.condition_occurrence c
JOIN silver.visit_occurrence v USING (visit_occurrence_id)
WHERE c.condition_concept_name IS NULL;"""


def t_dup(r):
    return f"""-- {r['id']}: trùng lặp (cùng bệnh nhân, cùng ngày nhập và xuất viện), gắn cờ bản ghi đến sau
INSERT INTO dq.findings {COLS}
SELECT visit_source_value, person_id, {q(r['id'])}, {q(r['error_type'])}, 'record', {q(r['severity'])},
       visit_source_value, 'Trùng với bản ghi ' || first_id
FROM (
  SELECT visit_source_value, person_id,
         row_number() OVER w AS rn,
         first_value(visit_source_value) OVER w AS first_id
  FROM silver.visit_occurrence
  WINDOW w AS (PARTITION BY person_id, visit_start_date, visit_end_date
               ORDER BY visit_source_value COLLATE "C")
) t
WHERE rn > 1;"""


def t_custom(r):
    sql = validate_custom_sql(r["params"]["sql"])
    return f"""-- {r['id']}: luật tự viết (SQL phải trả về record_id, person_id, field, observed_value, detail)
INSERT INTO dq.findings {COLS}
SELECT x.record_id, x.person_id, {q(r['id'])}, {q(r['error_type'])}, x.field, {q(r['severity'])},
       x.observed_value::text, x.detail
FROM (
{sql}
) x;"""


BUILDERS = {"required_measurement": t_required, "unit_factor": t_unit, "range": t_range,
            "discharge_before_admit": t_discharge, "death_before_visit": t_death,
            "icd_unmapped": t_icd, "duplicate_visit": t_dup, "custom_sql": t_custom}

HEADER = """-- =====================================================================
-- FILE ĐƯỢC SINH TỰ ĐỘNG từ src/rules/rules.json bởi src/rules/engine.py.
-- KHÔNG sửa tay file này: hãy sửa luật ở trang "Luật kiểm tra" hoặc trong src/rules/rules.json
-- rồi chạy: python src/rules/engine.py
-- =====================================================================
DROP TABLE IF EXISTS dq.findings CASCADE;
CREATE TABLE dq.findings (
    finding_id     BIGSERIAL PRIMARY KEY,
    record_id      TEXT NOT NULL,
    person_id      BIGINT,
    rule_id        TEXT NOT NULL,
    error_type     TEXT NOT NULL,
    field          TEXT,
    severity       TEXT,
    observed_value TEXT,
    detail         TEXT,
    detected_by    TEXT DEFAULT 'rule'
);
"""

FOOTER = """
CREATE INDEX ON dq.findings (record_id, error_type);
ANALYZE dq.findings;

SELECT error_type, count(*) AS so_phat_hien FROM dq.findings GROUP BY 1 ORDER BY 2 DESC;
"""


def build_sql(cfg):
    errs = validate_config(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    parts = [HEADER]
    for r in cfg["rules"]:
        if r.get("enabled", True):
            parts.append(BUILDERS[r["type"]](r) + "\n")
    parts.append(FOOTER)
    return "\n".join(parts)


def write_sql(cfg=None):
    cfg = cfg or load_config()
    sql = build_sql(cfg)
    _write_text(OUT, sql)
    return sql


def update_config(cfg):
    """Kiểm tra và sinh SQL trước khi cập nhật cấu hình và tệp backend."""
    sql = build_sql(cfg)
    previous = load_config()
    save_config(cfg)
    try:
        _write_text(OUT, sql)
    except OSError:
        save_config(previous)
        raise


if __name__ == "__main__":
    if "--reset" in sys.argv:
        save_config(default_config())
    sql = write_sql()
    n = sum(1 for r in load_config()["rules"] if r.get("enabled", True))
    print(f"Đã sinh {OUT} từ {CONFIG} ({n} luật đang bật)")
