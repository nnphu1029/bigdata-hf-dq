-- Check only components actually supplied. A day without a month is treated
-- as an incomplete source date, not silently inferred.
WITH person_dates AS (
    SELECT p.*,
           CASE
               WHEN p.year_of_birth BETWEEN 1 AND 9999
                AND p.month_of_birth BETWEEN 1 AND 12
               THEN EXTRACT(DAY FROM (
                   DATE_TRUNC('month', MAKE_DATE(p.year_of_birth, p.month_of_birth, 1))
                   + INTERVAL '1 month - 1 day'
               ))::integer
               ELSE NULL
           END AS days_in_birth_month
    FROM cdm.person AS p
)
SELECT 'PERSON'::text AS table_name,
       p.person_id::text AS record_id,
       p.person_id,
       NULL::timestamp AS event_timestamp,
       jsonb_build_object('month_of_birth', p.month_of_birth,
                          'day_of_birth', p.day_of_birth,
                          'days_in_birth_month', p.days_in_birth_month) AS evidence_json
FROM person_dates AS p
WHERE (p.month_of_birth IS NOT NULL AND p.month_of_birth NOT BETWEEN 1 AND 12)
   OR (p.day_of_birth IS NOT NULL AND p.day_of_birth NOT BETWEEN 1 AND 31)
   OR (p.day_of_birth IS NOT NULL AND p.month_of_birth IS NULL)
   OR (p.day_of_birth IS NOT NULL AND p.days_in_birth_month IS NOT NULL
       AND p.day_of_birth > p.days_in_birth_month);
