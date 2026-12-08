"""Offline unit tests for settings and statistical detectors.

These tests do not require a live PostgreSQL server. SQL runtime behavior must
still be integration-tested on the same PostgreSQL major version as production.
"""
from __future__ import annotations

import os
import unittest
from datetime import date
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

from generator.generate import build_dataset
from hf_omop_demo.config_loader import read_configuration_frames
from hf_omop_demo.db import _split_sql_statements
from ml.phase3_models import _psi_for_group, run_iqr, run_isolation_forest
from hf_omop_demo.phase2_prepare import build_patient_year_features
from hf_omop_demo.settings import DQSettings


class DemoDataTests(unittest.TestCase):
    def test_cdm_records_follow_the_same_people_across_periods(self):
        windows = {
            "DQ_REFERENCE_START": "2024-01-01",
            "DQ_REFERENCE_END": "2025-12-31",
            "DQ_CURRENT_START": "2026-01-01",
            "DQ_CURRENT_END": "2026-12-31",
        }
        with patch.dict(os.environ, windows):
            files, truth, clean, duplicates = build_dataset(300, seed=42, cdm=True)
        self.assertEqual(clean["patient_id"].nunique(), 100)
        self.assertEqual(len(duplicates), 3)
        self.assertTrue(clean.groupby("patient_id")["admit_date"].nunique().eq(3).all())
        current = clean["admit_date"].dt.year.eq(2026)
        self.assertTrue(clean[current].groupby("patient_id").size().eq(2).all())
        self.assertTrue(clean[~current]["admit_date"].dt.year.isin([2024, 2025]).all())
        self.assertTrue({"bnp", "heart_rate", "systolic_bp", "diastolic_bp", "lvef_range_high"} <= set(files["hospital_a"]))
        self.assertTrue({"condition_end_date", "drug_exposure_end_date", "condition_concept_id"} <= set(truth["field"]))


