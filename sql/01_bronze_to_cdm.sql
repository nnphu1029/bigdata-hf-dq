-- Nguồn demo: chuẩn hóa cấu trúc, giữ giá trị đo và đơn vị để DQ kiểm tra.
CREATE TEMP TABLE demo_source ON COMMIT DROP AS
WITH source AS (
    SELECT 'A' AS hospital, ma_ban_ghi AS record_id, ma_bn AS patient_id,
           gioi_tinh AS gender_source, CASE gioi_tinh WHEN 'Nam' THEN 8507 WHEN 'Nu' THEN 8532 ELSE 0 END AS gender_id,
           nam_sinh::integer AS birth_year, to_date(ngay_nhap, 'DD/MM/YYYY') AS event_date,
           icd10 AS icd, lvef_pct AS lvef, nt_probnp_pgml AS ntprobnp, 'pg/mL' AS ntprobnp_unit,
           creatinine_mgdl AS creatinine, 'mg/dL' AS creatinine_unit, kali AS potassium, to_jsonb(a) AS raw
    FROM bronze.hospital_a a
    UNION ALL
    SELECT 'B', record_id, patient_id, sex, CASE sex WHEN 'M' THEN 8507 WHEN 'F' THEN 8532 ELSE 0 END,
           birth_year::integer, admit_dt::date, dx_code, ef, ntprobnp_ngl, 'ng/L',
           creat_umol, 'umol/L', k_mmol, to_jsonb(b)
    FROM bronze.hospital_b b
    UNION ALL
    SELECT 'C', id, pid, gender, CASE gender WHEN '1' THEN 8507 WHEN '2' THEN 8532 ELSE 0 END,
           yob::integer, admission::date, icd, lvef, ntprobnp, 'pg/mL',
           creat, 'mg/dL', potassium, to_jsonb(c)
    FROM bronze.hospital_c c
)
SELECT row_number() OVER (ORDER BY record_id)::integer AS event_id,
       dense_rank() OVER (ORDER BY hospital, patient_id)::integer AS person_id, source.*
FROM source;

INSERT INTO cdm.person (person_id, gender_concept_id, year_of_birth, race_concept_id,
                        ethnicity_concept_id, care_site_id, person_source_value, gender_source_value)
SELECT DISTINCT ON (person_id) person_id, gender_id, birth_year, 0, 0,
       CASE hospital WHEN 'A' THEN 1 WHEN 'B' THEN 2 ELSE 3 END, patient_id, gender_source
FROM demo_source
ORDER BY person_id, event_id;

INSERT INTO cdm.condition_occurrence (condition_occurrence_id, person_id, condition_concept_id,
                                      condition_start_date, condition_end_date, condition_type_concept_id,
                                      condition_source_value)
SELECT s.event_id, s.person_id,
       COALESCE(NULLIF(s.raw->>'condition_concept_override', '')::numeric::integer, concepts.id, 0),
       s.event_date, NULLIF(s.raw->>'condition_end', '')::date, 0, s.icd
FROM demo_source s
-- Concept ID giả lập để demo tiền sử chẩn đoán theo từng concept.
LEFT JOIN (VALUES ('I500', 2000000111), ('I501', 2000000112), ('I509', 2000000113),
                  ('I110', 2000000114), ('I130', 2000000115)) concepts(code, id)
    ON concepts.code = replace(s.icd, '.', '')
WHERE NULLIF(s.icd, '') IS NOT NULL;

INSERT INTO cdm.measurement (measurement_id, person_id, measurement_concept_id, measurement_date,
                             measurement_type_concept_id, value_as_number, measurement_source_value,
                             unit_source_value, value_source_value, range_low, range_high)
SELECT row_number() OVER (ORDER BY s.event_id, m.label)::integer, s.person_id, 0, s.event_date,
       0, NULLIF(m.value, '')::double precision, m.label, m.unit, NULLIF(m.value, ''),
       m.range_low, m.range_high
FROM demo_source s
CROSS JOIN LATERAL (VALUES
    ('LVEF', s.lvef, '%', NULL,
        NULLIF(s.raw->>'lvef_range_low', '')::double precision,
        NULLIF(s.raw->>'lvef_range_high', '')::double precision),
    ('NT-proBNP', s.ntprobnp, s.ntprobnp_unit, NULL, NULL, NULL),
    ('Creatinine', s.creatinine, COALESCE(NULLIF(s.raw->>'creatinine_unit_override', ''), s.creatinine_unit),
        NULL, NULL, NULL),
    ('Potassium', s.potassium, 'mmol/L', NULL, NULL, NULL),
    ('BNP', s.raw->>'bnp', 'pg/mL', 'bnp', NULL, NULL),
    ('Heart rate', s.raw->>'heart_rate', '/min', 'heart_rate', NULL, NULL),
    ('Systolic BP', s.raw->>'systolic_bp', 'mmHg', 'systolic_bp', NULL, NULL),
    ('Diastolic BP', s.raw->>'diastolic_bp', 'mmHg', 'diastolic_bp', NULL, NULL)
) m(label, value, unit, source_key, range_low, range_high)
WHERE m.source_key IS NULL OR s.raw ? m.source_key;

INSERT INTO cdm.drug_exposure (drug_exposure_id, person_id, drug_concept_id, drug_exposure_start_date,
                               drug_exposure_end_date, drug_type_concept_id, days_supply, drug_source_value)
SELECT event_id, person_id, 0, (raw->>'drug_start')::date, (raw->>'drug_end')::date,
       0, (raw->>'drug_days_supply')::integer, raw->>'drug_code'
FROM demo_source
WHERE NULLIF(raw->>'drug_code', '') IS NOT NULL;
