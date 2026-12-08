-- Negative quantities can represent source reversals or adjustments.
-- Surface them for review; do not assume they are invalid in every source.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('quantity', d.quantity) AS evidence_json
FROM cdm.drug_exposure d
WHERE d.quantity < 0;
