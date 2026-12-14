"""Run against an isolated PostgreSQL server with CREATE DATABASE permission."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import text
from streamlit.testing.v1 import AppTest

from agent.harmonizer.models import MappingSpec
from generator.single_source import build_single_source_dataset
from hf_omop_demo.db import get_engine
from hf_omop_demo.registry_batches import (
    approve_mapping, initialize, list_batches, list_releases, process_next, release, requeue, submit,
)

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "apps" / "review_app.py"


def main():
    engine = get_engine()
    initialize(engine)
    assert not list_batches(engine), "Use an empty, isolated database."
    data_a = build_single_source_dataset(n=100, seed=42, rates={}, preset="vn_hospital")["df"]
    data_c = build_single_source_dataset(n=200, seed=43, rates={}, preset="unseen_vn_abbrev")["df"]
    a = submit(engine, "A", "a.csv", data_a.to_csv(index=False).encode())
    b = submit(engine, "B", "bad.csv", b"only_a_header")
    c = submit(engine, "C", "c.csv", data_c.to_csv(index=False).encode())
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert all(pool.map(lambda _: process_next(engine), range(3)))
    batches = {row["batch_id"]: row for row in list_batches(engine)}
    assert [batches[key]["state"] for key in (a, b, c)] == ["mapping", "failed_prepare", "mapping"]
    assert [batches[key]["bronze_rows"] for key in (a, b, c)] == [100, None, 200]
    assert len(list_batches(engine, hospital="B")) == 1
    for key in (a, c):
        approve_mapping(engine, key, MappingSpec.model_validate_json(batches[key]["mapping_json"]), "reviewer")
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(lambda _: process_next(engine), range(2)))
    assert {row["state"] for row in list_batches(engine) if row["batch_id"] in (a, c)} == {"review"}
    requeue(engine, a)
    assert process_next(engine)
    with ThreadPoolExecutor(max_workers=2) as pool:
        published = list(pool.map(lambda key: release(engine, key, 0), (a, c)))
    assert all(published)
    assert release(engine, a, 0) == published[0]
    releases = list_releases(engine)
    assert len(releases) == 2 and {row["hospital"] for row in releases} == {"A", "C"}
    with engine.begin() as conn:
        conn.execute(text("UPDATE registry.batch SET bronze_rows = NULL WHERE batch_id = :id"), {"id": a})
    assert list_batches(engine, hospital="A")[0]["bronze_rows"] == 100
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM registry_gold.omop_person")).scalar_one() == sum(published)
        assert conn.execute(text("""
            SELECT count(*) FROM registry_gold.omop_measurement m
            JOIN registry_gold.omop_person p USING (person_id)
            WHERE p.batch_id <> m.batch_id
        """)).scalar_one() == 0
    with patch.dict("os.environ", {"HF_REGISTRY_MODE": "1", "HF_SUBMISSION_HOSPITAL": ""}):
        operator = AppTest.from_file(str(APP_PATH)).run()
        assert not operator.exception and not operator.error
        assert any("Gold chung" in heading.value for heading in operator.subheader)
        operator.selectbox(key="registry_hospital_filter").select("A").run()
        assert list(operator.dataframe[0].value["Dòng Bronze"]) == [100]
        operator.checkbox(key=f"bronze_rows_{a}").check().run()
        assert len(operator.dataframe[1].value) == 25
        assert not operator.exception and not operator.error
    with patch.dict("os.environ", {"HF_REGISTRY_MODE": "1", "HF_SUBMISSION_HOSPITAL": "B"}):
        hospital = AppTest.from_file(str(APP_PATH)).run()
        assert not hospital.exception and not hospital.error
        assert list(hospital.dataframe[0].value["Bệnh viện"]) == ["B"]
        assert not hospital.subheader
    generated = {}
    for source, count in (("A", 2000), ("B", 3000)):
        with patch.dict("os.environ", {"HF_REGISTRY_MODE": "1", "HF_SUBMISSION_HOSPITAL": source}):
            view = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
            view.number_input(key="registry_synthetic_size").set_value(count)
            next(button for button in view.button if button.label == "Sinh và gửi lô").click().run()
            assert not view.exception and not view.error
            generated[source] = view.session_state["registry_receipt"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(pool.map(lambda _: process_next(engine), range(2)))
    batches = {row["batch_id"]: row for row in list_batches(engine)}
    assert batches[generated["A"]]["bronze_rows"] == 2020
    assert batches[generated["B"]]["bronze_rows"] == 3030
    print("PASS: isolated batches, independent failures, DQ recheck and shared Gold.")


if __name__ == "__main__":
    main()
