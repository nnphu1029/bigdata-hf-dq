-- MEASUREMENT.person_id must resolve to a row in the supplied PERSON table.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('person_id', m.person_id,
                          'measurement_concept_id', m.measurement_concept_id) AS evidence_json
FROM cdm.measurement m
LEFT JOIN cdm.person p ON p.person_id = m.person_id
WHERE p.person_id IS NULL;
