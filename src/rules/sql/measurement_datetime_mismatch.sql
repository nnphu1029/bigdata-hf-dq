-- A non-null datetime should have the same calendar date as measurement_date.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       m.measurement_datetime AS event_timestamp,
       jsonb_build_object('measurement_date', m.measurement_date,
                          'measurement_datetime', m.measurement_datetime) AS evidence_json
FROM cdm.measurement m
WHERE m.measurement_datetime IS NOT NULL
  AND m.measurement_datetime::date <> m.measurement_date;
