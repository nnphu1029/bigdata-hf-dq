"""Positive fixture invariants and refusal of unverified delegated approvals."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd
from benchmark.pipeline.positive_fixture import positive_chunk, fixture_manifest, equivalent_fixture_unit
from benchmark.pipeline.eval_pipeline import Run, require_synthetic_authorization, approve_corrections
from hf_omop_demo.settings import DQSettings


class PositiveFixtureTests(unittest.TestCase):
    def test_approved_heart_rate_alias_is_equivalent(self):
        self.assertTrue(equivalent_fixture_unit('meas_heart_rate','bpm','/min'))

    def test_different_creatinine_conversion_is_not_equivalent(self):
        self.assertFalse(equivalent_fixture_unit('meas_creatinine','umol/L','mg/dL'))

    def test_chunk_boundaries_do_not_change_patient_values_or_injection(self):
        settings = DQSettings.from_env()
        full = positive_chunk(0, 2000, 42, settings)
        split = pd.concat([positive_chunk(0, 731, 42, settings), positive_chunk(731, 1269, 42, settings)], ignore_index=True)
        pd.testing.assert_frame_equal(full, split)
        self.assertFalse(full.isna().any().any())
        for col in ('lvef_pct','bnp_pgml','nt_probnp_pgml','creatinine_mgdl','kali_mmol','nhip_tim'):
            self.assertEqual(full[col].iloc[::2].tolist(), full[col].iloc[1::2].tolist())

    def test_generated_errors_match_independent_manifest_including_odd_sizes(self):
        settings = DQSettings.from_env()
        for n in (2000, 2001):
            data = positive_chunk(0, n, 43, settings)
            manifest = fixture_manifest(n, 43, settings)
            ranges = int((data.lvef_range_low > data.lvef_range_high).sum())
            durations = int((data.so_ngay_dung_thuoc == 21).sum())
            self.assertEqual(ranges, manifest['range_error_records'])
            self.assertEqual(durations, manifest['duration_error_records'])
            self.assertEqual(2*ranges+durations, manifest['expected_operations'])


class DelegatedReviewTests(unittest.TestCase):
    def test_cannot_enable_delegated_review_for_exploratory_or_manual_batch(self):
        args = SimpleNamespace(synthetic_review=True)
        for state in ({'scenario':'exploratory','review_mode':'delegated_synthetic_oracle'},
                      {'scenario':'gold_positive','review_mode':'manual'}):
            with self.assertRaises(ValueError):
                require_synthetic_authorization(SimpleNamespace(state=state), args)

    def test_wrong_old_new_values_rejected_before_approval_file_is_written(self):
        with TemporaryDirectory() as directory:
            run = Run(directory)
            run.state.update(scenario='gold_positive', review_mode='delegated_synthetic_oracle', outcome='WAIT_CORRECTION_REVIEW')
            Path(directory,'ops.json').write_text(json.dumps([{'kind':'update','table':'measurement','record_id':1,
                'column':'range_low','old':'80','new':'99'}]))
            Path(directory,'review_groups.json').write_text(json.dumps([{'group_id':'g','ops_file':'ops.json'}]))
            engine = MagicMock()
            with patch.object(run,'engine',return_value=engine), patch('benchmark.pipeline.eval_pipeline.expected_ops',
                    return_value={('measurement',1,'range_low','80','10')}):
                with self.assertRaises(ValueError):
                    approve_corrections(run, SimpleNamespace(synthetic_review=True,reviewer='test'))
            self.assertFalse(Path(directory,'approval.json').exists())


if __name__ == '__main__':
    unittest.main()
