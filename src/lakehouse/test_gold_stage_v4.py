from datetime import date, datetime
from uuid import uuid4

from spark_session import (
    create_spark_session,
    finish_spark_session,
)
from spark_integrity_test_v4 import make_frame
from validation_contract_v4 import SCHEMA
from gold_stage_v4 import TABLES, stage_gold

spark = create_spark_session(
    "MedHarmoniQ-Gold-Stage-Test",
    profile="dq",
)
spark.sparkContext.setLogLevel("WARN")

output = "s3a://gold/tests/b5/" + uuid4().hex

try:

    frames = {}

    defaults = {
        "integer": 1,
        "character varying": "SYNTHETIC",
        "double precision": 1.0,
        "date": date(2026, 1, 1),
        "timestamp without time zone": datetime(2026, 1, 1),
    }

    for table in TABLES:

        pk = SCHEMA[table]["primary_key"]
        records = []

        for pid in (1, 2, 3):

            row = {
                name: defaults[spec[0]]
                for name, spec
                in SCHEMA[table]["columns"].items()
                if spec[2] is False
            }

            row["person_id"] = pid
            row[pk] = pid

            if table == "person":
                row["year_of_birth"] = 1960

            records.append(row)

        frames[table] = make_frame(
            spark, table, records
        )

        frames[f"_{table}_lineage"] = (
            spark.createDataFrame(
                [
                    (i, f"source-{i}")
                    for i in (1, 2, 3)
                ],
                f"{pk} int, source_record_id string",
            )
        )

    eligible = spark.createDataFrame(
        [(1,), (3,)],
        "person_id int",
    )

    receipt = stage_gold(
        spark, frames, eligible, output,
    )

    assert receipt["eligible_people"] == 2
    assert receipt["total_gold_rows"] == 8
    assert len(receipt["artifacts"]) == 8
    assert receipt["silver_mutations"] == 0

    for table in TABLES:

        artifact = receipt["artifacts"][table]

        data = spark.read.format("delta").load(
            artifact["path"]
        )

        ids = {
            r.person_id
            for r in data.select("person_id").collect()
        }

        assert ids == {1, 3}, (table, ids)

    print("[PASS] Gold membership across four tables")
    print("[PASS] Four lineage artifacts")
    print("[PASS] Delta content verification")
    print("[PASS] Silver unchanged")
    print("TEST OUTPUT:", output)
    print("GOLD STAGE TEST: SUCCESS")

finally:
    finish_spark_session(spark)
