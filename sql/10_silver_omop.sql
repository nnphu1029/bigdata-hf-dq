-- =====================================================================
-- BRONZE -> SILVER (OMOP CDM rút gọn)
-- Nguyên tắc: chỉ ĐỔI QUY ƯỚC (ngày, giới, mã ICD, đơn vị theo quy ước
-- của từng bệnh viện). KHÔNG sửa lỗi dữ liệu - việc phát hiện lỗi để
-- bước sau làm. Giá trị gốc luôn giữ trong các cột *_source_value.
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS vocab;

-- ---------- Bảng ánh xạ khái niệm (thay cho bộ Vocabulary đầy đủ) -----
DROP TABLE IF EXISTS vocab.measurement_map CASCADE;
CREATE TABLE vocab.measurement_map (
    measurement_key  TEXT PRIMARY KEY,
    standard_system  TEXT,
    standard_code    TEXT,   -- CẦN XÁC NHẬN lại trên athena.ohdsi.org
    standard_name    TEXT,
    standard_unit    TEXT,
    plausible_min    NUMERIC,  -- dùng cho luật kiểm tra phạm vi ở bước sau
    plausible_max    NUMERIC
);
INSERT INTO vocab.measurement_map VALUES
 ('lvef',      'LOINC', '10230-1', 'LVEF',                 '%',      10,  80),
 ('nt_probnp', 'LOINC', '33762-6', 'NT-proBNP',            'pg/mL',   5,  35000),
 ('creatinine','LOINC', '2160-0',  'Creatinine (serum)',   'mg/dL',   0.2, 15),
 ('potassium', 'LOINC', '2823-3',  'Potassium (serum)',    'mmol/L',  2.0, 8.0);

DROP TABLE IF EXISTS vocab.icd_map CASCADE;
CREATE TABLE vocab.icd_map (
    icd10 TEXT PRIMARY KEY,
    standard_name TEXT
);
INSERT INTO vocab.icd_map VALUES
 ('I50.0', 'Congestive heart failure'),
 ('I50.1', 'Left ventricular failure'),
 ('I50.9', 'Heart failure, unspecified'),
 ('I11.0', 'Hypertensive heart disease with heart failure'),
 ('I13.0', 'Hypertensive heart and renal disease with heart failure');

-- ---------- Bảng trung gian: gộp 3 bệnh viện về MỘT quy ước -----------
DROP TABLE IF EXISTS silver.stg_records CASCADE;
CREATE TABLE silver.stg_records AS
SELECT 'A'::text AS hospital,
       ma_ban_ghi AS record_id, ma_bn AS patient_id,
       gioi_tinh AS sex_src,
       CASE gioi_tinh WHEN 'Nam' THEN 'M' WHEN 'Nu' THEN 'F' END AS sex,
       nam_sinh::int AS birth_year,
       to_date(NULLIF(ngay_nhap,''),'DD/MM/YYYY')      AS admit_date,
       to_date(NULLIF(ngay_ra,''),'DD/MM/YYYY')        AS discharge_date,
       to_date(NULLIF(ngay_tu_vong,''),'DD/MM/YYYY')   AS death_date,
       icd10 AS icd_src,
       icd10 AS icd,
       NULLIF(lvef_pct,'')::numeric        AS lvef,
       NULLIF(nt_probnp_pgml,'')::numeric  AS nt_probnp,
       NULLIF(creatinine_mgdl,'')::numeric AS creat_mgdl,
       creatinine_mgdl AS creat_src, 'mg/dL'::text AS creat_unit_src,
       NULLIF(kali,'')::numeric AS potassium,
       CASE nyha WHEN 'I' THEN 1 WHEN 'II' THEN 2 WHEN 'III' THEN 3 WHEN 'IV' THEN 4 END AS nyha,
       nyha AS nyha_src
FROM bronze.hospital_a
UNION ALL
SELECT 'B', record_id, patient_id,
       sex, sex,
       birth_year::int,
       NULLIF(admit_dt,'')::date, NULLIF(discharge_dt,'')::date, NULLIF(death_dt,'')::date,
       dx_code, dx_code,
       NULLIF(ef,'')::numeric,
       NULLIF(ntprobnp_ngl,'')::numeric,           -- ng/L = pg/mL
       round(NULLIF(creat_umol,'')::numeric / 88.4, 3),   -- µmol/L -> mg/dL
       creat_umol, 'umol/L',
       NULLIF(k_mmol,'')::numeric,
       NULLIF(nyha_class,'')::int, nyha_class
FROM bronze.hospital_b
UNION ALL
SELECT 'C', id, pid,
       gender,
       CASE gender WHEN '1' THEN 'M' WHEN '2' THEN 'F' END,
       yob::int,
       NULLIF(admission,'')::date, NULLIF(discharge,'')::date, NULLIF(death,'')::date,
       icd,
       CASE WHEN icd !~ '\.' AND length(icd) > 3
            THEN left(icd,3) || '.' || substr(icd,4) ELSE icd END,
       NULLIF(lvef,'')::numeric, NULLIF(ntprobnp,'')::numeric,
       NULLIF(creat,'')::numeric, creat, 'mg/dL',
       NULLIF(potassium,'')::numeric,
       NULLIF(nyha,'')::int, nyha
FROM bronze.hospital_c;
CREATE INDEX ON silver.stg_records (record_id);

-- ---------- Các bảng OMOP rút gọn ------------------------------------
DROP TABLE IF EXISTS silver.measurement, silver.observation, silver.death,
    silver.condition_occurrence, silver.visit_occurrence, silver.person,
    silver.care_site CASCADE;

