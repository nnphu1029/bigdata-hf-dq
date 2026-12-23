"""Switch two unrelated disposable batches, verify scoped uploads, state and DQ."""

import os
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import streamlit as st
from sqlalchemy import text
from streamlit.testing.v1 import AppTest

from apps.components.db import database_engine
from hf_omop_demo import registry_batches as b
from hf_omop_demo import synthetic_reference as synth
from scripts.check_gold_review import disposable


def main():
    name = "isolation_" + uuid4().hex
    os.environ.update(
        HF_REGISTRY_MODE="2",
        HF_SUBMISSION_HOSPITAL="",
        POSTGRES_DB=name,
        LLM_BACKEND="none",
        DECISION_BACKEND="heuristic",
    )
    with ExitStack() as stack:
        reg = stack.enter_context(disposable(name))
        b.initialize(reg)
        at = AppTest.from_file(
            str(Path("src/apps/review_app.py").resolve()), default_timeout=60
        ).run()

        def check():
            assert not at.exception and not at.error, (at.exception, at.error)

        def f(ws, prefix):
            check()
            return next(x for x in ws if x.label.startswith(prefix))

        def visit(page):
            at.switch_page("unified_pages/" + page + ".py").run()
            check()

        def pick(bid):
            f(at.selectbox, "Chọn lô").select(bid).run()
            check()
            assert at.session_state["v8_bid"] == bid

        def submit():
            f(at.button, "Tiếp theo").click().run()
            f(at.button, "Nạp vào").click().run()
            check()
            bid = at.session_state["v8_bid"]
            stack.enter_context(disposable(b._database(bid)))
            assert b.process_next(reg)
            at.run()
            f(at.button, "Tiếp theo").click().run()
            check()
            assert (
                at.session_state["cdm_mapping_spec"].source_name
                == at.session_state["v8_batch"]["filename"]
            )
            return bid

        def approve():
            f(at.button, "Tiếp theo").click().run()
            f(at.text_input, "Người duyệt mapping").input("tester").run()
            f(at.button, "Xác nhận nạp").click().run()
            check()
            assert b.process_next(reg)
            visit("review")

        f(at.number_input, "Số bản ghi").set_value(300)
        f(at.button, "Bỏ chọn tất cả").click().run()
        f(at.checkbox, "Thiếu kết quả đo").check().run()
        f(at.number_input, "Tỷ lệ Thiếu kết quả đo").set_value(3.0).run()
        f(at.button, "Sinh nguồn").click().run()
        assert at.session_state["cdm_dataset"]["rates"] == {"missing": 0.03}
        a = submit()
        f(at.selectbox, "Chế độ Agent").select("hybrid")
        f(at.button, "Phân tích").click().run()
        check()
        assert at.session_state["cdm_mapping_spec"].metrics.mode == "hybrid"
        f(at.button, "Dùng khuôn").click().run()
        approve()
        f(at.number_input, "Ngưỡng Gold").set_value(72).run()
        f(at.text_input, "Người duyệt").input("A-only").run()
        visit("ingest")
        pick("new")
        f(at.selectbox, "Bệnh viện").select("B").run()
        raw = synth._build("vn_hospital", 600, 103, False)[1]
        at.file_uploader[0].upload(
            "synth_vn_hospital_600_seed103.csv", raw, "text/csv"
        ).run()
        check()
        other = submit()
        assert not any(x.label.startswith("Dùng khuôn") for x in at.button)
        assert "cdm_dry_run" not in at.session_state
        approve()
        assert f(at.number_input, "Ngưỡng Gold").value == 90
        assert f(at.text_input, "Người duyệt").value == ""
        assert at.session_state["v8_batch"]["origin"] == "upload"
        assert at.session_state["v8_batch"]["hospital"] == "B"
        count = f(at.metric, "Tổng hồ sơ").value
        pick(a)
        assert f(at.number_input, "Ngưỡng Gold").value == 72
        assert f(at.text_input, "Người duyệt").value == "A-only"
        assert f(at.metric, "Tổng hồ sơ").value != count
        visit("dashboard")
        first = f(at.metric, "Tổng bản ghi CDM").value
        pick(other)
        assert f(at.metric, "Tổng bản ghi CDM").value != first
        with reg.connect() as c:
            assert (
                c.scalar(
                    text(
                        "select count(*) from demo_reference.original where batch_id=:id"
                    ),
                    {"id": other},
                )
                == 0
            )
            assert (
                c.scalar(
                    text(
                        "select count(*) from demo_reference.original where batch_id=:id"
                    ),
                    {"id": a},
                )
                == 300
            )
        print(
            "PASS custom rates, offline hybrid, upload, selection, threshold, reviewer, isolated dashboards"
        )
        database_engine().dispose()
        st.cache_resource.clear()


if __name__ == "__main__":
    main()
