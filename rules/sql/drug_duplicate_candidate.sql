-- Same person/drug/period is not sufficient on its own: prescriptions may
-- contain legitimate split quantities or different provenance. Include the
-- recorded dates, route, quantity, supply and refill metadata in the key.
WITH keyed AS (
    SELECT *, CASE WHEN COALESCE(drug_concept_id, 0) = 0 THEN NULLIF(lower(trim(drug_source_value)), '') END AS drug_source_key
    FROM cdm.drug_exposure
), duplicate_keys AS (
    SELECT person_id,
           drug_source_key,
           drug_concept_id,
           drug_exposure_start_date,
           drug_exposure_start_datetime,
           drug_exposure_end_date,
           drug_exposure_end_datetime,
           drug_type_concept_id,
           route_concept_id,
           quantity,
           days_supply,
           refills,
           ARRAY_AGG(drug_exposure_id ORDER BY drug_exposure_id) AS duplicate_ids
    FROM keyed
    GROUP BY person_id,
             drug_source_key,
             drug_concept_id,
             drug_exposure_start_date,
             drug_exposure_start_datetime,
             drug_exposure_end_date,
             drug_exposure_end_datetime,
             drug_type_concept_id,
             route_concept_id,
             quantity,
             days_supply,
             refills
    HAVING COUNT(*) > 1
)
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       COALESCE(d.drug_exposure_start_datetime, d.drug_exposure_start_date::timestamp) AS event_timestamp,
       jsonb_build_object('duplicate_record_ids', k.duplicate_ids,
                          'duplicate_count', CARDINALITY(k.duplicate_ids),
                          'drug_concept_id', d.drug_concept_id,
                          'drug_exposure_start_date', d.drug_exposure_start_date,
                          'drug_exposure_end_date', d.drug_exposure_end_date,
                          'route_concept_id', d.route_concept_id,
                          'quantity', d.quantity,
                          'days_supply', d.days_supply,
                          'refills', d.refills) AS evidence_json
FROM duplicate_keys k
JOIN keyed d
  ON d.person_id = k.person_id
 AND d.drug_source_key IS NOT DISTINCT FROM k.drug_source_key
 AND d.drug_concept_id = k.drug_concept_id
 AND d.drug_exposure_start_date = k.drug_exposure_start_date
 AND d.drug_exposure_start_datetime IS NOT DISTINCT FROM k.drug_exposure_start_datetime
 AND d.drug_exposure_end_date = k.drug_exposure_end_date
 AND d.drug_exposure_end_datetime IS NOT DISTINCT FROM k.drug_exposure_end_datetime
 AND d.drug_type_concept_id = k.drug_type_concept_id
 AND d.route_concept_id IS NOT DISTINCT FROM k.route_concept_id
 AND d.quantity IS NOT DISTINCT FROM k.quantity
 AND d.days_supply IS NOT DISTINCT FROM k.days_supply
 AND d.refills IS NOT DISTINCT FROM k.refills;
