"""Run only on a disposable test server, using the project's synthetic EU data."""

import os

import streamlit as st
from streamlit.testing.v1 import AppTest

from agent.correction import manual as m
from apps.components.db import database_engine
from hf_omop_demo import registry_batches as b
from scripts.check_manual_review import main


def find(widgets, label):
    return next(x for x in widgets if x.label == label)


def exercise(reg, db, batch, sample):
    os.environ.update(
        HF_REGISTRY_MODE="1", POSTGRES_DB=reg.url.database, HF_SUBMISSION_HOSPITAL=""
    )
    at = AppTest.from_file(
        os.path.abspath("src/apps/review_app.py"), default_timeout=45
    )

    def check():
        at.run()
        assert not at.exception and not at.error, (at.exception, at.error)

    try:
        check()
        assert len([w for w in at.text_input if w.label == "Người duyệt"]) == 1
        find(at.text_input, "Người duyệt").input("test-user")
        find(at.radio, "Công việc").set_value("Sửa thủ công")
        check()
        from apps.views import demo_lookup as d
        from unittest.mock import patch

        assert d.matches(reg, batch)
        with patch.object(d, "fixture", return_value=b"wrong"):
            assert not d.matches(reg, batch)
        assert find(at.toggle, "Tự tra cứu bản gốc từ PostgreSQL").value
        check()
        n = 0
        for kind, count in [(m.MISSING, 20), (m.UNIT, 15), (m.RANGE, 10)]:
            find(at.selectbox, "Nội dung cần sửa").select(kind)
            check()
            for _ in range(count):
                with db.connect() as c:
                    row = m.candidates(c, batch["run_id"], kind=kind)[0]
                    item = m.inspect_edit(c, batch, row["issue_id"])
                    assert len(m.history(c)) == n
                key = item["source"]["Mã dòng nguồn"]
                print(
                    kind,
                    key,
                    item["val"],
                    item["source"]["Giá trị gốc"],
                    [x.value for x in at.warning][:2],
                )
                val, ref, why = d.lookup(item)
                assert ref == "DEMO-" + key
                if kind == m.UNIT:
                    assert val == "umol/L"
                else:
                    assert (
                        float(val)
                        == sample["clean"]
                        .set_index("record_id")
                        .at[
                            key, "nt_probnp" if item["label"] == "NT-proBNP" else "lvef"
                        ]
                    )
                btn = find(at.button, f"Xác nhận và lưu phép đo #{item['mid']}")
                assert not btn.disabled
                btn.click()
                check()
                n += 1
        with db.connect() as c:
            assert len(m.history(c)) == 45
        assert find(at.button, "Phát hành vào Gold chung").disabled
        print("PASS 45 UI saves")
    finally:
        database_engine().dispose()
        st.cache_resource.clear()


if __name__ == "__main__":
    from apps.views.demo_lookup import FILE

    from unittest.mock import patch
    from hf_omop_demo.synthetic_reference import generate

    with patch.object(
        b,
        "submit",
        side_effect=lambda reg, h, filename, payload: generate(
            reg, h, "eu_si_hospital", 1000, 42, True
        ),
    ):
        main(exercise, FILE)
