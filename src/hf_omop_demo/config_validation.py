"""Validate measurement dictionaries and unit-conversion rules before a run.

Configuration is maintained outside the OMOP clinical tables so that local
registry mappings never introduce non-standard columns into the CDM tables.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from .db import ROOT, SOURCE_ROOT


def _sha256(path: Path) -> str:
    """Return a stable digest used to identify the exact configuration release."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_configuration(engine: Engine) -> dict:
    """Fail fast on invalid mappings and return auditable configuration metadata."""
    with engine.connect() as connection:
        definition_count = int(connection.execute(text(
            "SELECT COUNT(*) FROM dq_config.measurement_definition WHERE is_active"
        )).scalar_one())
        unit_count = int(connection.execute(text(
            "SELECT COUNT(*) FROM dq_config.measurement_unit_map WHERE is_active"
        )).scalar_one())

        # Capture the actual active database rows, not only the CSV files used
        # to initialize them. A later governed SQL migration must change this
        # digest even when the repository's example CSV files remain untouched.
        definition_rows = connection.execute(text("""
            SELECT measurement_concept_id, measurement_source_value, feature_name,
                   requires_numeric, requires_unit, enable_iqr, enable_psi,
                   enable_model, is_active
            FROM dq_config.measurement_definition
            WHERE is_active
            ORDER BY feature_name, measurement_concept_id NULLS LAST,
                     measurement_source_value NULLS LAST
        """)).mappings().all()
        unit_rows = connection.execute(text("""
            SELECT measurement_concept_id, unit_concept_id,
                   measurement_source_value, source_unit, canonical_unit,
                   multiplier, conversion_offset, is_active, mapping_note
            FROM dq_config.measurement_unit_map
            WHERE is_active
            ORDER BY measurement_concept_id NULLS LAST, unit_concept_id NULLS LAST,
                     LOWER(TRIM(measurement_source_value)) NULLS LAST,
                     LOWER(TRIM(source_unit)) NULLS LAST
        """)).mappings().all()

        # Every active feature that requires a unit needs at least one possible
        # mapping. The SQL rule engine still checks each actual source unit.
        missing_unit_maps = connection.execute(text("""
            SELECT d.feature_name
            FROM dq_config.measurement_definition d
            WHERE d.is_active AND d.requires_unit
              AND NOT EXISTS (
                  SELECT 1
                  FROM dq_config.measurement_unit_map m
                  WHERE m.is_active
                    AND (
                         (d.measurement_concept_id IS NOT NULL
                          AND m.measurement_concept_id = d.measurement_concept_id)
                      OR (d.measurement_source_value IS NOT NULL
                          AND LOWER(TRIM(m.measurement_source_value)) = LOWER(TRIM(d.measurement_source_value)))
                    )
              )
            ORDER BY d.feature_name
        """)).scalars().all()

        # Validate arithmetic before any source value is converted. Positive
        # multipliers preserve the ordering of range_low and range_high.
        invalid_factors = int(connection.execute(text("""
            SELECT COUNT(*)
            FROM dq_config.measurement_unit_map
            WHERE is_active
              AND (multiplier <= 0
                   OR multiplier::text IN ('NaN', 'Infinity', '-Infinity')
                   OR conversion_offset::text IN ('NaN', 'Infinity', '-Infinity'))
        """)).scalar_one())

        invalid_mapping_rows = int(connection.execute(text("""
            SELECT COUNT(*)
            FROM dq_config.measurement_unit_map
            WHERE is_active
              AND ((measurement_concept_id IS NOT NULL AND measurement_concept_id <= 0)
                OR (unit_concept_id IS NOT NULL AND unit_concept_id <= 0)
                OR COALESCE(TRIM(canonical_unit), '') = ''
                OR (measurement_source_value IS NOT NULL AND TRIM(measurement_source_value) = '')
                OR (source_unit IS NOT NULL AND TRIM(source_unit) = ''))
        """)).scalar_one())
        invalid_definition_rows = int(connection.execute(text("""
            SELECT COUNT(*)
            FROM dq_config.measurement_definition
            WHERE is_active
              AND (COALESCE(TRIM(feature_name), '') = ''
                OR (measurement_concept_id IS NOT NULL AND measurement_concept_id <= 0)
                OR (measurement_source_value IS NOT NULL AND TRIM(measurement_source_value) = ''))
        """)).scalar_one())

        duplicate_concept_maps = int(connection.execute(text("""
            SELECT COUNT(*) FROM (
                SELECT measurement_concept_id, unit_concept_id
                FROM dq_config.measurement_unit_map
                WHERE is_active
                  AND measurement_concept_id IS NOT NULL
                  AND unit_concept_id IS NOT NULL
                GROUP BY measurement_concept_id, unit_concept_id
                HAVING COUNT(*) > 1
            ) duplicates
        """)).scalar_one())
        duplicate_source_maps = int(connection.execute(text("""
            SELECT COUNT(*) FROM (
                SELECT LOWER(TRIM(measurement_source_value)), LOWER(TRIM(source_unit))
                FROM dq_config.measurement_unit_map
                WHERE is_active
                  AND measurement_source_value IS NOT NULL
                  AND source_unit IS NOT NULL
                GROUP BY LOWER(TRIM(measurement_source_value)), LOWER(TRIM(source_unit))
                HAVING COUNT(*) > 1
            ) duplicates
        """)).scalar_one())

    if definition_count == 0:
        raise ValueError(
            "No active measurement definitions exist in dq_config.measurement_definition"
        )
    if invalid_factors:
        raise ValueError(
            f"Found {invalid_factors} active unit mappings with non-positive or non-finite factors"
        )
    if invalid_mapping_rows or invalid_definition_rows:
        raise ValueError(
            "Invalid active DQ configuration rows: "
            f"unit mappings={invalid_mapping_rows}, definitions={invalid_definition_rows}"
        )
    if missing_unit_maps:
        raise ValueError(
            "Active measurements requiring a unit have no active mapping: "
            + ", ".join(missing_unit_maps)
        )
    if duplicate_concept_maps or duplicate_source_maps:
        raise ValueError(
            "Ambiguous active unit mappings: "
            f"concept pairs={duplicate_concept_maps}, source pairs={duplicate_source_maps}"
        )

    # Hashes make each run traceable to the exact rule and mapping release.
    config_files = {
        "rule_catalog_sha256": SOURCE_ROOT / "rules" / "rule_catalog.csv",
        "measurement_definitions_sha256": ROOT / "config" / "measurement_definitions.csv",
        "unit_mapping_sha256": ROOT / "config" / "unit_mapping.csv",
    }
    hashes = {name: _sha256(path) for name, path in config_files.items()}
    definition_payload = [dict(row) for row in definition_rows]
    unit_payload = [dict(row) for row in unit_rows]
    definition_db_digest = hashlib.sha256(
        json.dumps(definition_payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    unit_db_digest = hashlib.sha256(
        json.dumps(unit_payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    combined_db_digest = hashlib.sha256(
        (definition_db_digest + unit_db_digest).encode("ascii")
    ).hexdigest()
    rule_files = sorted((SOURCE_ROOT / "rules" / "sql").glob("*.sql"))
    rule_bundle_digest = hashlib.sha256()
    for rule_file in rule_files:
        rule_bundle_digest.update(rule_file.name.encode("utf-8"))
        rule_bundle_digest.update(rule_file.read_bytes())

    return {
        "active_measurement_definitions": definition_count,
        "active_unit_mappings": unit_count,
        "definitions_without_any_unit_mapping": list(missing_unit_maps),
        "conversion_factor_policy": "multiplier > 0; multiplier and conversion_offset must be finite",
        "database_measurement_definition_sha256": definition_db_digest,
        "database_unit_mapping_sha256": unit_db_digest,
        "database_dq_configuration_sha256": combined_db_digest,
        "rule_sql_files": len(rule_files),
        "rule_sql_bundle_sha256": rule_bundle_digest.hexdigest(),
        **hashes,
    }
