import unittest

from agent.correction import manual as m


class ManualGuardTests(unittest.TestCase):
    def setUp(self):
        self.item = {
            "mid": 1,
            "label": "LVEF",
            "val": None,
            "unit": "%",
            "units": ["%"],
            "kind": m.MISSING,
        }

    def test_decimal_comma(self):
        self.assertEqual(m.plan(self.item, "40,5").new, "40.5")

    def test_invalid(self):
        for x in ["nan", "Inf", "-1", "101", "100.1", "1.2.3", "", "1e3", "0;"]:
            with self.assertRaises(ValueError):
                m.plan(self.item, x)

    def test_unchanged(self):
        with self.assertRaises(ValueError):
            m.plan({**self.item, "val": "40", "kind": m.RANGE}, "40.0")

    def test_unmapped(self):
        with self.assertRaises(ValueError):
            m.plan({**self.item, "unit": "unknown"}, "35")

    def test_unit_only(self):
        item = {**self.item, "kind": m.UNIT, "unit": "unknown"}
        self.assertEqual(m.plan(item, "%").column, "unit_source_value")
        with self.assertRaises(ValueError):
            m.plan(item, "mg/dL")

    def test_unknown_rule(self):
        with self.assertRaises(ValueError):
            m.plan({**self.item, "kind": "unrecognized"}, "22")

    def test_ambiguous(self):
        for source in [
            None,
            {"Đối chiếu": "Nhiều bản ghi có thể khớp"},
            {"Đối chiếu": "Thiếu ánh xạ"},
        ]:
            self.assertFalse(m.source_available(source))
