"""Durable hospital submissions, isolated OMOP processing and shared Gold."""
from __future__ import annotations

import argparse
import json
import logging
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import MetaData, Table, text
from sqlalchemy.exc import SQLAlchemyError

from agent.cdm_stub import REVIEW_LOCK, run_demo_check
from agent.harmonizer.models import MappingSpec
from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from agent.harmonizer.sql_compiler import dry_run_preview
from .bronze_etl import normalize_from_mapping
from .db import SOURCE_ROOT, execute_sql_file, get_engine
from .gold import assess, lock_demo_source, pending_edits, blockers
from .verification import eligible_sql, has_history
from .pipeline import run_pipeline
from .schema_spec import SCHEMA_SPEC
from .source_loader import RAW_BRONZE_TABLE, RAW_BRONZE_SCHEMA, load_single_source_dataframe, read_uploaded_file

HOSPITALS = ("A", "B", "C")
LOGGER = logging.getLogger(__name__)


def initialize(engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(482633)")
        conn.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS registry")
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS registry.batch (
                batch_id varchar(36) PRIMARY KEY,
                hospital text NOT NULL CHECK (hospital IN ('A','B','C')),
                filename text NOT NULL,
                file_bytes bytea NOT NULL,
                state text NOT NULL CHECK (state IN (
                    'queued','mapping','dq_queued','review','released','failed_prepare','failed_dq')),
                mapping_json text,
                reviewer text,
                run_id varchar(36),
                bronze_rows bigint,
                error text,
                submitted_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        if not conn.exec_driver_sql("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'registry' AND table_name = 'batch' AND column_name = 'bronze_rows'
            )
        """).scalar_one():
            conn.exec_driver_sql("ALTER TABLE registry.batch ADD COLUMN bronze_rows bigint")
        conn.exec_driver_sql("""
            CREATE INDEX IF NOT EXISTS registry_batch_queue
            ON registry.batch (state, submitted_at, batch_id)
        """)


        conn.exec_driver_sql("""CREATE TABLE IF NOT EXISTS registry.checkpoint (
            batch_id varchar(36) REFERENCES registry.batch(batch_id), run_id varchar(36),
            checked_at timestamptz DEFAULT now(), eligible integer, total integer,
            PRIMARY KEY(batch_id,run_id))""")


        from .synthetic_reference import install
        install(conn)


def checkpoints(engine,batch_id):
    with engine.connect() as c:
        return [dict(row) for row in c.execute(text("""SELECT run_id, checked_at, eligible,total
        FROM registry.checkpoint WHERE batch_id=:id ORDER BY checked_at"""),{"id":batch_id}).mappings()]


def submit(engine, hospital: str, filename: str, payload: bytes) -> str:
    if hospital not in HOSPITALS or Path(filename).suffix.lower() not in {".csv", ".jsonl", ".ndjson"}:
        raise ValueError("Chọn bệnh viện và file CSV hoặc JSONL.")
    if not payload:
        raise ValueError("File nguồn trống.")
    batch_id = str(uuid4())
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO registry.batch (batch_id, hospital, filename, file_bytes, state)
            VALUES (:batch_id, :hospital, :filename, :payload, 'queued')
        """), dict(batch_id=batch_id, hospital=hospital, filename=Path(filename).name, payload=payload))
    return batch_id


def list_batches(engine, hospital: str | None = None) -> list[dict]:
    with engine.connect() as conn:
        batches = [dict(row) for row in conn.execute(text("""
            SELECT batch_id, hospital, filename, origin, state, mapping_json, run_id, bronze_rows, error, submitted_at
            FROM registry.batch WHERE CAST(:hospital AS text) IS NULL OR hospital = :hospital
            ORDER BY submitted_at DESC, batch_id DESC
        """), {"hospital": hospital}).mappings()]
    for batch in batches:
        if batch["bronze_rows"] is None and batch["mapping_json"] is not None:
            _backfill_bronze_rows(engine, batch)
    return batches


def _database(batch_id: str) -> str:
    return f"hf_batch_{UUID(batch_id).hex}"


@contextmanager
def batch_engine(batch_id: str):
    engine = get_engine(_database(batch_id))
    try:
        yield engine
    finally:
        engine.dispose()


def _backfill_bronze_rows(engine, batch: dict) -> None:
    """Recover the count for submissions made before the central column existed."""
    try:
        with batch_engine(batch["batch_id"]) as isolated, isolated.connect() as conn:
            count = conn.exec_driver_sql("""
                SELECT row_count FROM analytics.source_upload
                ORDER BY uploaded_at DESC, upload_id DESC LIMIT 1
            """).scalar_one_or_none()
    except SQLAlchemyError:
        LOGGER.warning("Could not read Bronze count for batch %s", batch["batch_id"])
        return
    if count is not None:
        with engine.begin() as conn:
            conn.execute(text("""
                UPDATE registry.batch SET bronze_rows = :count WHERE batch_id IN (
                    SELECT batch_id FROM registry.batch WHERE batch_id = :id AND bronze_rows IS NULL
                    FOR UPDATE SKIP LOCKED
                )
            """), {"count": count, "id": batch["batch_id"]})
        batch["bronze_rows"] = count


