-- Refill counts cannot be negative. NULL is allowed when not supplied.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('refills', d.refills) AS evidence_json
FROM cdm.drug_exposure d
WHERE d.refills < 0;
