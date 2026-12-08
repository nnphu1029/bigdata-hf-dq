"""Build measurement-harmonization and patient-year analysis datasets."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .settings import DQSettings


def run_phase2(engine: Engine, output_dir: Path, settings: DQSettings | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Normalize configured measurement units and assemble analysis features.

    The canonical values are derived data saved as Parquet; the OMOP source
    rows are never overwritten. Concept-ID unit mappings take priority over
    source-text mappings when both are configured.
    """
    measurement_query = """
        SELECT m.measurement_id, m.person_id, m.measurement_concept_id,
               m.measurement_date, m.measurement_datetime,
               m.value_as_number, m.value_as_concept_id,
               m.unit_concept_id, m.range_low, m.range_high,
               m.measurement_source_value, m.unit_source_value,
               md.feature_name, md.requires_numeric, md.requires_unit,
               md.enable_iqr, md.enable_psi, md.enable_model,
                CASE
                    WHEN md.requires_unit = FALSE THEN 'NOT_REQUIRED'
                    ELSE um.canonical_unit
                END AS canonical_unit,

                CASE
                    WHEN md.requires_unit = FALSE THEN 1.0
                    ELSE um.multiplier
                END AS multiplier,

                CASE
                    WHEN md.requires_unit = FALSE THEN 0.0
                    ELSE um.conversion_offset
                END AS conversion_offset,
               CASE
                   WHEN um.measurement_concept_id IS NOT NULL
                    AND um.unit_concept_id IS NOT NULL
                    AND um.measurement_concept_id = m.measurement_concept_id
                    AND um.unit_concept_id = m.unit_concept_id THEN 'CONCEPT_ID'
                   WHEN um.measurement_source_value IS NOT NULL THEN 'SOURCE_VALUE'
                   ELSE NULL
               END AS mapping_method
        FROM cdm.measurement m
        LEFT JOIN LATERAL (
            SELECT definition.*
            FROM dq_config.measurement_definition definition
            WHERE definition.is_active
              AND ((definition.measurement_concept_id IS NOT NULL
                    AND definition.measurement_concept_id = m.measurement_concept_id)
                OR (definition.measurement_source_value IS NOT NULL
                    AND LOWER(TRIM(definition.measurement_source_value)) = LOWER(TRIM(m.measurement_source_value))))
            ORDER BY CASE WHEN definition.measurement_concept_id = m.measurement_concept_id
                          AND definition.measurement_concept_id IS NOT NULL THEN 0 ELSE 1 END
            LIMIT 1
        ) md ON TRUE
        LEFT JOIN LATERAL (
            SELECT mapping.*
            FROM dq_config.measurement_unit_map mapping
            WHERE mapping.is_active
              AND (
                   (mapping.measurement_concept_id IS NOT NULL
                    AND mapping.unit_concept_id IS NOT NULL
                    AND mapping.measurement_concept_id = m.measurement_concept_id
                    AND mapping.unit_concept_id = m.unit_concept_id)
                OR (mapping.measurement_source_value IS NOT NULL
                    AND mapping.source_unit IS NOT NULL
                    AND LOWER(TRIM(mapping.measurement_source_value)) = LOWER(TRIM(m.measurement_source_value))
                    AND LOWER(TRIM(mapping.source_unit)) = LOWER(TRIM(m.unit_source_value)))
              )
            ORDER BY CASE WHEN mapping.measurement_concept_id = m.measurement_concept_id
                           AND mapping.measurement_concept_id IS NOT NULL THEN 0 ELSE 1 END
            LIMIT 1
        ) um ON TRUE
        ORDER BY m.person_id, m.measurement_date, m.measurement_id
    """
    with engine.connect() as connection:
        measurements = pd.read_sql_query(text(measurement_query), connection)
        people = pd.read_sql_query(
            text("SELECT person_id, year_of_birth, gender_concept_id FROM cdm.person"),
            connection,
        )
        conditions = pd.read_sql_query(
            text("SELECT person_id, condition_concept_id, condition_start_date FROM cdm.condition_occurrence"),
            connection,
        )
        drugs = pd.read_sql_query(
            text("SELECT person_id, drug_exposure_start_date FROM cdm.drug_exposure"),
            connection,
        )

    # Preserve source values and calculate canonical values in separate fields.
    for numeric_column in ("value_as_number", "range_low", "range_high"):
        measurements[numeric_column] = pd.to_numeric(measurements[numeric_column], errors="coerce")
    measurements["canonical_value"] = (
        measurements["value_as_number"] * measurements["multiplier"] + measurements["conversion_offset"]
    )
    measurements["canonical_range_low"] = (
        measurements["range_low"] * measurements["multiplier"] + measurements["conversion_offset"]
    )
    measurements["canonical_range_high"] = (
        measurements["range_high"] * measurements["multiplier"] + measurements["conversion_offset"]
    )

    # Do not pass NaN/Infinity through to IQR, PSI, or scikit-learn. The SQL
    # rule catalog separately reports non-finite source values as data issues.
    numeric_is_finite = np.isfinite(measurements["value_as_number"].astype(float))
    canonical_is_finite = np.isfinite(measurements["canonical_value"].astype(float))
    measurements["analysis_eligible"] = (
        measurements["value_as_number"].notna()
        & numeric_is_finite
        & canonical_is_finite
        & measurements["canonical_unit"].notna()
        & measurements["feature_name"].notna()
    )
    measurements["canonical_unit"] = measurements["canonical_unit"].fillna("UNMAPPED")
    measurements["measurement_year"] = pd.to_datetime(
        measurements["measurement_date"], errors="coerce"
    ).dt.year

    output_dir.mkdir(parents=True, exist_ok=True)
    measurements.to_parquet(output_dir / "measurement_analysis.parquet", index=False, engine="pyarrow")

    values = build_patient_year_features(measurements, people, conditions, drugs, settings or DQSettings.from_env())
    values.to_parquet(output_dir / "evaluation_feature_dataset.parquet", index=False, engine="pyarrow")
    return measurements, values


