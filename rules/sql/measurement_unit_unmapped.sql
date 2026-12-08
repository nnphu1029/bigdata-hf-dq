-- Check unit mapping only for measurements explicitly configured as requiring
-- units. Standard concept-pair mappings are preferred; source-text pairs are
-- supported as a controlled fallback for hospital-specific ETL inputs.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       COALESCE(m.measurement_datetime, m.measurement_date::timestamp) AS event_timestamp,
       jsonb_build_object('measurement_concept_id', m.measurement_concept_id,
                          'measurement_source_value', m.measurement_source_value,
                          'unit_concept_id', m.unit_concept_id,
                          'unit_source_value', m.unit_source_value) AS evidence_json
FROM cdm.measurement m
WHERE m.value_as_number IS NOT NULL
  AND EXISTS (
      SELECT 1
      FROM dq_config.measurement_definition md
      WHERE md.is_active
        AND md.requires_unit
        AND ((md.measurement_concept_id IS NOT NULL
              AND md.measurement_concept_id = m.measurement_concept_id)
          OR (md.measurement_source_value IS NOT NULL
              AND LOWER(TRIM(md.measurement_source_value)) = LOWER(TRIM(m.measurement_source_value))))
  )
  AND NOT EXISTS (
      SELECT 1
      FROM dq_config.measurement_unit_map um
      WHERE um.is_active
        AND (
             (um.measurement_concept_id IS NOT NULL AND um.unit_concept_id IS NOT NULL
              AND um.measurement_concept_id = m.measurement_concept_id
              AND um.unit_concept_id = m.unit_concept_id)
          OR (um.measurement_source_value IS NOT NULL AND um.source_unit IS NOT NULL
              AND LOWER(TRIM(um.measurement_source_value)) = LOWER(TRIM(m.measurement_source_value))
              AND LOWER(TRIM(um.source_unit)) = LOWER(TRIM(m.unit_source_value)))
        )
  );