CREATE TABLE silver.care_site (
    care_site_id BIGINT PRIMARY KEY,
    care_site_name TEXT,
    care_site_source_value TEXT
);
INSERT INTO silver.care_site VALUES
 (1, 'Benh vien A', 'A'), (2, 'Benh vien B', 'B'), (3, 'Benh vien C', 'C');

CREATE TABLE silver.person AS
SELECT row_number() OVER (ORDER BY patient_id)::bigint AS person_id,
       patient_id AS person_source_value,
       sex        AS gender_code,
       sex_src    AS gender_source_value,
       birth_year AS year_of_birth,
       CASE hospital WHEN 'A' THEN 1 WHEN 'B' THEN 2 ELSE 3 END AS care_site_id
FROM (SELECT DISTINCT ON (patient_id) * FROM silver.stg_records
      ORDER BY patient_id, record_id) s;
ALTER TABLE silver.person ADD PRIMARY KEY (person_id);
CREATE UNIQUE INDEX ON silver.person (person_source_value);

CREATE TABLE silver.visit_occurrence AS
SELECT row_number() OVER (ORDER BY s.record_id)::bigint AS visit_occurrence_id,
       p.person_id,
       p.care_site_id,
       s.admit_date     AS visit_start_date,
       s.discharge_date AS visit_end_date,
       s.record_id      AS visit_source_value
FROM silver.stg_records s
JOIN silver.person p ON p.person_source_value = s.patient_id;
ALTER TABLE silver.visit_occurrence ADD PRIMARY KEY (visit_occurrence_id);
CREATE UNIQUE INDEX ON silver.visit_occurrence (visit_source_value);
CREATE INDEX ON silver.visit_occurrence (person_id);

CREATE TABLE silver.condition_occurrence AS
SELECT row_number() OVER (ORDER BY v.visit_occurrence_id)::bigint AS condition_occurrence_id,
       v.person_id, v.visit_occurrence_id,
       v.visit_start_date  AS condition_start_date,
       s.icd               AS condition_source_value,   -- ICD-10 đã chuẩn hóa dấu chấm
       s.icd_src           AS condition_source_raw,     -- giá trị gốc từ bệnh viện
       m.standard_name     AS condition_concept_name    -- NULL nếu không ánh xạ được
FROM silver.stg_records s
JOIN silver.visit_occurrence v ON v.visit_source_value = s.record_id
LEFT JOIN vocab.icd_map m ON m.icd10 = s.icd;
ALTER TABLE silver.condition_occurrence ADD PRIMARY KEY (condition_occurrence_id);

CREATE TABLE silver.measurement (
    measurement_id BIGSERIAL PRIMARY KEY,
    person_id BIGINT,
    visit_occurrence_id BIGINT,
    measurement_date DATE,
    measurement_key TEXT,            -- lvef / nt_probnp / creatinine / potassium
    measurement_code TEXT,           -- mã LOINC
    value_as_number NUMERIC,         -- đã quy về đơn vị chuẩn
    unit_standard TEXT,
    value_source_value TEXT,         -- giá trị gốc
    unit_source_value TEXT           -- đơn vị gốc
);
INSERT INTO silver.measurement
 (person_id, visit_occurrence_id, measurement_date, measurement_key, measurement_code,
  value_as_number, unit_standard, value_source_value, unit_source_value)
SELECT v.person_id, v.visit_occurrence_id, v.visit_start_date, x.k, m.standard_code,
       x.val, m.standard_unit, x.src, x.unit_src
FROM silver.stg_records s
JOIN silver.visit_occurrence v ON v.visit_source_value = s.record_id
CROSS JOIN LATERAL (VALUES
  ('lvef',       s.lvef,       s.lvef::text,       '%'),
  ('nt_probnp',  s.nt_probnp,  s.nt_probnp::text,  'pg/mL'),
  ('creatinine', s.creat_mgdl, s.creat_src,        s.creat_unit_src),
  ('potassium',  s.potassium,  s.potassium::text,  'mmol/L')
) AS x(k, val, src, unit_src)
JOIN vocab.measurement_map m ON m.measurement_key = x.k
WHERE x.val IS NOT NULL;      -- giá trị thiếu = KHÔNG có dòng (bước sau phát hiện)
CREATE INDEX ON silver.measurement (visit_occurrence_id);
CREATE INDEX ON silver.measurement (measurement_key);

CREATE TABLE silver.observation AS
SELECT row_number() OVER (ORDER BY v.visit_occurrence_id)::bigint AS observation_id,
       v.person_id, v.visit_occurrence_id,
       v.visit_start_date AS observation_date,
       'nyha_class'::text AS observation_key,
       s.nyha::numeric    AS value_as_number,
       s.nyha_src         AS value_source_value
FROM silver.stg_records s
JOIN silver.visit_occurrence v ON v.visit_source_value = s.record_id
WHERE s.nyha IS NOT NULL;
ALTER TABLE silver.observation ADD PRIMARY KEY (observation_id);

CREATE TABLE silver.death AS
SELECT DISTINCT ON (v.person_id)
       v.person_id, s.death_date, v.visit_occurrence_id
FROM silver.stg_records s
JOIN silver.visit_occurrence v ON v.visit_source_value = s.record_id
WHERE s.death_date IS NOT NULL
ORDER BY v.person_id, s.death_date;
ALTER TABLE silver.death ADD PRIMARY KEY (person_id);

ANALYZE;
