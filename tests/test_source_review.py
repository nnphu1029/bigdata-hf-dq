import unittest

from hf_omop_demo.source_review import ANNUAL, _comparison, validate_selection


def row(i, rule="IQR_bnp", run="run", done=False):
    return {"issue_id": str(i), "rule_id": rule, "run_id": run, "verified": done}


class BatchVerificationTests(unittest.TestCase):
    def test_limit(self):
        validate_selection([row(i) for i in range(50)], False)
        for items in ([], [row(i) for i in range(51)]):
            with self.assertRaises(ValueError):
                validate_selection(items, False)

    def test_mixed(self):
        for other in (
            row(2, "IQR_heart_rate"),
            row(2, run="stale"),
            row(1),
            row(2, done=True),
        ):
            with self.assertRaises(ValueError):
                validate_selection([row(1), other], False)

    def test_annual(self):
        validate_selection([row(1, ANNUAL)], False)
        with self.assertRaises(ValueError):
            validate_selection([row(1, ANNUAL), row(2, ANNUAL)], False)

    def test_ambiguous_source(self):
        m = {
            "label": "Creatinine",
            "original": "1.5",
            "unit": "mg/dL",
            "num": 1.5,
            "day": "2026-02-02",
            "mid": 11,
            "pid_count": 1,
            "copies": 1,
            "feature": "creatinine_umol_l",
            "canonical": 132.6,
            "canonical_unit": "umol/L",
        }
        slots = {
            "meas_creatinine": {"source_column": "creat", "unit": "mg/dL"},
            "meas_creatinine_unit_col": {"source_column": "u"},
        }
        good = ("a", {"creat": "1.5", "u": "mg/dL"})
        wrong = ("b", {"creat": "1.5", "u": "umol/L"})
        self.assertEqual(_comparison(m, [good], slots)["Đối chiếu"], "Khớp")
        for data in ([], [wrong], [good, good]):
            self.assertNotEqual(_comparison(m, data, slots)["Đối chiếu"], "Khớp")
        for change in (
            {"pid_count": 2},
            {"copies": 2},
            {"num": 2},
            {"canonical": float("nan")},
        ):
            self.assertNotEqual(
                _comparison({**m, **change}, [good], slots)["Đối chiếu"], "Khớp"
            )
