-- DRUG_EXPOSURE.person_id must resolve to a row in the supplied PERSON table.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('person_id', d.person_id,
                          'drug_concept_id', d.drug_concept_id) AS evidence_json
FROM cdm.drug_exposure d
LEFT JOIN cdm.person p ON p.person_id = d.person_id
WHERE p.person_id IS NULL;
