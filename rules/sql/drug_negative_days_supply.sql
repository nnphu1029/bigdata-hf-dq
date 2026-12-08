-- A supplied days_supply cannot be negative. It is not mandatory for every row.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('days_supply', d.days_supply) AS evidence_json
FROM cdm.drug_exposure d
WHERE d.days_supply < 0;
