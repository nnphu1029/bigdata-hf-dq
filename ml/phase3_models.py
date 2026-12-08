"""Statistical and unsupervised anomaly detectors for harmonized data."""
from __future__ import annotations

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from hf_omop_demo.settings import DQSettings


def _in_period(series: pd.Series, start, end) -> pd.Series:
    dates = pd.to_datetime(series, errors="coerce").dt.date
    return dates.between(start, end)


def run_iqr(
    measurements: pd.DataFrame,
    settings: DQSettings,
) -> tuple[list[dict], pd.DataFrame]:
    """Fit IQR fences on a reference period and score a separate current period."""
    if measurements.empty:
        return [], pd.DataFrame()

    valid = measurements[
        measurements["analysis_eligible"]
        & measurements["enable_iqr"].fillna(False).astype(bool)
        & measurements["canonical_value"].notna()
    ].copy()
    reference = valid[_in_period(valid["measurement_date"], settings.reference_start, settings.reference_end)]
    current = valid[_in_period(valid["measurement_date"], settings.current_start, settings.current_end)]

    summaries: list[dict] = []
    issues: list[dict] = []
    grouping = ["measurement_concept_id", "feature_name", "canonical_unit"]

    for key, reference_group in reference.groupby(grouping, dropna=False):
        concept_id, feature_name, canonical_unit = key
        current_group = current[
            (current["measurement_concept_id"] == concept_id)
            & (current["feature_name"] == feature_name)
            & (current["canonical_unit"] == canonical_unit)
        ]
        if (len(reference_group) < settings.min_reference_group
                or len(current_group) < settings.min_current_group):
            continue

        q1 = float(reference_group["canonical_value"].quantile(0.25))
        q3 = float(reference_group["canonical_value"].quantile(0.75))
        iqr = q3 - q1
        lower = q1 - settings.iqr_multiplier * iqr
        upper = q3 + settings.iqr_multiplier * iqr
        flagged = current_group[
            (current_group["canonical_value"] < lower)
            | (current_group["canonical_value"] > upper)
        ]

        summaries.append({
            "measurement_concept_id": int(concept_id),
            "feature_name": str(feature_name),
            "canonical_unit": str(canonical_unit),
            "reference_n": int(len(reference_group)),
            "current_n": int(len(current_group)),
            "q1": q1,
            "q3": q3,
            "iqr": iqr,
            "lower_bound": lower,
            "upper_bound": upper,
            "outlier_count": int(len(flagged)),
        })
        for row in flagged.to_dict(orient="records"):
            issues.append({
                "engine": "IQR",
                "rule_id": f"IQR_{feature_name}",
                "category": "STATISTICAL",
                "issue_type": "UNIVARIATE_OUTLIER",
                "severity": "REVIEW",
                "scope": "RECORD",
                "table_name": "MEASUREMENT",
                "record_id": str(row["measurement_id"]),
                "person_id": int(row["person_id"]),
                "event_timestamp": (
                    row["measurement_datetime"]
                    if pd.notna(row["measurement_datetime"])
                    else row["measurement_date"]
                ),
                "evidence": {
                    "feature_name": str(feature_name),
                    "canonical_value": float(row["canonical_value"]),
                    "canonical_unit": str(canonical_unit),
                    "reference_n": int(len(reference_group)),
                    "iqr_lower_bound": lower,
                    "iqr_upper_bound": upper,
                },
            })

    return issues, pd.DataFrame(summaries)


def _psi_for_group(reference_values: np.ndarray, current_values: np.ndarray) -> float:
    """Calculate PSI using fixed bins derived only from the reference sample."""
    quantile_edges = np.unique(np.quantile(reference_values, np.linspace(0, 1, 11)))
    if len(quantile_edges) < 3:
        minimum = float(np.min(reference_values))
        maximum = float(np.max(reference_values))
        if minimum == maximum:
            quantile_edges = np.array([-np.inf, minimum, np.nextafter(minimum, np.inf), np.inf])
        else:
            quantile_edges = np.linspace(minimum, maximum, 6)
    quantile_edges = quantile_edges.astype(float)
    quantile_edges[0] = -np.inf
    quantile_edges[-1] = np.inf

    reference_counts, _ = np.histogram(reference_values, bins=quantile_edges)
    current_counts, _ = np.histogram(current_values, bins=quantile_edges)
    epsilon = 1e-6
    reference_share = (reference_counts + epsilon) / (reference_counts.sum() + epsilon * len(reference_counts))
    current_share = (current_counts + epsilon) / (current_counts.sum() + epsilon * len(current_counts))
    return float(np.sum((current_share - reference_share) * np.log(current_share / reference_share)))


