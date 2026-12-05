-- =====================================================================
-- BƯỚC 7a: GOM NHÓM LỖI
-- Chữ ký nhóm = loại lỗi + luật + trường + bệnh viện + biến thể
-- (biến thể: chiều sai đơn vị, hoặc mã ICD gốc bị sai)
-- =====================================================================
ALTER TABLE dq.findings ADD COLUMN IF NOT EXISTS group_id INT;

DROP TABLE IF EXISTS dq.finding_keys CASCADE;
CREATE TABLE dq.finding_keys AS
SELECT f.finding_id, f.record_id, f.error_type, f.rule_id, f.field,
       cs.care_site_source_value AS hospital,
       CASE WHEN f.error_type = 'unit'
                 THEN CASE WHEN f.observed_value::numeric > 15 THEN 'high' ELSE 'low' END
            WHEN f.error_type = 'coding'
                 THEN f.observed_value
            ELSE '' END AS variant
FROM dq.findings f
JOIN silver.person p ON p.person_id = f.person_id
JOIN silver.care_site cs ON cs.care_site_id = p.care_site_id;

DROP TABLE IF EXISTS dq.error_groups CASCADE;
CREATE TABLE dq.error_groups AS
SELECT row_number() OVER (ORDER BY error_type, hospital, field, variant)::int AS group_id,
       error_type, rule_id, field, hospital, variant,
       count(*) AS n_findings,
       min(record_id) AS example_record
FROM dq.finding_keys
GROUP BY error_type, rule_id, field, hospital, variant;
ALTER TABLE dq.error_groups ADD PRIMARY KEY (group_id);

UPDATE dq.findings f
SET group_id = g.group_id
FROM dq.finding_keys k
JOIN dq.error_groups g
  ON g.error_type = k.error_type AND g.rule_id = k.rule_id AND g.field = k.field
 AND g.hospital = k.hospital AND g.variant = k.variant
WHERE f.finding_id = k.finding_id;

CREATE INDEX ON dq.findings (group_id);
ANALYZE dq.findings;