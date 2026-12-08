-- Future-dated measurements may be prospective entries; use warning severity.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       m.measurement_date::timestamp AS event_timestamp,
       jsonb_build_object('measurement_date', m.measurement_date,
                          'current_date', CURRENT_DATE) AS evidence_json
FROM cdm.measurement m
WHERE m.measurement_date > CURRENT_DATE;