def run_psi(
    measurements: pd.DataFrame,
    settings: DQSettings,
) -> tuple[list[dict], pd.DataFrame]:
    """Compare reference/current measurement distributions using fixed bins."""
    if measurements.empty:
        return [], pd.DataFrame()

    valid = measurements[
        measurements["analysis_eligible"]
        & measurements["enable_psi"].fillna(False).astype(bool)
        & measurements["canonical_value"].notna()
    ].copy()
    reference = valid[_in_period(valid["measurement_date"], settings.reference_start, settings.reference_end)]
    current = valid[_in_period(valid["measurement_date"], settings.current_start, settings.current_end)]

    summaries: list[dict] = []
    issues: list[dict] = []
    grouping = ["measurement_concept_id", "feature_name", "canonical_unit"]
    for key, reference_group in reference.groupby(grouping, dropna=False):
        concept_id, feature_name, canonical_unit = key
        current_group = current[
            (current["measurement_concept_id"] == concept_id)
            & (current["feature_name"] == feature_name)
            & (current["canonical_unit"] == canonical_unit)
        ]
        if (len(reference_group) < settings.min_reference_group
                or len(current_group) < settings.min_current_group):
            continue

        reference_values = reference_group["canonical_value"].to_numpy(dtype=float)
        current_values = current_group["canonical_value"].to_numpy(dtype=float)
        psi_value = _psi_for_group(reference_values, current_values)
        drift_level = (
            "HIGH" if psi_value >= settings.psi_high_threshold
            else "MODERATE" if psi_value >= settings.psi_warning_threshold
            else "LOW"
        )
        summaries.append({
            "measurement_concept_id": int(concept_id),
            "feature_name": str(feature_name),
            "canonical_unit": str(canonical_unit),
            "reference_n": int(len(reference_group)),
            "current_n": int(len(current_group)),
            "psi": psi_value,
            "drift_level": drift_level,
        })
        if psi_value >= settings.psi_warning_threshold:
            issues.append({
                "engine": "PSI",
                "rule_id": f"PSI_{feature_name}",
                "category": "STATISTICAL",
                "issue_type": "DISTRIBUTION_DRIFT",
                "severity": "WARNING" if drift_level == "HIGH" else "REVIEW",
                "scope": "POPULATION",
                "table_name": "MEASUREMENT",
                "record_id": None,
                "person_id": None,
                "event_timestamp": None,
                "evidence": {
                    "feature_name": str(feature_name),
                    "canonical_unit": str(canonical_unit),
                    "psi": psi_value,
                    "drift_level": drift_level,
                    "reference_period": f"{settings.reference_start}..{settings.reference_end}",
                    "current_period": f"{settings.current_start}..{settings.current_end}",
                    "reference_n": int(len(reference_group)),
                    "current_n": int(len(current_group)),
                },
            })

    return issues, pd.DataFrame(summaries)


