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
        check()
        return next((x for x in ws if x.label.startswith(label)), None) or failed(label)

    def failed(label):
        raise AssertionError(
            (label, [x.label for x in at.button], [x.value for x in at.info])
        )

    def check():
        assert not at.exception and not at.error, (at.exception, at.error)

    check()
    preset = os.environ.get("TEST_PRESET", "vn_hospital")
    f(at.selectbox, "Cấu trúc").select(preset)
    f(at.button, "Sinh nguồn").click().run()
    f(at.button, "Tiếp theo").click().run()
    f(at.button, "Nạp vào").click().run()
    check()
    bid = b.list_batches(e)[0]["batch_id"]
    with disposable(b._database(bid)):
        b.process_next(e)
        f(at.button, "Cập nhật").click().run()
        check()
        print(b.list_batches(e)[0]["bronze_rows"])
        f(at.button, "Tiếp theo").click().run()
        check()
        f(at.selectbox, "Chế độ Agent").select("heuristic")
        f(at.button, "Phân tích & Đề xuất").click().run()
        f(at.button, "Dùng khuôn").click().run()
        f(at.button, "Tiếp theo").click().run()
        f(at.text_input, "Người duyệt mapping").input("fixture").run()
        f(at.button, "Xác nhận nạp").click().run()
        check()
        assert b.list_batches(e)[0]["state"] == "dq_queued"
        b.process_next(e)

        def visit(name):
            at.switch_page("unified_pages/" + name + ".py").run()
            check()
            print(
                "Page",
                name,
                [x.value for x in at.title],
                [x.value for x in at.metric][:6],
            )

        visit("dashboard")
        assert any(x.label == "Tổng bản ghi CDM" for x in at.metric)
        assert f(at.metric, "Đề xuất chờ duyệt").value == "6"
        visit("benchmark")
        visit("registry")
        visit("review")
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
        for kind in [m.MISSING, m.IQR]:
            f(at.selectbox, "Nội dung cần sửa").select(kind).run()
            check()
            selectors = [x for x in at.selectbox if x.label == "Chọn phép đo cần sửa"]
            if kind == m.MISSING:
                assert not selectors
            else:
                from hf_omop_demo import synthetic_reference as synth

                batch = b.list_batches(e)[0]
                with b.batch_engine(bid) as db, db.connect() as c:
                    visible, skipped, unknown = synth.repair_page(
                        e, c, batch, kind, None, 1, True
                    )
                    print("IQR", len(visible), "matched", skipped, "uncertain", unknown)
                    assert len(visible) == 20 and skipped == 140 and unknown == 0
                    assert len(visible[:50]) == (
                        len(selectors[0].options) if selectors else 0
                    )
                    for r in visible:
                        item = m.inspect_edit(c, batch, r["issue_id"])
                        line = item["source"]
                        k = line["Mã dòng nguồn"]
                        original = synth.originals(e, batch, [k])[k]
                        val, unit, _, _ = synth.compare(line, original)
                        assert val != float(item["val"]) and unit == item["unit"]
                        print("difference", r["mid"], r["label"], r["val"], val)
        assert any("khớp bản gốc" in x.value for x in at.caption)
        for _ in range(20):
            f(at.button, "Xác nhận và lưu phép đo").click().run()
            check()
        assert not any(x.label == "Chọn phép đo cần sửa" for x in at.selectbox)
        f(at.number_input, "Ngưỡng Gold").set_value(91).run()
        assert f(at.button, "Phát hành").disabled
        f(at.button, "Đưa lô vào").click().run()
        b.process_next(e)
        f(at.button, "Cập nhật").click().run()
        check()
        assert f(at.number_input, "Ngưỡng Gold").value == 91
        print("After manual", b.checkpoints(e, bid)[-1])
        f(at.radio, "Công việc").set_value("Xác minh thống kê").run()
        for rule, n in [
            ("IQR_bnp", 50),
            ("IQR_bnp", 10),
            ("IQR_creatinine_umol_l", 16),
            ("IQR_heart_rate", 9),
            ("IQR_ntprobnp", 50),
        ]:
            f(at.selectbox, "Chọn quy tắc").select(rule).run()
            f(at.checkbox, "Chọn cả trang").check().run()
            check()
            n = len(at.multiselect[-1].value)
            assert n > 0
            at.text_area[-1].input("Simulated review on synthetic fixture only")
            f(at.checkbox, "Tôi đã đối chiếu").check().run()
            f(at.button, f"Xác minh {n} cảnh báo").click().run()
            check()
            print(rule, n)
        assert f(at.button, "Phát hành").disabled
        f(at.checkbox, "Tôi xác nhận kết quả").check().run()
        f(at.number_input, "Ngưỡng Gold").set_value(100).run()
        assert f(at.button, "Phát hành").disabled
        f(at.number_input, "Ngưỡng Gold").set_value(91).run()
        assert not f(at.checkbox, "Tôi xác nhận kết quả").value
        f(at.checkbox, "Tôi xác nhận kết quả").check().run()
        f(at.button, "Phát hành").click().run()
        check()
        rec = b.list_releases(e)[0]
        print("Gold", rec)
        assert (
            rec["released_by"] == "qa"
            and rec["threshold"] == 91
            and rec["person_count"] >= 304
            and rec["total_count"] == 334
        )
        assert not any(btn.label.startswith("Phát hành") for btn in at.button)
        visit("dashboard")
        assert f(at.metric, "Cổng Gold").value == "Đã phát hành"
        assert f(at.metric, "Đề xuất chờ duyệt").value == "0"
        visit("registry")
        assert b.list_releases(e)[0]["threshold"] == 91
        print("PASS V8 UI")


if __name__ == "__main__":
    import streamlit as st

    name = "hf_v8_" + uuid4().hex
    os.environ.update(
        HF_REGISTRY_MODE="2",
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
