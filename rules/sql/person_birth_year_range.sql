-- PERSON.year_of_birth is required by OMOP. This broad data-quality bound is
-- configurable at rollout; it is not a clinical age eligibility criterion.
SELECT 'PERSON'::text AS table_name,
       p.person_id::text AS record_id,
       p.person_id,
       NULL::timestamp AS event_timestamp,
       jsonb_build_object('year_of_birth', p.year_of_birth,
                          'current_year', EXTRACT(YEAR FROM CURRENT_DATE)::integer) AS evidence_json
FROM cdm.person AS p
WHERE p.year_of_birth < :minimum_birth_year
   OR p.year_of_birth > EXTRACT(YEAR FROM CURRENT_DATE)::integer;
