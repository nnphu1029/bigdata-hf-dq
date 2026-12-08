-- Floating-point quantity fields can contain PostgreSQL NaN/Infinity values.
-- Such values are not valid quantities for downstream summaries.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('quantity_text', d.quantity::text) AS evidence_json
FROM cdm.drug_exposure d
WHERE d.quantity IS NOT NULL
  AND d.quantity::text IN ('NaN', 'Infinity', '-Infinity');
