-- PostgreSQL permits NaN and Infinity in DOUBLE PRECISION columns. Check the
-- result and supplied reference bounds, as all three can contaminate models.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('value_as_number_text', m.value_as_number::text,
                          'range_low_text', m.range_low::text,
                          'range_high_text', m.range_high::text,
                          'measurement_source_value', m.measurement_source_value) AS evidence_json
FROM cdm.measurement m
WHERE (m.value_as_number IS NOT NULL
       AND m.value_as_number::text IN ('NaN', 'Infinity', '-Infinity'))
   OR (m.range_low IS NOT NULL
       AND m.range_low::text IN ('NaN', 'Infinity', '-Infinity'))
   OR (m.range_high IS NOT NULL
       AND m.range_high::text IN ('NaN', 'Infinity', '-Infinity'));
