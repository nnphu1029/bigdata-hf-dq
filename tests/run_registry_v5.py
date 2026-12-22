"""Synthetic fixture only. Runs UI actions in disposable databases."""

import os
from uuid import uuid4
from streamlit.testing.v1 import AppTest
from agent.correction import manual as m
from hf_omop_demo import registry_batches as b
from scripts.check_gold_review import disposable


def exercise(e):
    b.initialize(e)
    at = AppTest.from_file(
        os.path.abspath("src/apps/review_app.py"), default_timeout=45
    ).run()

    def f(ws, label):
        return next(x for x in ws if x.label.startswith(label))

    def check():
        assert not at.exception and not at.error, (at.exception, at.error)

    check()
    f(at.selectbox, "Cấu trúc").select("eu_si_hospital")
    f(at.button, "Sinh và gửi").click().run()
    check()
    bid = b.list_batches(e)[0]["batch_id"]
    with disposable(b._database(bid)):
        b.process_next(e)
        f(at.button, "Cập nhật").click().run()
        check()
        print(b.list_batches(e)[0]["bronze_rows"])
        assert f(at.button, "Xác nhận nạp").disabled
        f(at.button, "Chạy thử").click().run()
        f(at.text_input, "Người duyệt ánh").input("fixture").run()
        f(at.button, "Xác nhận nạp").click().run()
        check()
        b.process_next(e)
        f(at.button, "Cập nhật").click().run()
        check()
        assert f(at.button, "Phát hành").disabled
        print("release locked", f(at.button, "Phát hành").disabled)
        f(at.radio, "Công việc").set_value("Xác minh thống kê").run()
        check()
        print("verification available", [x.label for x in at.selectbox])
        assert not any(x.label == "Chọn quy tắc" for x in at.selectbox)
        assert f(at.number_input, "Ngưỡng Gold").value == 90
        f(at.radio, "Công việc").set_value("Đề xuất của Agent").run()
        f(at.text_input, "Người duyệt").input("qa").run()
        for count in [6, 1]:
            for _ in range(count):
                check()
                btn = f(at.button, "Duyệt & áp dụng")
                print(btn.label)
                btn.click().run()
            check()
            f(at.button, "Đưa lô vào").click().run()
            b.process_next(e)
            f(at.button, "Cập nhật").click().run()
            check()
        print("PASS flow", b.checkpoints(e, b.list_batches(e)[0]["batch_id"]))
        f(at.radio, "Công việc").set_value("Sửa thủ công").run()
        f(at.toggle, "Tự tra cứu").set_value(True).run()
        for kind, n in [(m.MISSING, 20), (m.UNIT, 15), (m.RANGE, 10)]:
            f(at.selectbox, "Nội dung cần sửa").select(kind).run()
            for j in range(n):
                check()
                save = f(at.button, "Xác nhận và lưu phép đo")
                assert not save.disabled
                save.click().run()
            print(kind, n)
        f(at.button, "Đưa lô vào").click().run()
        b.process_next(e)
        f(at.button, "Cập nhật").click().run()
        check()
        print("After manual", b.checkpoints(e, bid)[-1])
        f(at.radio, "Công việc").set_value("Xác minh thống kê").run()
        for rule, n in [
            ("IQR_bnp", 50),
            ("IQR_bnp", 10),
            ("IQR_creatinine_umol_l", 16),
            ("IQR_heart_rate", 19),
            ("IQR_ntprobnp", 50),
        ]:
            f(at.selectbox, "Chọn quy tắc").select(rule).run()
            f(at.checkbox, "Chọn cả trang").check().run()
            check()
            assert len(at.multiselect[-1].value) == n
            at.text_area[-1].input("Simulated review on synthetic fixture only")
            f(at.checkbox, "Tôi đã đối chiếu").check().run()
            f(at.button, f"Xác minh {n} cảnh báo").click().run()
            check()
            print(rule, n)
        assert f(at.button, "Phát hành").disabled
        f(at.checkbox, "Tôi xác nhận kết quả").check().run()
        f(at.button, "Phát hành").click().run()
        check()
        rec = b.list_releases(e)[0]
        print("Gold", rec)
        assert (
            rec["released_by"] == "qa"
            and rec["person_count"] >= 301
            and rec["total_count"] == 334
        )
        assert not any(btn.label.startswith("Phát hành") for btn in at.button)
        print("PASS V5 UI")


if __name__ == "__main__":
    import streamlit as st

    name = "hf_v5_" + uuid4().hex
    os.environ.update(
        HF_REGISTRY_MODE="1",
        HF_SUBMISSION_HOSPITAL="",
        POSTGRES_DB=name,
        LLM_BACKEND="none",
    )
    with disposable(name) as e:
        try:
            exercise(e)
        finally:
            from apps.components.db import database_engine

            database_engine().dispose()
            st.cache_resource.clear()
