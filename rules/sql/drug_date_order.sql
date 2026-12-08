-- OMOP requires both exposure dates. End-before-start is a hard chronology error.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('drug_exposure_start_date', d.drug_exposure_start_date,
                          'drug_exposure_end_date', d.drug_exposure_end_date,
                          'drug_exposure_start_datetime', d.drug_exposure_start_datetime,
                          'drug_exposure_end_datetime', d.drug_exposure_end_datetime) AS evidence_json
FROM cdm.drug_exposure d
WHERE d.drug_exposure_end_date < d.drug_exposure_start_date
   OR (d.drug_exposure_start_datetime IS NOT NULL
       AND d.drug_exposure_end_datetime IS NOT NULL
       AND d.drug_exposure_end_datetime < d.drug_exposure_start_datetime);