def _comparison_period(dates, settings):
    dates = pd.to_datetime(dates, errors="coerce")
    periods = pd.Series(index=dates.index, dtype="object")
    for label, start, end in (
        ("reference", settings.reference_start, settings.reference_end),
        ("current", settings.current_start, settings.current_end),
    ):
        periods.loc[dates.between(pd.Timestamp(start), pd.Timestamp(end))] = label
    return periods


def build_patient_year_features(measurements, people, conditions, drugs, settings):
    """Aggregate each person-year separately within each comparison period."""
    keys = ["person_id", "measurement_year", "analysis_period"]
    eligible = measurements[
        measurements["analysis_eligible"]
        & measurements["enable_model"].fillna(False).astype(bool)
    ].copy()
    eligible["analysis_period"] = _comparison_period(eligible["measurement_date"], settings)
    eligible = eligible.dropna(subset=["analysis_period"])
    if eligible.empty:
        values = pd.DataFrame(columns=keys)
    else:
        values = eligible.pivot_table(
            index=keys,
            columns="feature_name",
            values="canonical_value",
            aggfunc="median",
        ).reset_index()
        values.columns.name = None

    values = values.merge(people, on="person_id", how="left")
    values["age_year"] = values["measurement_year"] - values["year_of_birth"]

    # Condition flags are time-aware: a condition is included only from the
    # year it was first recorded, preventing future diagnoses leaking backward.
    if not conditions.empty and not values.empty:
        conditions = conditions.assign(condition_start_date=pd.to_datetime(conditions["condition_start_date"]))
        year_end = pd.to_datetime(
            values["measurement_year"].astype(int).astype(str) + "-12-31"
        )
        period_end = pd.to_datetime(values["analysis_period"].map({
            "reference": settings.reference_end, "current": settings.current_end,
        }))
        cutoff = year_end.where(year_end <= period_end, period_end)
        for concept_id, group in conditions[conditions["condition_concept_id"] > 0].groupby("condition_concept_id"):
            first_recorded = group.groupby("person_id")["condition_start_date"].min()
            first_for_patient = values["person_id"].map(first_recorded)
            values[f"condition_{int(concept_id)}"] = (
                first_for_patient.notna() & (first_for_patient <= cutoff)
            ).astype(int)

    # Drug exposure count is a simple utilization feature, not a medication
    # effectiveness or adherence measure.
    if not drugs.empty and not values.empty:
        drug_dates = pd.to_datetime(drugs["drug_exposure_start_date"])
        drugs = drugs.assign(measurement_year=drug_dates.dt.year, analysis_period=_comparison_period(drug_dates, settings))
        annual_drugs = (
            drugs.groupby(keys).size()
            .rename("drug_exposure_count").reset_index()
        )
        values = values.merge(annual_drugs, on=keys, how="left")
    if "drug_exposure_count" not in values.columns:
        values["drug_exposure_count"] = 0
    values["drug_exposure_count"] = values["drug_exposure_count"].fillna(0)

    return values
