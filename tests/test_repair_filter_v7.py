"""No registry writes. Check filtering across SQL chunks and UI pages."""

import unittest
from unittest.mock import Mock, patch
from agent.correction import manual
from hf_omop_demo import synthetic_reference as synth, source_review


class RepairQueue(unittest.TestCase):
    def test_pages(self):
        rows = [dict(mid=i, person_id=i, label="BNP") for i in range(1, 554)]

        def candidates(conn, run, *, kind, person, page, size):
            self.assertEqual((run, kind, person), ("r", manual.IQR, None))
            return rows[(page - 1) * size : page * size + 1]

        def lookup(reg, batch, item, *, records):
            if item["mid"] <= 500:
                raise synth.AlreadyMatched()
            if item["mid"] == 501:
                raise ValueError("No source")

        conn = Mock()
        conn.exec_driver_sql.return_value = []

        def page(n, auto=True):
            return synth.repair_page(
                None,
                conn,
                {"batch_id": "b", "run_id": "r", "mapping_json": {}},
                manual.IQR,
                None,
                n,
                auto,
            )

        with (
            patch.object(manual, "candidates", side_effect=candidates),
            patch.object(source_review, "measurement_context", return_value={}),
            patch.object(synth, "lookup", side_effect=lookup),
        ):
            first, matched, uncertain = page(1)
            second = page(2)[0]
            self.assertEqual((matched, uncertain), (500, 1))
            self.assertEqual(len(first), 51)
            self.assertEqual(
                [r["mid"] for r in first[:50] + second], list(range(502, 554))
            )
            self.assertEqual(page(1, False)[0][0]["mid"], 501)
            self.assertEqual(page(3)[0], [])
