-- ============================================================================
-- OMOP CDM 5.4 clinical subset + pipeline operations schema
--
-- The cdm schema contains ONLY the four agreed clinical tables.  Operational
-- configuration and pipeline outputs live in separate non-CDM schemas.
-- No non-standard columns are added to the OMOP tables.
-- ============================================================================

CREATE SCHEMA IF NOT EXISTS cdm;
CREATE SCHEMA IF NOT EXISTS dq_config;
CREATE SCHEMA IF NOT EXISTS analytics;

-- ---------------------------------------------------------------------------
-- OMOP CDM 5.4: PERSON
-- All optional columns are retained even when the source has no values.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cdm.person (
    person_id INTEGER PRIMARY KEY,
    gender_concept_id INTEGER NOT NULL,
    year_of_birth INTEGER NOT NULL,
    month_of_birth INTEGER,
    day_of_birth INTEGER,
    birth_datetime TIMESTAMP,
    race_concept_id INTEGER NOT NULL,
    ethnicity_concept_id INTEGER NOT NULL,
    location_id INTEGER,
    provider_id INTEGER,
    care_site_id INTEGER,
    person_source_value VARCHAR(50),
    gender_source_value VARCHAR(50),
    gender_source_concept_id INTEGER,
    race_source_value VARCHAR(50),
    race_source_concept_id INTEGER,
    ethnicity_source_value VARCHAR(50),
    ethnicity_source_concept_id INTEGER
);

-- ---------------------------------------------------------------------------
-- OMOP CDM 5.4: CONDITION_OCCURRENCE
-- Foreign keys to PERSON are intentionally checked by the DQ rules instead
-- of being enforced here, so a malformed source load can be reported.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cdm.condition_occurrence (
    condition_occurrence_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    condition_concept_id INTEGER NOT NULL,
    condition_start_date DATE NOT NULL,
    condition_start_datetime TIMESTAMP,
    condition_end_date DATE,
    condition_end_datetime TIMESTAMP,
    condition_type_concept_id INTEGER NOT NULL,
    condition_status_concept_id INTEGER,
    stop_reason VARCHAR(20),
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    visit_detail_id INTEGER,
    condition_source_value VARCHAR(50),
    condition_source_concept_id INTEGER,
    condition_status_source_value VARCHAR(50)
);

-- ---------------------------------------------------------------------------
-- OMOP CDM 5.4: MEASUREMENT
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cdm.measurement (
    measurement_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    measurement_concept_id INTEGER NOT NULL,
    measurement_date DATE NOT NULL,
    measurement_datetime TIMESTAMP,
    measurement_time VARCHAR(10),
    measurement_type_concept_id INTEGER NOT NULL,
    operator_concept_id INTEGER,
    value_as_number DOUBLE PRECISION,
    value_as_concept_id INTEGER,
    unit_concept_id INTEGER,
    range_low DOUBLE PRECISION,
    range_high DOUBLE PRECISION,
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    visit_detail_id INTEGER,
    measurement_source_value VARCHAR(50),
    measurement_source_concept_id INTEGER,
    unit_source_value VARCHAR(50),
    unit_source_concept_id INTEGER,
    value_source_value VARCHAR(50),
    measurement_event_id INTEGER,
    meas_event_field_concept_id INTEGER
);

-- ---------------------------------------------------------------------------
-- OMOP CDM 5.4: DRUG_EXPOSURE
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cdm.drug_exposure (
    drug_exposure_id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    drug_concept_id INTEGER NOT NULL,
    drug_exposure_start_date DATE NOT NULL,
    drug_exposure_start_datetime TIMESTAMP,
    drug_exposure_end_date DATE NOT NULL,
    drug_exposure_end_datetime TIMESTAMP,
    verbatim_end_date DATE,
    drug_type_concept_id INTEGER NOT NULL,
    stop_reason VARCHAR(20),
    refills INTEGER,
    quantity DOUBLE PRECISION,
    days_supply INTEGER,
    sig VARCHAR(1000),
    route_concept_id INTEGER,
    lot_number VARCHAR(50),
    provider_id INTEGER,
    visit_occurrence_id INTEGER,
    visit_detail_id INTEGER,
    drug_source_value VARCHAR(50),
    drug_source_concept_id INTEGER,
    route_source_value VARCHAR(50),
    dose_unit_source_value VARCHAR(50)
);

