-- The timestamp is checked only against date components that the source filled.
SELECT 'PERSON'::text AS table_name,
       p.person_id::text AS record_id,
       p.person_id,
       p.birth_datetime AS event_timestamp,
       jsonb_build_object('birth_datetime', p.birth_datetime,
                          'year_of_birth', p.year_of_birth,
                          'month_of_birth', p.month_of_birth,
                          'day_of_birth', p.day_of_birth) AS evidence_json
FROM cdm.person AS p
WHERE p.birth_datetime IS NOT NULL
  AND (
       EXTRACT(YEAR FROM p.birth_datetime)::integer <> p.year_of_birth
       OR (p.month_of_birth IS NOT NULL AND EXTRACT(MONTH FROM p.birth_datetime)::integer <> p.month_of_birth)
       OR (p.day_of_birth IS NOT NULL AND EXTRACT(DAY FROM p.birth_datetime)::integer <> p.day_of_birth)
  );
