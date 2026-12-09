-- Uses a conservative earliest possible date when the full birth date is not
-- known. This avoids inferring a missing day/month from external data.
SELECT 'MEASUREMENT'::text AS table_name,
       m.measurement_id::text AS record_id,
       m.person_id,
       m.measurement_date::timestamp AS event_timestamp,
       jsonb_build_object('measurement_date', m.measurement_date,
                          'year_of_birth', p.year_of_birth,
                          'month_of_birth', p.month_of_birth,
                          'birth_datetime', p.birth_datetime) AS evidence_json
FROM cdm.measurement m
JOIN cdm.person p ON p.person_id = m.person_id
WHERE m.measurement_date < COALESCE(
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