def _prepare(batch) -> tuple[MappingSpec, int]:
    data = read_uploaded_file(bytes(batch["file_bytes"]), batch["filename"])
    if data.empty:
        raise ValueError("File không có dòng dữ liệu.")
    admin = get_engine("postgres")
    db_name = _database(batch["batch_id"])
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :db"), {"db": db_name}).scalar()
            if not exists:
                conn.exec_driver_sql(f"CREATE DATABASE {db_name}")
    finally:
        admin.dispose()
    with batch_engine(batch["batch_id"]) as engine:
        execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")
        upload = load_single_source_dataframe(data, batch["filename"], engine=engine)
        profile = profile_bronze_table(engine, source_name=batch["filename"])
        spec = create_orchestrator_from_env().propose_mapping(profile, mode="heuristic")
        return spec, upload["row_count"]


def _process_check(conn, batch) -> None:
    with batch_engine(batch["batch_id"]) as engine:
        outcome = run_demo_check(engine, run_pipeline, report=LOGGER.info)
    if outcome is None:
        raise RuntimeError("Lô đang được kiểm tra. Hãy thử lại.")
    with batch_engine(batch["batch_id"]) as engine, engine.connect() as source:
        gate = assess(source, None)  # Snapshot counts only, before a reviewer chooses a threshold.
        if gate and gate["run_id"] == outcome[0]["run_id"]:
            conn.execute(text("""INSERT INTO registry.checkpoint(batch_id,run_id,eligible,total)
                VALUES(:id,:run_id,:eligible,:total) ON CONFLICT DO NOTHING"""),{**gate,"id":batch["batch_id"]})
    conn.execute(text("""
        UPDATE registry.batch SET state = 'review', run_id = :run, error = NULL
        WHERE batch_id = :id
    """), {"id": batch["batch_id"], "run": outcome[0]["run_id"]})


def process_next(engine) -> bool:
    """Claim one durable job. PostgreSQL releases the claim if a worker exits."""
    with engine.begin() as conn:
        batch = conn.execute(text("""
            SELECT batch_id, state, filename FROM registry.batch
            WHERE state IN ('queued', 'dq_queued') ORDER BY submitted_at, batch_id
            LIMIT 1 FOR UPDATE SKIP LOCKED
        """)).mappings().first()
        if batch is None:
            return False
        try:
            with conn.begin_nested():
                if batch["state"] == "dq_queued":
                    _process_check(conn, batch)
                else:
                    payload = conn.execute(text("""
                        SELECT file_bytes FROM registry.batch WHERE batch_id = :id
                    """), {"id": batch["batch_id"]}).scalar_one()
                    spec, count = _prepare({**batch, "file_bytes": payload})
                    conn.execute(text("""
                        UPDATE registry.batch
                        SET state = 'mapping', mapping_json = :mapping, bronze_rows = :count, error = NULL
                        WHERE batch_id = :id
                    """), {"id": batch["batch_id"], "mapping": spec.model_dump_json(), "count": count})
        except Exception:
            # Driver errors can include patient rows, so keep them out of shared status and logs.
            LOGGER.warning("Batch %s failed during %s", batch["batch_id"], batch["state"])
            conn.execute(text("""
                UPDATE registry.batch SET state = :state, error = :error WHERE batch_id = :id
            """), {"id": batch["batch_id"],
                   "state": "failed_prepare" if batch["state"] == "queued" else "failed_dq",
                   "error": "Xử lý thất bại. Kiểm tra file nguồn hoặc kết nối rồi thử lại."})
        return True


def approve_mapping(engine, batch_id: str, spec: MappingSpec, reviewer: str) -> None:
    if not reviewer.strip():
        raise ValueError("Cần tên người duyệt ánh xạ.")
    if spec.source_table != f"{RAW_BRONZE_SCHEMA}.{RAW_BRONZE_TABLE}":
        raise ValueError("Ánh xạ phải sử dụng dữ liệu Bronze của lô.")
    with engine.begin() as conn:
        state = conn.execute(text("""
            SELECT state FROM registry.batch WHERE batch_id = :id FOR UPDATE
        """), {"id": batch_id}).scalar_one()
        if state != "mapping":
            raise ValueError("Lô không ở trạng thái chờ duyệt ánh xạ.")
        with batch_engine(batch_id) as isolated:
            dry_run_preview(isolated, spec)
            normalize_from_mapping(spec, isolated, reviewer=reviewer.strip())
        conn.execute(text("""
            UPDATE registry.batch SET state = 'dq_queued', mapping_json = :mapping, reviewer = :reviewer
            WHERE batch_id = :id
        """), {"id": batch_id, "mapping": spec.model_dump_json(), "reviewer": reviewer.strip()})


