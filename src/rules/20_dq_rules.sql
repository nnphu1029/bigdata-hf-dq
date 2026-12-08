-- =====================================================================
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

-- R1_MISSING_REQUIRED: thiếu chỉ số bắt buộc
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, detail)
SELECT v.visit_source_value, v.person_id, 'R1_MISSING_REQUIRED', 'missing', k.key, 'medium',
       'Thiếu chỉ số bắt buộc ' || k.key
FROM silver.visit_occurrence v
CROSS JOIN (VALUES ('lvef'), ('nt_probnp')) AS k(key)
LEFT JOIN silver.measurement m
       ON m.visit_occurrence_id = v.visit_occurrence_id AND m.measurement_key = k.key
WHERE m.measurement_id IS NULL;

-- R2_UNIT_CREATININE: sai đơn vị (giá trị chỉ hợp lý nếu nhân hoặc chia 88.4)
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, observed_value, detail)
SELECT v.visit_source_value, v.person_id, 'R2_UNIT_CREATININE', 'unit', 'creatinine', 'critical',
       m.value_as_number::text,
       CASE WHEN m.value_as_number > 15
            THEN 'Nghi sai đơn vị: chia 88.4 sẽ hợp lý'
            ELSE 'Nghi sai đơn vị: nhân 88.4 sẽ hợp lý' END
FROM silver.measurement m
JOIN silver.visit_occurrence v USING (visit_occurrence_id)
WHERE m.measurement_key = 'creatinine'
  AND ( (m.value_as_number > 15 AND m.value_as_number / 88.4 BETWEEN 0.2 AND 15)
     OR (m.value_as_number < 0.2 AND m.value_as_number * 88.4 BETWEEN 0.2 AND 15) );

-- R3_RANGE: ngoài khoảng hợp lý (loại trừ các ca đã giải thích được bằng sai đơn vị)
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, observed_value, detail)
SELECT v.visit_source_value, v.person_id, 'R3_RANGE', 'range', m.measurement_key, 'critical',
       m.value_as_number::text,
       'Ngoài khoảng hợp lý [' || mp.lo || ', ' || mp.hi || '] ' || mp.unit
FROM silver.measurement m
JOIN silver.visit_occurrence v USING (visit_occurrence_id)
JOIN (VALUES ('lvef', 10, 80, '%'), ('nt_probnp', 5, 35000, 'pg/mL'), ('creatinine', 0.2, 15, 'mg/dL'), ('potassium', 2, 8, 'mmol/L')) AS mp(measurement_key, lo, hi, unit) ON mp.measurement_key = m.measurement_key
WHERE (m.value_as_number < mp.lo OR m.value_as_number > mp.hi)
  AND NOT EXISTS (SELECT 1 FROM dq.findings f
                  WHERE f.record_id = v.visit_source_value AND f.error_type = 'unit');

-- R4_DISCHARGE_BEFORE_ADMIT: xuất viện trước nhập viện
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, observed_value, detail)
SELECT visit_source_value, person_id, 'R4_DISCHARGE_BEFORE_ADMIT', 'temporal', 'discharge_date', 'critical',
       visit_end_date::text, 'Ngày xuất viện ' || visit_end_date || ' trước ngày nhập viện ' || visit_start_date
FROM silver.visit_occurrence
WHERE visit_end_date < visit_start_date;

-- R5_DEATH_BEFORE_VISIT: tử vong trước nhập viện
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, observed_value, detail)
SELECT v.visit_source_value, v.person_id, 'R5_DEATH_BEFORE_VISIT', 'temporal', 'death_date', 'critical',
       d.death_date::text, 'Ngày tử vong ' || d.death_date || ' trước ngày nhập viện ' || v.visit_start_date
FROM silver.visit_occurrence v
JOIN silver.death d ON d.person_id = v.person_id
WHERE d.death_date < v.visit_start_date;

-- R6_UNMAPPED_ICD: mã ICD-10 không ánh xạ được sang khái niệm chuẩn
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, observed_value, detail)
SELECT v.visit_source_value, v.person_id, 'R6_UNMAPPED_ICD', 'coding', 'icd10', 'medium',
       c.condition_source_raw, 'Mã ICD-10 "' || c.condition_source_raw || '" không có trong bảng ánh xạ'
FROM silver.condition_occurrence c
JOIN silver.visit_occurrence v USING (visit_occurrence_id)
WHERE c.condition_concept_name IS NULL;

-- R7_DUPLICATE_VISIT: trùng lặp (cùng bệnh nhân, cùng ngày nhập và xuất viện), gắn cờ bản ghi đến sau
INSERT INTO dq.findings (record_id, person_id, rule_id, error_type, field, severity, observed_value, detail)
SELECT visit_source_value, person_id, 'R7_DUPLICATE_VISIT', 'duplicate', 'record', 'medium',
       visit_source_value, 'Trùng với bản ghi ' || first_id
FROM (
  SELECT visit_source_value, person_id,
         row_number() OVER w AS rn,
         first_value(visit_source_value) OVER w AS first_id
  FROM silver.visit_occurrence
  WINDOW w AS (PARTITION BY person_id, visit_start_date, visit_end_date
               ORDER BY visit_source_value COLLATE "C")
) t
WHERE rn > 1;


CREATE INDEX ON dq.findings (record_id, error_type);
ANALYZE dq.findings;

SELECT error_type, count(*) AS so_phat_hien FROM dq.findings GROUP BY 1 ORDER BY 2 DESC;
