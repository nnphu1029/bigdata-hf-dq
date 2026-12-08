-- An exact clinical key match is only a duplicate candidate. Keep type,
-- operator, event timestamp, result and unit context to reduce false hits.
WITH keyed AS (
    SELECT *, CASE WHEN COALESCE(measurement_concept_id, 0) = 0 THEN NULLIF(lower(trim(measurement_source_value)), '') END AS measurement_source_key,
           CASE WHEN COALESCE(unit_concept_id, 0) = 0 THEN NULLIF(trim(unit_source_value), '') END AS unit_source_key
    FROM cdm.measurement
), duplicate_keys AS (
    SELECT person_id,
           measurement_source_key, unit_source_key,
           measurement_concept_id,
           measurement_date,
           measurement_datetime,
           measurement_type_concept_id,
           operator_concept_id,
           value_as_number,
           value_as_concept_id,
           unit_concept_id,
           ARRAY_AGG(measurement_id ORDER BY measurement_id) AS duplicate_ids
    FROM keyed
    GROUP BY person_id,
             measurement_source_key, unit_source_key,
             measurement_concept_id,
             measurement_date,
             measurement_datetime,
             measurement_type_concept_id,
             operator_concept_id,
             value_as_number,
             value_as_concept_id,
             unit_concept_id
    HAVING COUNT(*) > 1
)
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('duplicate_record_ids', d.duplicate_ids,
                          'duplicate_count', CARDINALITY(d.duplicate_ids),
                          'measurement_concept_id', m.measurement_concept_id,
                          'measurement_type_concept_id', m.measurement_type_concept_id,
                          'operator_concept_id', m.operator_concept_id,
                          'measurement_datetime', m.measurement_datetime,
                          'value_as_number', m.value_as_number,
                          'value_as_concept_id', m.value_as_concept_id,
                          'unit_concept_id', m.unit_concept_id) AS evidence_json
FROM duplicate_keys d
JOIN keyed m
  ON m.person_id = d.person_id
 AND m.measurement_source_key IS NOT DISTINCT FROM d.measurement_source_key
 AND m.unit_source_key IS NOT DISTINCT FROM d.unit_source_key
 AND m.measurement_concept_id = d.measurement_concept_id
 AND m.measurement_date = d.measurement_date
 AND m.measurement_datetime IS NOT DISTINCT FROM d.measurement_datetime
 AND m.measurement_type_concept_id = d.measurement_type_concept_id
 AND m.operator_concept_id IS NOT DISTINCT FROM d.operator_concept_id
 AND m.value_as_number IS NOT DISTINCT FROM d.value_as_number
 AND m.value_as_concept_id IS NOT DISTINCT FROM d.value_as_concept_id
 AND m.unit_concept_id IS NOT DISTINCT FROM d.unit_concept_id;
