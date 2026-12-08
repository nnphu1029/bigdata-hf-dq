-- Future exposure dates can be prospective; report rather than auto-correct.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('drug_exposure_start_date', d.drug_exposure_start_date,
                          'drug_exposure_end_date', d.drug_exposure_end_date,
                          'current_date', CURRENT_DATE) AS evidence_json
FROM cdm.drug_exposure d
WHERE d.drug_exposure_start_date > CURRENT_DATE
   OR d.drug_exposure_end_date > CURRENT_DATE;
