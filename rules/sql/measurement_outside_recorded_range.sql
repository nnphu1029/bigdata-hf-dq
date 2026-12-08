-- A result outside a row's own recorded interval is flagged for review. A
-- clinical result can be abnormal while still being correct, so do not call
-- this a confirmed data error or auto-correct the value.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('value_as_number', m.value_as_number::text,
                          'range_low', m.range_low::text,
                          'range_high', m.range_high::text,
                          'measurement_source_value', m.measurement_source_value,
                          'unit_source_value', m.unit_source_value) AS evidence_json
FROM cdm.measurement m
WHERE m.value_as_number IS NOT NULL
  AND ((m.range_low IS NOT NULL AND m.value_as_number < m.range_low)
    OR (m.range_high IS NOT NULL AND m.value_as_number > m.range_high));
