-- Apply this rule only to measurements whose local definition requires a
-- numeric result. A coded result alone does not satisfy that numeric contract.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('measurement_concept_id', m.measurement_concept_id,
                          'measurement_source_value', m.measurement_source_value,
                          'value_as_number', m.value_as_number,
                          'value_as_concept_id', m.value_as_concept_id) AS evidence_json
FROM cdm.measurement m
JOIN LATERAL (
    SELECT definition.definition_id
    FROM dq_config.measurement_definition definition
    WHERE definition.is_active
      AND definition.requires_numeric
      AND ((definition.measurement_concept_id IS NOT NULL
            AND definition.measurement_concept_id = m.measurement_concept_id)
        OR (definition.measurement_source_value IS NOT NULL
            AND LOWER(TRIM(definition.measurement_source_value)) = LOWER(TRIM(m.measurement_source_value))))
    LIMIT 1
) required_measurement ON TRUE
WHERE m.value_as_number IS NULL;
