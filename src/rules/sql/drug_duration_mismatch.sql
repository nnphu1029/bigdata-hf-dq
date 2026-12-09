-- Compare days_supply with the inclusive exposure interval. A difference may
-- be legitimate (partial fills, stockpiling, source conventions), so REVIEW.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('days_supply', d.days_supply,
                          'inclusive_interval_days',
                              (d.drug_exposure_end_date - d.drug_exposure_start_date + 1),
                          'difference_days',
                              ABS(d.days_supply - (d.drug_exposure_end_date - d.drug_exposure_start_date + 1))) AS evidence_json
FROM cdm.drug_exposure d
WHERE d.days_supply IS NOT NULL
  AND d.drug_exposure_end_date >= d.drug_exposure_start_date
  AND ABS(d.days_supply - (d.drug_exposure_end_date - d.drug_exposure_start_date + 1)) > 1;
