-- Check date/datetime consistency independently at start and end.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_datetime AS event_timestamp,
       jsonb_build_object('start_date', d.drug_exposure_start_date,
                          'start_datetime', d.drug_exposure_start_datetime,
                          'end_date', d.drug_exposure_end_date,
                          'end_datetime', d.drug_exposure_end_datetime) AS evidence_json
FROM cdm.drug_exposure d
WHERE (d.drug_exposure_start_datetime IS NOT NULL
       AND d.drug_exposure_start_datetime::date <> d.drug_exposure_start_date)
   OR (d.drug_exposure_end_datetime IS NOT NULL
       AND d.drug_exposure_end_datetime::date <> d.drug_exposure_end_date);
