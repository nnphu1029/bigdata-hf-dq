-- Use conservative birth-date lower bound when month/day are not available.
SELECT 'DRUG_EXPOSURE'::text AS table_name,
       d.drug_exposure_id::text AS record_id,
       d.person_id,
       d.drug_exposure_start_date::timestamp AS event_timestamp,
       jsonb_build_object('drug_exposure_start_date', d.drug_exposure_start_date,
                          'year_of_birth', p.year_of_birth,
                          'month_of_birth', p.month_of_birth,
                          'birth_datetime', p.birth_datetime) AS evidence_json
FROM cdm.drug_exposure d
JOIN cdm.person p ON p.person_id = d.person_id
WHERE d.drug_exposure_start_date < COALESCE(
    p.birth_datetime::date,
    CASE
        WHEN p.year_of_birth BETWEEN 1 AND 9999 THEN
            CASE
                WHEN p.month_of_birth BETWEEN 1 AND 12
                THEN MAKE_DATE(p.year_of_birth, p.month_of_birth, 1)
                ELSE MAKE_DATE(p.year_of_birth, 1, 1)
            END
        ELSE NULL::date
    END
);
