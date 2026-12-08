-- Use the earliest possible birth date. If only year or month is available,
-- this conservative lower bound avoids inventing a precise day of birth.
SELECT 'CONDITION_OCCURRENCE'::text AS table_name,
       c.condition_occurrence_id::text AS record_id,
       c.person_id,
       c.condition_start_date::timestamp AS event_timestamp,
       jsonb_build_object('condition_start_date', c.condition_start_date,
                          'condition_end_date', c.condition_end_date,
                          'year_of_birth', p.year_of_birth,
                          'month_of_birth', p.month_of_birth,
                          'birth_datetime', p.birth_datetime) AS evidence_json
FROM cdm.condition_occurrence c
JOIN cdm.person p ON p.person_id = c.person_id
WHERE c.condition_start_date < COALESCE(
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
)
OR (c.condition_end_date IS NOT NULL AND c.condition_end_date < COALESCE(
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
));