def requeue(engine, batch_id: str, *, expected_run=None) -> None:
    with engine.begin() as conn:
        updated = conn.execute(text("""
            UPDATE registry.batch
            SET state = CASE WHEN state = 'failed_prepare' THEN 'queued' ELSE 'dq_queued' END,
                error = NULL
            WHERE batch_id = :id AND state IN ('failed_prepare', 'failed_dq', 'review')
              AND (CAST(:expected AS text) IS NULL OR run_id=:expected)
        """), {"id": batch_id, "expected":expected_run})
        if updated.rowcount != 1:
            raise ValueError("Lô không thể chạy lại ở trạng thái hiện tại.")


@contextmanager
def review_current_batch(engine, batch_id: str, run_id: str):
    """Keep a rendered review action from racing a recheck or Gold release."""
    with engine.begin() as conn:
        current = conn.execute(text("""
            SELECT state, run_id FROM registry.batch WHERE batch_id = :id FOR UPDATE
        """), {"id": batch_id}).one()
        if (current.state, current.run_id) != ("review", run_id):
            raise ValueError("Trạng thái lô đã thay đổi. Hãy cập nhật danh sách.")
        yield


def _create_gold(dest) -> None:
    dest.exec_driver_sql("SELECT pg_advisory_xact_lock(482634)")
    dest.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS registry_gold")
    dest.exec_driver_sql("""
        CREATE TABLE IF NOT EXISTS registry_gold.release (
            batch_id varchar(36) PRIMARY KEY REFERENCES registry.batch (batch_id),
            run_id varchar(36) NOT NULL,
            hospital text NOT NULL,
            threshold integer NOT NULL,
            person_count integer NOT NULL,
            released_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    dest.exec_driver_sql("""ALTER TABLE registry_gold.release
        ADD COLUMN IF NOT EXISTS released_by text,
        ADD COLUMN IF NOT EXISTS total_count integer,
        ADD COLUMN IF NOT EXISTS review_revision integer,
        ADD COLUMN IF NOT EXISTS remaining jsonb""")
    for table, definition in SCHEMA_SPEC.items():
        pk = definition["primary_key"]
        fields = []
        for name, (kind, length, nullable) in definition["columns"].items():
            if name == pk:
                kind = "bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
            elif name == "person_id":
                kind = "bigint REFERENCES registry_gold.omop_person (person_id)"
            elif length:
                kind = f"{kind}({length})"
            fields.append(f"{name} {kind}{' NOT NULL' if not nullable and name != pk else ''}")
        dest.exec_driver_sql(f"""
            CREATE TABLE IF NOT EXISTS registry_gold.omop_{table} (
                batch_id varchar(36) NOT NULL REFERENCES registry_gold.release (batch_id),
                hospital text NOT NULL, source_row_id integer NOT NULL,
                {", ".join(fields)}, UNIQUE (batch_id, source_row_id)
            )
        """)


def _copy_gold(source, dest, batch, gate) -> None:
    members = eligible_sql(has_history(source))
    people: dict[int, int] = {}
    for table, definition in SCHEMA_SPEC.items():
        pk = definition["primary_key"]
        fields = [name for name in definition["columns"] if name != pk]
        names = ", ".join(["batch_id", "hospital", "source_row_id", *fields])
        values = ", ".join(f":{name}" for name in ["batch_id", "hospital", "source_row_id", *fields])
        query = text(f"INSERT INTO registry_gold.omop_{table} ({names}) VALUES ({values})")
        if table == "person":
            target = Table("omop_person", MetaData(), schema="registry_gold", autoload_with=dest)
            insert_people = target.insert().returning(target.c.source_row_id, target.c.person_id)
        rows = source.execute(text(f"""
            SELECT source.* FROM cdm.{table} source
            JOIN ({members}) AS eligible USING (person_id)
        """).execution_options(yield_per=1000), {"run_id": gate["run_id"]}).mappings()
        for page in rows.partitions(1000):
            entries = []
            for row in page:
                entry = {name: row[name] for name in fields}
                if table != "person":
                    entry["person_id"] = people[row["person_id"]]
                entries.append({**entry, "source_row_id": row[pk],
                                "batch_id": batch["batch_id"], "hospital": batch["hospital"]})
            if table == "person":
                inserted = dest.execute(insert_people, entries)
                people.update(dict(inserted.tuples().all()))
            else:
                dest.execute(query, entries)

    if len(people) != gate["eligible"]:
        raise ValueError("Số hồ sơ đã sao chép khác kết quả xét duyệt. Hủy phát hành.")


def release(engine, batch_id: str, threshold: int, *, reviewer="", confirmed=False, expected_run=None, expected_count=None, expected_revision=None) -> int:
    if type(threshold) is not int or not 1 <= threshold <= 100:
        raise ValueError("Ngưỡng Gold phải là số nguyên từ 1 đến 100%.")
    with engine.begin() as dest:
        batch = dest.execute(text("""
            SELECT batch_id, hospital, state, run_id FROM registry.batch WHERE batch_id = :id FOR UPDATE
        """), {"id": batch_id}).mappings().one()
        if batch["state"] == "released":
            return dest.execute(text("""
                SELECT person_count FROM registry_gold.release WHERE batch_id = :id
            """), {"id": batch_id}).scalar_one()
        if not isinstance(reviewer,str) or not reviewer.strip() or confirmed is not True:
            raise ValueError("Nhập người phát hành và xác nhận bảng tổng kết.")
        if None in (expected_run,expected_count,expected_revision):
            raise ValueError("Thiếu thông tin lần kiểm định. Cập nhật lại trang.")
        if batch["state"] != "review":
            raise ValueError("Chỉ phát hành lô đã kiểm tra.")
        with batch_engine(batch_id) as isolated, isolated.begin() as source:
            source.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": REVIEW_LOCK})
            lock_demo_source(source)
            gate = assess(source, threshold)
            if not gate or gate["published"] or not gate["passed"] or gate["run_id"] != batch["run_id"]:
                raise ValueError("Chưa đủ điều kiện Gold. Hãy kiểm tra hoặc chạy lại DQ.")
            if ((expected_revision is not None and expected_revision != gate["review_revision"]) or
                    (expected_run is not None and expected_run != gate["run_id"]) or
                    (expected_count is not None and expected_count != gate["eligible"])):
                raise ValueError("Dữ liệu đã thay đổi. Hãy kiểm tra lại số hồ sơ trước khi phát hành.")
            if pending_edits(source,gate["run_id"]):
                raise ValueError("Còn đề xuất có phương án sửa chưa được duyệt hoặc từ chối.")
            details = json.dumps(blockers(source,gate["run_id"]))
            _create_gold(dest)
            dest.execute(text("""
                INSERT INTO registry_gold.release (batch_id, run_id, hospital, threshold, person_count,released_by,total_count,review_revision,remaining)
                VALUES (:batch_id, :run_id, :hospital, :threshold, :person_count,:who,:total,:rev,CAST(:details AS jsonb))
            """), {**batch, "threshold": threshold, "person_count": gate["eligible"],"who":reviewer.strip(),"total":gate["total"],"rev":expected_revision,"details":details})
            _copy_gold(source, dest, batch, gate)
            dest.execute(text("UPDATE registry.batch SET state = 'released' WHERE batch_id = :id"),
                         {"id": batch_id})
            dest.commit()
            return gate["eligible"]


def list_releases(engine) -> list[dict]:
    with engine.connect() as conn:
        if conn.exec_driver_sql("SELECT to_regclass('registry_gold.release')").scalar_one() is None:
            return []
        return [dict(row) for row in conn.exec_driver_sql("""
            SELECT batch_id, hospital, run_id, threshold, person_count, released_at,
              to_jsonb(r)->>'released_by' released_by, (to_jsonb(r)->>'total_count')::integer total_count,
              to_jsonb(r)->'remaining' remaining, to_jsonb(r)->>'review_revision' review_revision
            FROM registry_gold.release r ORDER BY released_at DESC
        """).mappings()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Process at most one queued job.")
    mode.add_argument("--list", action="store_true", help="Show Bronze row counts by hospital and batch.")
    parser.add_argument("--hospital", choices=HOSPITALS, help="Filter --list to one hospital.")
    args = parser.parse_args()
    if args.hospital and not args.list:
        parser.error("--hospital requires --list")
    logging.basicConfig(level=logging.INFO)
    engine = get_engine()
    initialize(engine)
    try:
        if args.list:
            print("hospital\tbatch_id\tbronze_rows\tstate\tfilename")
            for batch in list_batches(engine, args.hospital):
                count = batch["bronze_rows"]
                print(batch["hospital"], batch["batch_id"], count if count is not None else "-",
                      batch["state"], repr(batch["filename"]), sep="\t")
            return
        if args.once:
            process_next(engine)
            return
        while True:
            if not process_next(engine):
                time.sleep(2)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
