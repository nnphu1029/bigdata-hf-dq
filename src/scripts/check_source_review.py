"""Smoke test using a disposable database. Never loads or edits a submitted batch."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from hf_omop_demo import gold
from hf_omop_demo.config_loader import load_configuration
from hf_omop_demo.db import SOURCE_ROOT, execute_sql_file
from hf_omop_demo.source_review import browse, compare, decide, history
from scripts.check_gold_review import disposable


def main():
    if not __debug__:
        raise RuntimeError("Tests need assertions")
    slots = {
        "person_source_value": "patient",
        "event_date": "on_day",
        "source_record_id": "ref",
        "meas_potassium": "k",
    }
    mapping = {
        "mappings": [
            {"source_column": col, "semantic_slot": slot, "unit": "mmol/L"}
            for slot, col in slots.items()
        ]
    }
    with disposable("hf_bulk_test_" + uuid4().hex) as db:
        execute_sql_file(db, SOURCE_ROOT / "sql" / "00_schema.sql")
        load_configuration(db)
        with db.begin() as c:
            gold.set_demo_revision(c)
            c.exec_driver_sql("""CREATE SCHEMA IF NOT EXISTS bronze;
                CREATE TABLE bronze.raw_source(patient text, on_day text, ref text, k text);
                INSERT INTO bronze.raw_source VALUES ('P1','20/03/2026','A1','2.9'),('P2','20/03/2026','A2','2.9');
                INSERT INTO cdm.person(person_id,person_source_value,gender_concept_id,year_of_birth,race_concept_id,ethnicity_concept_id)
                    SELECT id,'P'||id,0,1970,0,0 FROM generate_series(1,2) s(id);
                INSERT INTO cdm.measurement(measurement_id,person_id,measurement_concept_id,measurement_date,measurement_type_concept_id,
                    measurement_source_value,value_as_number,value_source_value,unit_source_value)
                    SELECT person_id,person_id,0,'2026-03-20',0,'Potassium',2.9,'2.9','mmol/L' FROM cdm.person;
                INSERT INTO analytics.dq_run(run_id,status,finished_at,summary_json)
                    SELECT 'run','COMPLETED',now(),json_build_object('demo_revision',revision)::text FROM analytics.bronze_demo_load;
                INSERT INTO analytics.issue_detail(run_id,issue_id,person_id,engine,rule_id,category,issue_type,severity,scope,table_name,record_id,event_timestamp,evidence_json)
                    SELECT 'run',person_id::text,person_id,'IQR','IQR_potassium','STATISTICAL','UNIVARIATE_OUTLIER',
                      'REVIEW','RECORD','MEASUREMENT',person_id::text,'2026-03-20',
                      '{"feature_name":"potassium","canonical_value":2.9,"canonical_unit":"mmol/L","iqr_lower_bound":2.95,"iqr_upper_bound":5.75}'
                    FROM cdm.person""")
            rows = browse(c, "run", rule="IQR_potassium")
            seen = compare(c, rows, mapping)
            assert len(rows) == 2 and all(x["ok"] for x in seen.values())
            assert seen["2"]["lines"][0]["Mã dòng nguồn"] == "A2"
            c.exec_driver_sql("UPDATE bronze.raw_source SET k='3.8' WHERE ref='A2'")

        def save(user):
            try:
                decide(db, rows, seen, mapping, user, "Test fixture")
                return True
            except ValueError:
                return False

        assert not save("first")
        with db.begin() as c:
            assert not history(c)
            c.exec_driver_sql("UPDATE bronze.raw_source SET k='2.9' WHERE ref='A2'")
            c.exec_driver_sql(
                "INSERT INTO bronze.raw_source SELECT * FROM bronze.raw_source WHERE ref='A1'"
            )
            assert not compare(c, rows, mapping)["1"]["ok"]
            c.exec_driver_sql("DELETE FROM bronze.raw_source WHERE ref='A1'")
            assert not compare(c, rows, mapping)["1"]["ok"]
            c.exec_driver_sql(
                "INSERT INTO bronze.raw_source VALUES ('P1','20/03/2026','A1','2.9')"
            )
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(save, ["first", "second"])) == [False, True]
        with db.connect() as c:
            verified = browse(c, "run", rule="IQR_potassium", verified=True)
            assert len(verified) == 2 and gold.assess(c, 90)["eligible"] == 2
            events = history(c)
            assert len(events) == 2 and len({x["Mã thao tác"] for x in events}) == 1
            assert len(history(c, person=1, reviewer=events[0]["Người duyệt"])) == 1
        decide(db, verified, seen, mapping, "second", "Test revoke", revoke=True)
        with db.connect() as c:
            assert len(history(c)) == 4 and gold.assess(c, 90)["eligible"] == 0
        assert not save("expired")
    print(
        "PASS: source comparison, changed/missing/ambiguous source, atomic bulk review, race, history and bulk revoke"
    )


if __name__ == "__main__":
    main()
