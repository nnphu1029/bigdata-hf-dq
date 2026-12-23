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
        with db.connect() as c:
            row = m.candidates(c, batch["run_id"], kind=m.MISSING)[0]
            item = m.inspect_edit(c, batch, row["issue_id"])
        find(at.selectbox, "Chọn phép đo cần sửa").select(row["issue_id"])
        check()
        value = str(
            sample["clean"]
            .set_index("record_id")
            .at[
                item["source"]["Mã dòng nguồn"],
                "nt_probnp" if item["label"] == "NT-proBNP" else "lvef",
            ]
        )
        next(w for w in at.text_input if w.label.startswith("Trị số theo")).input(value)
        check()
        assert find(at.button, "Lưu một thay đổi").disabled
        find(at.text_input, "Mã chứng từ hoặc nguồn đối chiếu (ít nhất 3 ký tự)").input(
            "fixture-01"
        )
        at.text_area[-1].input("Synthetic fixture")
        check()
        next(
            w for w in at.checkbox if w.label.startswith("Tôi đã kiểm tra đúng")
        ).check()
        check()
        find(at.button, "Lưu một thay đổi").click()
        check()
        assert find(at.button, "Phát hành vào Gold chung").disabled
        with db.connect() as c:
            log = m.history(c)
            assert len(log) == 1 and float(log[0]["new_value"]) == float(value)
        find(at.radio, "Công việc").set_value("Lịch sử sửa thủ công")
        check()
        find(at.selectbox, "Chọn lần sửa cần hoàn tác").select(log[0]["correction_id"])
        check()
        find(at.text_input, "Căn cứ hoàn tác (ít nhất 8 ký tự)").input("UI rollback")
        check()
        find(at.button, "Hoàn tác lần sửa đã chọn").click()
        check()
        with db.connect() as c:
            assert m.history(c)[0]["rolled_back_by"] == "test-user"
        find(at.button, "Đưa lô vào hàng đợi kiểm tra lại").click()
        check()
        assert b.list_batches(reg)[0]["state"] == "dq_queued"
        print(
            "PASS manual UI: evidence, confirm, commit, locked Gold, audit, undo, requeue"
        )
    finally:
        database_engine().dispose()
        st.cache_resource.clear()


if __name__ == "__main__":
    main(exercise)