def run_isolation_forest(
    features: pd.DataFrame,
    output_dir: Path,
    settings: DQSettings,
) -> tuple[list[dict], pd.DataFrame, str]:
    """Fit on reference patient-years and score current patient-years only."""
    empty_scores = pd.DataFrame(columns=[
        "person_id", "measurement_year", "anomaly_label", "anomaly_score", "feature_columns"
    ])
    if features.empty or "measurement_year" not in features.columns:
        return [], empty_scores, "SKIPPED: no patient-year feature rows"

    if "analysis_period" in features:
        reference_mask = features["analysis_period"].eq("reference")
        current_mask = features["analysis_period"].eq("current")
    else:
        if any((start.month, start.day, end.month, end.day) != (1, 1, 12, 31)
               for start, end in ((settings.reference_start, settings.reference_end),
                                  (settings.current_start, settings.current_end))):
            return [], empty_scores, "SKIPPED: partial-year windows require period-aware features"
        years_as_dates = pd.to_datetime(features["measurement_year"].astype(str) + "-01-01")
        reference_mask = _in_period(years_as_dates, settings.reference_start, settings.reference_end)
        current_mask = _in_period(years_as_dates, settings.current_start, settings.current_end)
    reference = features.loc[reference_mask].copy()
    current = features.loc[current_mask].copy()
    if len(reference) < settings.if_min_reference_rows or current.empty:
        return [], empty_scores, (
            f"SKIPPED: reference rows={len(reference)}, current rows={len(current)}; "
            f"minimum reference rows={settings.if_min_reference_rows}"
        )

    # Use numeric patient-level features only. All-missing columns are excluded
    # before fitting so the imputer cannot silently produce empty features.
    # Identifier codes and the raw birth year are not continuous measurements.
    # age_year is the interpretable demographic feature used by the model.
    protected = {"person_id", "measurement_year", "year_of_birth", "gender_concept_id"}
    numeric_columns = features.select_dtypes(include=[np.number]).columns.difference(protected, sort=False)
    reference_numeric = reference[numeric_columns].replace([np.inf, -np.inf], np.nan)
    numeric_candidates = [
        column for column in numeric_columns if reference_numeric[column].notna().any()
    ]
    if len(numeric_candidates) < 2:
        return [], empty_scores, "SKIPPED: fewer than two usable numeric features"

    x_reference = reference_numeric[numeric_candidates]
    x_current = current[numeric_candidates].replace([np.inf, -np.inf], np.nan)

    preprocessor = Pipeline(steps=[
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
    ])
    reference_matrix = preprocessor.fit_transform(x_reference)
    current_matrix = preprocessor.transform(x_current)

    model = IsolationForest(
        n_estimators=300,
        contamination=settings.if_contamination,
        random_state=20261207,
        n_jobs=-1,
    )
    model.fit(reference_matrix)
    labels = model.predict(current_matrix)
    scores = model.decision_function(current_matrix)

    scored = current[["person_id", "measurement_year"]].copy()
    scored["anomaly_label"] = labels.astype(int)
    scored["anomaly_score"] = scores.astype(float)
    scored["feature_columns"] = ",".join(numeric_candidates)
    output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({
        "preprocessor": preprocessor,
        "model": model,
        "feature_columns": numeric_candidates,
        "settings": settings.__dict__,
    }, output_dir / "isolation_forest.joblib")

    issues: list[dict] = []
    for row in scored[scored["anomaly_label"] == -1].to_dict(orient="records"):
        issues.append({
            "engine": "ISOLATION_FOREST",
            "rule_id": "IF_PATIENT_YEAR_FEATURES",
            "category": "STATISTICAL",
            "issue_type": "MULTIVARIATE_ANOMALY",
            "severity": "REVIEW",
            "scope": "PATIENT_YEAR",
            "table_name": "PATIENT_YEAR_FEATURES",
            "record_id": None,
            "person_id": int(row["person_id"]),
            "event_timestamp": min(pd.Timestamp(f"{int(row['measurement_year'])}-12-31"),
                                   pd.Timestamp(settings.current_end)),
            "evidence": {
                "anomaly_score": float(row["anomaly_score"]),
                "features": numeric_candidates,
                "measurement_year": int(row["measurement_year"]),
            },
        })
    return issues, scored, "COMPLETED"


def run_phase3(
    measurements: pd.DataFrame,
    features: pd.DataFrame,
    output_dir: Path,
    settings: DQSettings,
) -> tuple[list[dict], dict]:
    """Run all configured statistical/ML detectors and persist their artifacts."""
    output_dir.mkdir(parents=True, exist_ok=True)
    iqr_issues, iqr_summary = run_iqr(measurements, settings)
    psi_issues, psi_summary = run_psi(measurements, settings)
    if_issues, if_scores, if_status = run_isolation_forest(features, output_dir, settings)

    iqr_summary.to_parquet(output_dir / "iqr_summary.parquet", index=False, engine="pyarrow")
    psi_summary.to_parquet(output_dir / "psi_summary.parquet", index=False, engine="pyarrow")
    if_scores.to_parquet(output_dir / "isolation_forest_scores.parquet", index=False, engine="pyarrow")

    return iqr_issues + psi_issues + if_issues, {
        "iqr_groups": int(len(iqr_summary)),
        "psi_groups": int(len(psi_summary)),
        "isolation_forest_status": if_status,
        "iqr_issue_count": int(len(iqr_issues)),
        "psi_issue_count": int(len(psi_issues)),
        "isolation_forest_issue_count": int(len(if_issues)),
    }
