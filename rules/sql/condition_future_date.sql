-- Future clinical events are unusual in a completed registry extract. Some
-- prospective records can be valid, so this rule is a warning, not deletion.
SELECT 'CONDITION_OCCURRENCE'::text AS table_name,
       c.condition_occurrence_id::text AS record_id,
       c.person_id,
       c.condition_start_date::timestamp AS event_timestamp,
       jsonb_build_object('condition_start_date', c.condition_start_date,
                          'condition_end_date', c.condition_end_date,
                          'current_date', CURRENT_DATE) AS evidence_json
FROM cdm.condition_occurrence c
WHERE c.condition_start_date > CURRENT_DATE
   OR c.condition_end_date > CURRENT_DATE;
