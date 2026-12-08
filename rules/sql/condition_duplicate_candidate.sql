-- Duplicate detection is a candidate generator, not a deduplication operation.
-- Include type/status context and both date/time fields to reduce false hits
-- when a patient has repeated diagnoses or distinct condition intervals.
WITH keyed AS (
    SELECT *, CASE WHEN COALESCE(condition_concept_id, 0) = 0 THEN NULLIF(lower(trim(condition_source_value)), '') END AS condition_source_key
    FROM cdm.condition_occurrence
), duplicate_keys AS (
    SELECT person_id,
           condition_source_key,
           condition_concept_id,
           condition_start_date,
           condition_start_datetime,
           condition_end_date,
           condition_end_datetime,
           condition_type_concept_id,
           condition_status_concept_id,
           ARRAY_AGG(condition_occurrence_id ORDER BY condition_occurrence_id) AS duplicate_ids
    FROM keyed
    GROUP BY person_id,
             condition_source_key,
             condition_concept_id,
             condition_start_date,
             condition_start_datetime,
             condition_end_date,
             condition_end_datetime,
             condition_type_concept_id,
             condition_status_concept_id
    HAVING COUNT(*) > 1
)
SELECT 'CONDITION_OCCURRENCE'::text AS table_name,
       c.condition_occurrence_id::text AS record_id,
       c.person_id,
       COALESCE(c.condition_start_datetime, c.condition_start_date::timestamp) AS event_timestamp,
       jsonb_build_object('duplicate_record_ids', d.duplicate_ids,
                          'duplicate_count', CARDINALITY(d.duplicate_ids),
                          'condition_concept_id', c.condition_concept_id,
                          'condition_start_date', c.condition_start_date,
                          'condition_start_datetime', c.condition_start_datetime,
                          'condition_end_date', c.condition_end_date,
                          'condition_end_datetime', c.condition_end_datetime,
                          'condition_type_concept_id', c.condition_type_concept_id,
                          'condition_status_concept_id', c.condition_status_concept_id) AS evidence_json
FROM duplicate_keys d
JOIN keyed c
  ON c.person_id = d.person_id
 AND c.condition_source_key IS NOT DISTINCT FROM d.condition_source_key
 AND c.condition_concept_id = d.condition_concept_id
 AND c.condition_start_date = d.condition_start_date
 AND c.condition_start_datetime IS NOT DISTINCT FROM d.condition_start_datetime
 AND c.condition_end_date IS NOT DISTINCT FROM d.condition_end_date
 AND c.condition_end_datetime IS NOT DISTINCT FROM d.condition_end_datetime
 AND c.condition_type_concept_id = d.condition_type_concept_id
 AND c.condition_status_concept_id IS NOT DISTINCT FROM d.condition_status_concept_id;