-- ---------------------------------------------------------------------------
-- DQ CONFIGURATION (not part of OMOP CDM)
-- The registry's local measurement labels and source units are mapped here.
-- Production deployments should maintain these values with the ETL owner and
-- clinical/data-governance team.  Concept-ID matching is preferred when the
-- official OMOP vocabulary mappings are available; source-value matching is
-- retained as a controlled fallback for heterogeneous hospital extracts.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dq_config.measurement_definition (
    definition_id BIGSERIAL PRIMARY KEY,
    measurement_concept_id INTEGER,
    measurement_source_value VARCHAR(50),
    feature_name VARCHAR(80) NOT NULL UNIQUE,
    requires_numeric BOOLEAN NOT NULL DEFAULT TRUE,
    requires_unit BOOLEAN NOT NULL DEFAULT TRUE,
    enable_iqr BOOLEAN NOT NULL DEFAULT TRUE,
    enable_psi BOOLEAN NOT NULL DEFAULT TRUE,
    enable_model BOOLEAN NOT NULL DEFAULT TRUE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_measurement_definition_key
        CHECK (measurement_concept_id IS NOT NULL OR measurement_source_value IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_measurement_definition_source
    ON dq_config.measurement_definition (LOWER(TRIM(measurement_source_value)))
    WHERE is_active AND measurement_source_value IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_measurement_definition_concept
    ON dq_config.measurement_definition (measurement_concept_id)
    WHERE is_active AND measurement_concept_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS dq_config.measurement_unit_map (
    mapping_id BIGSERIAL PRIMARY KEY,
    measurement_concept_id INTEGER,
    unit_concept_id INTEGER,
    measurement_source_value VARCHAR(50),
    source_unit VARCHAR(50),
    canonical_unit VARCHAR(50) NOT NULL,
    multiplier DOUBLE PRECISION NOT NULL,
    conversion_offset DOUBLE PRECISION NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_unit_mapping_positive_multiplier CHECK (multiplier > 0),
    mapping_note VARCHAR(500),
    CONSTRAINT ck_measurement_unit_map_key CHECK (
        (measurement_concept_id IS NOT NULL AND unit_concept_id IS NOT NULL)
        OR (measurement_source_value IS NOT NULL AND source_unit IS NOT NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_measurement_unit_map_concept
    ON dq_config.measurement_unit_map (measurement_concept_id, unit_concept_id)
    WHERE is_active
      AND measurement_concept_id IS NOT NULL
      AND unit_concept_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_measurement_unit_map_source
    ON dq_config.measurement_unit_map (LOWER(TRIM(measurement_source_value)), LOWER(TRIM(source_unit)))
    WHERE is_active AND measurement_source_value IS NOT NULL AND source_unit IS NOT NULL;

-- ---------------------------------------------------------------------------
-- ANALYTICS: immutable run history and issue tables
-- The dashboard reads these tables.  Clinical CDM rows are never updated by
-- the quality pipeline or dashboard.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS analytics.dq_run (
    run_id VARCHAR(36) PRIMARY KEY,
    status VARCHAR(20) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    input_counts_json TEXT,
    summary_json TEXT,
    output_path TEXT,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS analytics.issue_detail (
    run_id VARCHAR(36) NOT NULL REFERENCES analytics.dq_run(run_id) ON DELETE CASCADE,
    issue_id VARCHAR(40) NOT NULL,
    engine VARCHAR(40) NOT NULL,
    rule_id VARCHAR(100) NOT NULL,
    category VARCHAR(50),
    issue_type VARCHAR(100),
    severity VARCHAR(20) NOT NULL,
    scope VARCHAR(30) NOT NULL,
    table_name VARCHAR(80),
    record_id VARCHAR(100),
    person_id BIGINT,
    event_timestamp TIMESTAMP,
    evidence_json TEXT,
    PRIMARY KEY (run_id, issue_id)
);

CREATE INDEX IF NOT EXISTS ix_issue_detail_run_severity
    ON analytics.issue_detail (run_id, severity);
CREATE INDEX IF NOT EXISTS ix_issue_detail_run_rule
    ON analytics.issue_detail (run_id, rule_id);
CREATE INDEX IF NOT EXISTS ix_issue_detail_person
    ON analytics.issue_detail (person_id);

CREATE TABLE IF NOT EXISTS analytics.issue_group (
    run_id VARCHAR(36) NOT NULL REFERENCES analytics.dq_run(run_id) ON DELETE CASCADE,
    group_id VARCHAR(40) NOT NULL,
    engine VARCHAR(40),
    category VARCHAR(50),
    issue_type VARCHAR(100),
    rule_id VARCHAR(100),
    severity VARCHAR(20),
    table_name VARCHAR(80),
    issue_count INTEGER NOT NULL,
    person_count INTEGER NOT NULL,
    sample_issue_id VARCHAR(40),
    PRIMARY KEY (run_id, group_id)
);

CREATE TABLE IF NOT EXISTS analytics.quality_metric (
    run_id VARCHAR(36) NOT NULL REFERENCES analytics.dq_run(run_id) ON DELETE CASCADE,
    table_name VARCHAR(80) NOT NULL,
    field_name VARCHAR(80) NOT NULL,
    row_count BIGINT NOT NULL,
    missing_count BIGINT NOT NULL,
    missing_rate DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (run_id, table_name, field_name)
);

CREATE TABLE IF NOT EXISTS analytics.rule_run_summary (
    run_id VARCHAR(36) NOT NULL REFERENCES analytics.dq_run(run_id) ON DELETE CASCADE,
    rule_id VARCHAR(100) NOT NULL,
    category VARCHAR(50),
    severity VARCHAR(20),
    enabled BOOLEAN NOT NULL,
    issue_count BIGINT NOT NULL DEFAULT 0,
    duration_ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, rule_id)
);

-- Indexes on the selected clinical tables support the actual joins and windows
-- used by the SQL rules and by the analysis dataset builder.
CREATE INDEX IF NOT EXISTS ix_condition_person_start
    ON cdm.condition_occurrence (person_id, condition_start_date);
CREATE INDEX IF NOT EXISTS ix_measurement_person_date
    ON cdm.measurement (person_id, measurement_date);
CREATE INDEX IF NOT EXISTS ix_measurement_concept_date
    ON cdm.measurement (measurement_concept_id, measurement_date);
CREATE INDEX IF NOT EXISTS ix_drug_person_start
    ON cdm.drug_exposure (person_id, drug_exposure_start_date);

CREATE TABLE IF NOT EXISTS analytics.source_upload (
    upload_id VARCHAR(36) PRIMARY KEY,
    source_name TEXT NOT NULL,
    target_table TEXT NOT NULL,
    row_count BIGINT NOT NULL,
    column_count INTEGER NOT NULL,
    columns_json TEXT NOT NULL,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS analytics.harmonization_run (
    harmonization_id VARCHAR(36) PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_table TEXT NOT NULL,
    mode VARCHAR(30) NOT NULL,
    system1_backend VARCHAR(80) NOT NULL,
    system2_backend VARCHAR(80) NOT NULL,
    reviewer TEXT,
    mapping_spec_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    cdm_counts_json TEXT,
    status VARCHAR(20) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS analytics.event_log (
    id BIGSERIAL PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    level VARCHAR(16) NOT NULL DEFAULT 'INFO',
    source VARCHAR(40) NOT NULL DEFAULT 'ui',
    run_id VARCHAR(36),
    message TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_event_log_ts
    ON analytics.event_log (ts DESC, id DESC);

CREATE TABLE IF NOT EXISTS analytics.rule_override (
    rule_id VARCHAR(100) PRIMARY KEY,
    enabled BOOLEAN NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
