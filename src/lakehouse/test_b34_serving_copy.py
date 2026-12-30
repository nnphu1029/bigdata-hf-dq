import json
from datetime import datetime
from dq_serving_writer_v4 import DriverStreamingWriter
from spark_session import create_spark_session, finish_spark_session

def check(value, label):
    if not value:
        raise RuntimeError(label)
    print("PASS:", label)

with open("/execution-plan.json", encoding="utf-8") as f:
    config = json.load(f)["jdbc"]

spark = create_spark_session("B34-COPY-regression", profile="export")
spark.sparkContext.setLogLevel("WARN")
writer = None

try:
    writer = DriverStreamingWriter(spark, config, batch_size=2)
    writer.execute("SET LOCAL TIME ZONE 'UTC'")

    columns = ("item_id", "label", "value", "flag", "stamp", "evidence_json")
    kinds = ("BIGINT", "VARCHAR", "DOUBLE", "BOOLEAN", "TIMESTAMP", "VARCHAR")

    schema = ("dq_run_id TEXT NOT NULL, item_id BIGINT PRIMARY KEY, "
              "label TEXT, value DOUBLE PRECISION, flag BOOLEAN, "
              "stamp TIMESTAMP, evidence_json JSONB NOT NULL")

    for name in ("b34_old", "b34_copy"):
        writer.execute(f"CREATE TEMP TABLE {name} ({schema})")
    writer.commit()

    stamp = datetime(2026, 12, 30, 1, 2, 3, 456789)
    fixtures = [
        (1, None, None, None, None, "{}"),
        (2, "", -2.5, False, stamp, '{"empty":""}'),
        (3, '\\N', 0.125, True, stamp, '{"id":3}'),
        (4, 'Tiếng Việt, "DQ"\r\nline\\tail', 1.0, True, stamp,
         json.dumps({"text": "Suy tim\nTiếng Việt"}, ensure_ascii=False)),
        (5, "é" * 530000, 2.0, False, stamp, '{"large":true}'),
        (6, '\\.', -0.125, True, stamp, '{"end":true}'),
    ]

    df = spark.createDataFrame(
        fixtures,
        "item_id long, label string, value double, flag boolean, "
        "stamp timestamp, evidence_json string"
    ).repartition(2)

    run_id = "b34-test"

    for row in df.collect():
        writer.insert_one(
            "INSERT INTO pg_temp.b34_old VALUES "
            "(?, ?, ?, ?, ?, ?, CAST(? AS JSONB))",
            (run_id, *row), ("VARCHAR", *kinds)
        )

    original = writer._copy_rows

    def temporary_copy(sql, rows, types, run):
        if not sql.startswith("COPY dq_serving.findings ("):
            raise RuntimeError("Unexpected COPY target")
        return original(
            sql.replace("dq_serving.findings", "pg_temp.b34_copy"),
            rows, types, run
        )

    writer._copy_rows = temporary_copy

    check(
        writer.write(df, "findings", columns, kinds, run_id) == len(fixtures),
        "COPY physical row count"
    )

    for a, b in (("b34_old", "b34_copy"), ("b34_copy", "b34_old")):
        check(
            int(writer.scalar(
                f"SELECT COUNT(*) FROM "
                f"(SELECT * FROM pg_temp.{a} EXCEPT ALL "
                f"SELECT * FROM pg_temp.{b}) AS diff"
            )) == 0,
            f"exact JDBC/COPY equivalence {a}"
        )

    check(
        writer.write(df.limit(0), "findings", columns, kinds, run_id) == 0,
        "empty COPY"
    )

    writer.commit()

    try:
        writer.write(df.limit(1), "findings", columns, kinds, run_id)
    except Exception:
        writer.rollback()
    else:
        raise RuntimeError("Duplicate key accepted")

    check(
        int(writer.scalar("SELECT COUNT(*) FROM pg_temp.b34_copy")) == len(fixtures),
        "duplicate COPY rolled back"
    )
    writer.rollback()

    def broken():
        yield (7, "a", 1.0, True, stamp, "{}")
        yield (8, "b", 2.0, False, stamp, "{}")
        raise RuntimeError("injected failure")

    try:
        temporary_copy(
            "COPY dq_serving.findings (" +
            ", ".join(("dq_run_id", *columns)) +
            ") FROM STDIN WITH (FORMAT CSV, ENCODING 'UTF8')",
            broken(), kinds, run_id
        )
    except RuntimeError as exc:
        check(str(exc) == "injected failure", "stream error propagated")
        writer.rollback()
    else:
        raise RuntimeError("Stream failure not rejected")

    check(
        int(writer.scalar("SELECT COUNT(*) FROM pg_temp.b34_copy")) == len(fixtures),
        "partial COPY rolled back"
    )

    print("PASS: B3.4 JDBC REGRESSION")
finally:
    if writer is not None:
        writer.rollback()
        writer.close()
    finish_spark_session(spark)
