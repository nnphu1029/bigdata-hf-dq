-- A zero concept ID can represent an unmapped value in OMOP; negative IDs are
-- invalid. This rule does not validate vocabulary membership or domain.
SELECT v.table_name,
       v.record_id,
       v.person_id,
       v.event_timestamp,
       jsonb_build_object('field_name', v.field_name, 'concept_id', v.concept_id) AS evidence_json
FROM (
    SELECT 'PERSON'::text AS table_name, p.person_id::text AS record_id,
           p.person_id, NULL::timestamp AS event_timestamp,
           x.field_name, x.concept_id
    FROM cdm.person p
    CROSS JOIN LATERAL (VALUES
        ('gender_concept_id', p.gender_concept_id),
        ('race_concept_id', p.race_concept_id),
        ('ethnicity_concept_id', p.ethnicity_concept_id),
        ('gender_source_concept_id', p.gender_source_concept_id),
        ('race_source_concept_id', p.race_source_concept_id),
        ('ethnicity_source_concept_id', p.ethnicity_source_concept_id)
    ) AS x(field_name, concept_id)
    UNION ALL
    SELECT 'CONDITION_OCCURRENCE', c.condition_occurrence_id::text, c.person_id,
           c.condition_start_date::timestamp, x.field_name, x.concept_id
    FROM cdm.condition_occurrence c
    CROSS JOIN LATERAL (VALUES
        ('condition_concept_id', c.condition_concept_id),
        ('condition_type_concept_id', c.condition_type_concept_id),
        ('condition_status_concept_id', c.condition_status_concept_id),
        ('condition_source_concept_id', c.condition_source_concept_id)
    ) AS x(field_name, concept_id)
    UNION ALL
    SELECT 'MEASUREMENT', m.measurement_id::text, m.person_id,
           m.measurement_date::timestamp, x.field_name, x.concept_id
    FROM cdm.measurement m
    CROSS JOIN LATERAL (VALUES
        ('measurement_concept_id', m.measurement_concept_id),
        ('measurement_type_concept_id', m.measurement_type_concept_id),
        ('operator_concept_id', m.operator_concept_id),
        ('value_as_concept_id', m.value_as_concept_id),
        ('unit_concept_id', m.unit_concept_id),
        ('measurement_source_concept_id', m.measurement_source_concept_id),
        ('unit_source_concept_id', m.unit_source_concept_id),
        ('meas_event_field_concept_id', m.meas_event_field_concept_id)
    ) AS x(field_name, concept_id)
    UNION ALL
    SELECT 'DRUG_EXPOSURE', d.drug_exposure_id::text, d.person_id,
           d.drug_exposure_start_date::timestamp, x.field_name, x.concept_id
    FROM cdm.drug_exposure d
    CROSS JOIN LATERAL (VALUES
        ('drug_concept_id', d.drug_concept_id),
        ('drug_type_concept_id', d.drug_type_concept_id),
        ('route_concept_id', d.route_concept_id),
        ('drug_source_concept_id', d.drug_source_concept_id)
    ) AS x(field_name, concept_id)
) AS v
WHERE v.concept_id < 0;