class SettingsTests(unittest.TestCase):
    """Protect comparison-window and detector configuration invariants."""

    def test_default_settings_are_valid(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = DQSettings.from_env()
        self.assertLess(settings.reference_end, settings.current_start)
        self.assertGreater(settings.iqr_multiplier, 0)

    def test_overlapping_windows_are_rejected(self):
        values = {
            "DQ_REFERENCE_START": "2024-01-01",
            "DQ_REFERENCE_END": "2025-06-30",
            "DQ_CURRENT_START": "2025-06-01",
            "DQ_CURRENT_END": "2025-12-31",
        }
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                DQSettings.from_env()

    def test_non_finite_threshold_is_rejected(self):
        with patch.dict(os.environ, {"DQ_IQR_MULTIPLIER": "nan"}, clear=True):
            with self.assertRaises(ValueError):
                DQSettings.from_env()


class StatisticalDetectorTests(unittest.TestCase):
    """Check the numerical behavior of IQR and PSI on controlled samples."""

    def test_psi_is_zero_for_identical_distribution(self):
        values = np.linspace(1.0, 100.0, 100)
        self.assertAlmostEqual(_psi_for_group(values, values.copy()), 0.0, places=8)

    def test_psi_increases_for_shifted_distribution(self):
        reference = np.linspace(1.0, 10.0, 100)
        current = np.linspace(50.0, 60.0, 100)
        self.assertGreater(_psi_for_group(reference, current), 0.25)

    def test_psi_detects_shift_from_constant_reference(self):
        reference = np.full(100, 10.0)
        self.assertEqual(_psi_for_group(reference, reference.copy()), 0)
        self.assertGreater(_psi_for_group(reference, np.full(100, 50.0)), 0.25)
        self.assertGreater(_psi_for_group(reference, np.full(100, 5.0)), 0.25)

    def test_isolation_forest_partitions_a_year_using_event_dates(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = replace(
                DQSettings.from_env(), reference_start=date(2026, 1, 1), reference_end=date(2026, 3, 31),
                current_start=date(2026, 7, 1), current_end=date(2026, 9, 30), if_min_reference_rows=2,
            )
        measurements = pd.DataFrame([
            dict(person_id=person, measurement_year=2026, measurement_date=when,
                 feature_name="marker", canonical_value=value + person,
                 analysis_eligible=True, enable_model=True)
            for person in (1, 2, 3)
            for when, value in (("2026-02-01", 10), ("2026-05-01", 500), ("2026-08-01", 50))
        ])
        people = pd.DataFrame({"person_id": [1, 2, 3], "year_of_birth": [1960, 1970, 1980]})
        conditions = pd.DataFrame({"person_id": [1], "condition_concept_id": [10],
                                   "condition_start_date": ["2026-08-01"]})
        drugs = pd.DataFrame({"person_id": [1, 1], "drug_exposure_start_date": ["2026-05-01", "2026-08-01"]})
        features = build_patient_year_features(measurements, people, conditions, drugs, settings)
        person = features[features["person_id"].eq(1)].set_index("analysis_period")
        self.assertEqual(person["marker"].to_dict(), {"reference": 11, "current": 51})
        self.assertEqual(person["condition_10"].to_dict(), {"reference": 0, "current": 1})
        self.assertEqual(person["drug_exposure_count"].to_dict(), {"reference": 0, "current": 1})
        with TemporaryDirectory() as folder:
            _, scores, status = run_isolation_forest(features, Path(folder), settings)
        self.assertEqual(status, "COMPLETED")
        self.assertEqual(len(scores), 3)

    def test_iqr_flags_current_outlier_against_reference_window(self):
        settings = DQSettings(
            reference_start=date(2024, 1, 1),
            reference_end=date(2025, 12, 31),
            current_start=date(2026, 1, 1),
            current_end=date(2026, 12, 31),
            iqr_multiplier=1.5,
            psi_warning_threshold=0.10,
            psi_high_threshold=0.25,
            min_reference_group=20,
            min_current_group=1,
            if_contamination=0.05,
            if_min_reference_rows=30,
            minimum_birth_year=1850,
        )
        rows = []
        for index in range(40):
            rows.append({
                "measurement_id": index + 1,
                "person_id": index + 1,
                "measurement_concept_id": 101,
                "feature_name": "test_marker",
                "canonical_unit": "unit",
                "measurement_date": pd.Timestamp("2025-06-01"),
                "measurement_datetime": None,
                "canonical_value": 10.0 + (index % 5) * 0.1,
                "analysis_eligible": True,
                "enable_iqr": True,
            })
        rows.append({
            "measurement_id": 999,
            "person_id": 999,
            "measurement_concept_id": 101,
            "feature_name": "test_marker",
            "canonical_unit": "unit",
            "measurement_date": pd.Timestamp("2026-06-01"),
            "measurement_datetime": None,
            "canonical_value": 1000.0,
            "analysis_eligible": True,
            "enable_iqr": True,
        })
        issues, summary = run_iqr(pd.DataFrame(rows), settings)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["record_id"], "999")
        self.assertEqual(int(summary.iloc[0]["outlier_count"]), 1)


class ConfigurationTests(unittest.TestCase):
    """Ensure local configuration CSVs load with SQL-friendly nullable IDs."""

    def test_configuration_frames_preserve_null_concept_ids(self):
        definitions, unit_map = read_configuration_frames()
        self.assertGreater(len(definitions), 0)
        self.assertGreater(len(unit_map), 0)
        self.assertTrue(definitions["measurement_concept_id"].isna().all())
        self.assertTrue(unit_map["measurement_concept_id"].isna().all())
        self.assertTrue(unit_map["unit_concept_id"].isna().all())
        self.assertTrue((unit_map["multiplier"].astype(float) > 0).all())


class SqlFileParserTests(unittest.TestCase):
    """Ensure DDL splitting ignores semicolons in comments and string literals."""

    def test_semicolons_inside_comments_and_strings_are_not_split(self):
        sql = "SELECT ';' AS value; -- comment with ;\nSELECT 2;"
        statements = _split_sql_statements(sql)
        self.assertEqual(len(statements), 2)
        self.assertEqual(statements[0], "SELECT ';' AS value")
        self.assertIn("SELECT 2", statements[1])

    def test_unterminated_quote_is_rejected(self):
        with self.assertRaises(ValueError):
            _split_sql_statements("SELECT 'unfinished")


if __name__ == "__main__":
    unittest.main()
