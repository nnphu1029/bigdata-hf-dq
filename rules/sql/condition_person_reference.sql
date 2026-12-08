-- Internal relationship check limited to PERSON, the only referenced table
-- available in this four-table module.
SELECT 'CONDITION_OCCURRENCE'::text AS table_name,
       c.condition_occurrence_id::text AS record_id,
       c.person_id,
       c.condition_start_date::timestamp AS event_timestamp,
       jsonb_build_object('person_id', c.person_id,
                          'condition_concept_id', c.condition_concept_id) AS evidence_json
FROM cdm.condition_occurrence c
LEFT JOIN cdm.person p ON p.person_id = c.person_id
WHERE p.person_id IS NULL;
