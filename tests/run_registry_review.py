"""End-to-end UI exercise, with synthetic data in isolated databases only."""

import os
from uuid import uuid4

from streamlit.testing.v1 import AppTest

from agent.harmonizer.models import MappingSpec
from generator.single_source import build_single_source_dataset
from hf_omop_demo import registry_batches as b
from hf_omop_demo.source_review import assess, browse, compare, decide, history
from scripts.check_gold_review import disposable


def find(widgets, label):
    return next(w for w in widgets if w.label == label)


def exercise(engine):
    b.initialize(engine)
    data = build_single_source_dataset(n=1000, seed=42, rates={})["df"]
    bid = b.submit(engine, "A", "test.csv", data.to_csv(index=False).encode())
    with disposable(b._database(bid)):
        b.process_next(engine)
        batch = b.list_batches(engine)[0]
        assert batch["state"] == "mapping", batch.get("error")
        b.approve_mapping(
            engine, bid, MappingSpec.model_validate_json(batch["mapping_json"]), "demo"
        )
        b.process_next(engine)
        batch = b.list_batches(engine)[0]
        assert batch["state"] == "review", batch.get("error")
        run = batch["run_id"]
        with b.batch_engine(bid) as db, db.connect() as c:
            start = assess(c, 90)
            stats = browse(c, run)
            n = sum(x[1] for x in stats)
            matched = 0
            for rule, count, _ in stats:
                for page in range(1, (count + 49) // 50 + 1):
                    rows = browse(c, run, rule=rule, page=page)
                    links = compare(c, rows, batch["mapping_json"])
                    matched += sum(x["ok"] for x in links.values())
            print("Initial", start, "matched", matched, "/", n)
            assert matched == n and not start["passed"]
            c.commit()
            at = AppTest.from_file(
                os.path.abspath("src/apps/review_app.py"), default_timeout=45
            ).run()

            def check():
                assert not at.exception and not at.error, (at.exception, at.error)

            check()
            find(at.text_input, "Người duyệt").input("fixture")
            find(at.radio, "Công việc").set_value("Xác minh thống kê").run()
            check()
            find(at.selectbox, "Chọn quy tắc").select("IQR_potassium").run()
            check()
            find(at.checkbox, "Chọn cả trang để xem trước").check().run()
            check()
            size = len(at.multiselect[-1].value)
            assert size > 1
            assert find(at.button, f"Xác minh {size} cảnh báo").disabled
            at.text_area[-1].input("Synthetic source fixture")
            next(
                x for x in at.checkbox if x.label.startswith("Tôi đã đối chiếu")
            ).check().run()
            check()
            find(at.button, f"Xác minh {size} cảnh báo").click().run()
            check()
            assert len(history(c)) == size
            print("Verified", size, assess(c, 90))
            c.commit()
            find(at.radio, "Công việc").set_value("Lịch sử xác minh").run()
            check()
            find(at.radio, "Công việc").set_value("Xác minh thống kê").run()
            find(at.radio, "Danh sách").set_value("Đã xác minh").run()
            find(at.checkbox, "Chọn cả trang để xem trước").check().run()
            check()
            at.text_area[-1].input("Revoke test decision")
            next(
                x for x in at.checkbox if x.label.startswith("Tôi xác nhận thu hồi")
            ).check().run()
            find(at.button, f"Thu hồi {size} cảnh báo").click().run()
            check()
            assert len(history(c)) == 2 * size
            assert assess(c, 90)["eligible"] == start["eligible"]
            assert find(at.button, "Phát hành vào Gold chung").disabled
            print("After revoke", assess(c, 90))
            c.commit()
            # Synthetic fixture only. Keep all annual warnings open for the release.
            for rule, _, _ in stats:
                if not rule.startswith("IQR_"):
                    continue
                while True:
                    pending = browse(c, run, rule=rule)
                    if not pending:
                        break
                    shown = compare(c, pending, batch["mapping_json"])
                    c.commit()
                    with b.review_current_batch(engine, bid, run):
                        decide(
                            db,
                            pending,
                            shown,
                            batch["mapping_json"],
                            "fixture",
                            "Generated fixture, release test",
                        )
            end = assess(c, 90)
            assert end["passed"] and end["eligible"] < end["total"]
            c.commit()
            at.run()
            check()
            assert find(at.button, "Phát hành vào Gold chung").disabled
            next(x for x in at.checkbox if x.label.startswith("Tôi xác nhận kết quả")).check().run()
            find(at.button, "Phát hành vào Gold chung").click().run()
            check()
            assert b.list_batches(engine)[0]["state"] == "released"
            assert b.list_releases(engine)[0]["person_count"] == end["eligible"]
            assert b.release(engine, bid, 90) == end["eligible"]
            print("Published", end)
            print(
                "PASS: registry UI review, bulk selection, history, revoke, Gold blocking"
            )


if __name__ == "__main__":
    os.environ["HF_REGISTRY_MODE"] = "1"
    name = "hf_review_gui_" + uuid4().hex
    with disposable(name) as target:
        os.environ["POSTGRES_DB"] = name
        try:
            exercise(target)
        finally:
            import streamlit as st

            st.cache_resource.clear()
            import gc

            gc.collect()
