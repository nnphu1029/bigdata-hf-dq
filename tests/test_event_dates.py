from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from hf_omop_demo.phase4_5 import normalize_issues


class EventDateTests(unittest.TestCase):
    def test_mixed_date_and_timestamp(self):
        stamps = [date(2026, 6, 8), datetime(2026, 3, 20, 9, 30, 11), None, "bad"]
        for values in (stamps, stamps[::-1]):
            with self.subTest(values=values), TemporaryDirectory() as tmp:
                items = [{"record_id": i, "event_timestamp": v} for i, v in enumerate(values)]
                result = normalize_issues(items, Path(tmp))
                for v, actual in zip(values, result.event_timestamp):
                    if isinstance(v, date):
                        self.assertEqual(actual, pd.Timestamp(v))
                    else:
                        self.assertTrue(pd.isna(actual))
