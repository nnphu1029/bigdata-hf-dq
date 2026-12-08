-- An end date earlier than the start date is chronologically impossible.
SELECT 'CONDITION_OCCURRENCE'::text AS table_name,
       c.condition_occurrence_id::text AS record_id,
       c.person_id,
       c.condition_start_date::timestamp AS event_timestamp,
       jsonb_build_object('condition_start_date', c.condition_start_date,
                          'condition_end_date', c.condition_end_date,
                          'condition_start_datetime', c.condition_start_datetime,
                          'condition_end_datetime', c.condition_end_datetime) AS evidence_json
FROM cdm.condition_occurrence c
WHERE (c.condition_end_date IS NOT NULL
       AND c.condition_end_date < c.condition_start_date)
   OR (c.condition_start_datetime IS NOT NULL
       AND c.condition_end_datetime IS NOT NULL
       AND c.condition_end_datetime < c.condition_start_datetime);
