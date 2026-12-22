import unittest
from apps.views.demo_lookup import FIELDS, lookup_upload
from agent.correction import manual as m


class Reference(unittest.TestCase):
    def test_inputs(self):
        item = dict(
            batch_id="a",
            unit="%",
            mid=1,
            val=None,
            kind=m.MISSING,
            units=["%"],
            day="2026-01-01",
            label="LVEF",
            source={
                "Mã dòng nguồn": "r",
                "Ngày": "2026-01-01",
                "Mã đo": 1,
                "Giá trị gốc": "",
                "Đơn vị": "%",
                "Đối chiếu": "Khớp",
            },
        )
        data = "a,r,2026-01-01,LVEF,MISSING,%,45,ref,test fixture"

        def read(row):
            return lookup_upload((",".join(FIELDS) + "\n" + row).encode(), item)

        self.assertEqual(read(data)[:2], ("45", "ref"))
        for row in [
            data + "\n" + data,
            "b" + data[1:],
            data.replace("%", "mL"),
            data.replace("45", "130"),
            data.replace("MISSING", "0"),
            data.replace("2026", "2025"),
        ]:
            with self.assertRaises(ValueError):
                read(row)
