-- Inverted reference limits are structurally inconsistent.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('range_low', m.range_low::text, 'range_high', m.range_high::text) AS evidence_json
FROM cdm.measurement m
WHERE m.range_low IS NOT NULL
  AND m.range_high IS NOT NULL
  AND m.range_low > m.range_high;
