-- A measurement normally uses either a numeric result or a coded result.
-- The simultaneous presence of both is surfaced for source-level review.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('value_as_number', m.value_as_number::text,
                          'value_as_concept_id', m.value_as_concept_id) AS evidence_json
FROM cdm.measurement m
WHERE m.value_as_number IS NOT NULL
  AND m.value_as_concept_id IS NOT NULL;
