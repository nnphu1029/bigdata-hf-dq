"""Apply approved proposals to ``cdm.*`` safely, with a before/after ledger and rollback.

Guarantees
* only structured ``FixOp``s run (whitelisted tables/columns, bound parameters, no free SQL);
* every UPDATE is guarded by the value seen when the proposal was made (stale data → refuse);
* a proposal is all-or-nothing (one transaction); every cell is recorded in ``analytics.cdm_correction``
  with old/new value, reviewer, reason and timestamp; deleted rows are stored in full;
* ``rollback_proposal`` restores the old values only if the cells still hold the corrected values.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from .models import PK, FixOp, column_type

REVIEW_LOCK = 482621  # same advisory lock as agent.cdm_stub (serialises DQ runs and reviews)

_LEDGER_DDL = (
    """CREATE TABLE IF NOT EXISTS analytics.cdm_correction (
        correction_id BIGSERIAL PRIMARY KEY,
        run_id VARCHAR(36) NOT NULL,
        group_id VARCHAR(40) NOT NULL,
        rule_id VARCHAR(100),
        table_name VARCHAR(80) NOT NULL,
        record_id BIGINT NOT NULL,
        op VARCHAR(10) NOT NULL CHECK (op IN ('update','delete')),
        column_name VARCHAR(80),
        old_value TEXT,
        new_value TEXT,
        row_before JSONB,
        reviewer TEXT NOT NULL,
        reason TEXT,
        applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        rolled_back_at TIMESTAMPTZ,
        rolled_back_by TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_cdm_correction_group ON analytics.cdm_correction (run_id, group_id)",
    """CREATE OR REPLACE FUNCTION analytics.cdm_correction_guard() RETURNS trigger AS $$
    BEGIN
        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'analytics.cdm_correction là sổ cái chỉ-thêm, không được xóa';
        END IF;
        IF (to_jsonb(NEW) - 'rolled_back_at' - 'rolled_back_by')
           IS DISTINCT FROM (to_jsonb(OLD) - 'rolled_back_at' - 'rolled_back_by') THEN
            RAISE EXCEPTION 'analytics.cdm_correction chỉ cho phép ghi nhận hoàn tác';
        END IF;
        RETURN NEW;
    END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS trg_cdm_correction_guard ON analytics.cdm_correction",
    """CREATE TRIGGER trg_cdm_correction_guard BEFORE UPDATE OR DELETE ON analytics.cdm_correction
       FOR EACH ROW EXECUTE FUNCTION analytics.cdm_correction_guard()""",
)
_PROPOSAL_COLUMNS = (
    "explanation TEXT", "fix_type TEXT", "confidence DOUBLE PRECISION", "risk TEXT", "source TEXT",
    "ops_json TEXT", "affected_rows INTEGER", "applied_status TEXT NOT NULL DEFAULT 'not_applied'",
    "applied_at TIMESTAMPTZ", "applied_rows INTEGER", "apply_error TEXT", "reason TEXT",
)
_LATEST_RUN = """
    SELECT d.run_id FROM analytics.dq_run d
    JOIN analytics.bronze_demo_load l ON (d.summary_json::jsonb ->> 'demo_revision') = (to_jsonb(l) ->> 'revision')
    WHERE d.status = 'COMPLETED' AND d.summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
    ORDER BY d.started_at DESC, d.run_id DESC LIMIT 1"""


class CorrectionError(Exception):
    """Expected, user-presentable failure (stale data, busy lock, nothing to apply)."""


@dataclass
class ApplyResult:
    ok: bool
    message: str
    changed: int = 0       # cells updated + rows deleted
    skipped: int = 0       # cells that already had the corrected value


def ensure_correction_tables(conn) -> None:
    """Idempotent DDL: ledger + extra columns on analytics.cdm_proposal (table may not exist yet)."""
    for stmt in _LEDGER_DDL:
        conn.exec_driver_sql(stmt)
    if conn.exec_driver_sql("SELECT to_regclass('analytics.cdm_proposal') IS NOT NULL").scalar_one():
        for col in _PROPOSAL_COLUMNS:
            conn.exec_driver_sql(f"ALTER TABLE analytics.cdm_proposal ADD COLUMN IF NOT EXISTS {col}")


def _load_proposal(conn, run_id: str, group_id: str) -> dict[str, Any]:
    row = conn.execute(text("""
        SELECT p.status, p.applied_status, p.ops_json, p.confidence, g.rule_id
        FROM analytics.cdm_proposal p JOIN analytics.issue_group g USING (run_id, group_id)
        WHERE p.run_id = :r AND p.group_id = :g FOR UPDATE OF p"""), {"r": run_id, "g": group_id}).mappings().first()
    if row is None:
        raise CorrectionError("Không tìm thấy đề xuất.")
    return dict(row)


def _lock(conn) -> None:
    if not conn.exec_driver_sql("SELECT pg_try_advisory_xact_lock(%s)", (REVIEW_LOCK,)).scalar_one():
        raise CorrectionError("Đang có tiến trình kiểm tra/duyệt khác chạy trên CSDL. Thử lại sau ít giây.")


def _apply_op(conn, op: FixOp) -> str:
    """Return 'changed' | 'skipped'. Raise CorrectionError when the row no longer matches the proposal."""
    table, pk = op.table, PK[op.table]
    if op.kind == "delete":
        row = conn.execute(text(f"SELECT to_jsonb(t) AS r FROM cdm.{table} t WHERE {pk} = :id"), {"id": op.record_id}).scalar()
        if row is None:
            return "skipped"
        if op.new is not None and not conn.execute(text(f"SELECT 1 FROM cdm.{table} WHERE {pk} = :k"), {"k": int(op.new)}).first():
            raise CorrectionError(f"Bản ghi giữ lại #{op.new} không còn tồn tại; không xóa #{op.record_id}.")
        conn.execute(text(f"DELETE FROM cdm.{table} WHERE {pk} = :id"), {"id": op.record_id})
        op_row = row
        return "changed:" + json.dumps(op_row, default=str)
    typ = column_type(table, op.column or "")
    res = conn.execute(text(
        f"UPDATE cdm.{table} SET {op.column} = CAST(:new AS {typ}) "
        f"WHERE {pk} = :id AND {op.column} IS NOT DISTINCT FROM CAST(:old AS {typ})"),
        {"id": op.record_id, "old": op.old, "new": op.new})
    if res.rowcount == 1:
        return "changed"
    cur = conn.execute(text(f"SELECT {op.column}::text FROM cdm.{table} WHERE {pk} = :id"), {"id": op.record_id}).first()
    if cur is None:
        raise CorrectionError(f"Bản ghi {table}#{op.record_id} không còn tồn tại.")
    if cur[0] == op.new or (op.new is not None and conn.execute(text(
            f"SELECT {op.column} IS NOT DISTINCT FROM CAST(:new AS {typ}) FROM cdm.{table} WHERE {pk} = :id"),
            {"id": op.record_id, "new": op.new}).scalar()):
        return "skipped"
    raise CorrectionError(
        f"{table}#{op.record_id}.{op.column} đã thay đổi từ lúc agent đề xuất (hiện: {cur[0]!r}, đề xuất dựa trên: {op.old!r}). "
        "Hãy chạy lại kiểm tra để lấy đề xuất mới.")


def apply_proposal(engine, run_id: str, group_id: str, reviewer: str, reason: str | None = None) -> ApplyResult:
    """Approve + execute one proposal atomically. Never raises for expected problems; see ``ApplyResult``."""
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise ValueError("Cần tên người duyệt.")
    try:
        with engine.begin() as conn:
            ensure_correction_tables(conn)
            _lock(conn)
            prop = _load_proposal(conn, run_id, group_id)
            if prop["status"] != "pending":
                raise CorrectionError("Đề xuất này đã được xử lý.")
            if conn.execute(text(f"SELECT run_id FROM ({_LATEST_RUN}) r WHERE r.run_id = :r"), {"r": run_id}).first() is None:
                raise CorrectionError("Đề xuất thuộc lần kiểm tra cũ; hãy chạy lại kiểm tra rồi duyệt đề xuất mới.")
            ops = [FixOp.from_dict(o) for o in json.loads(prop["ops_json"] or "[]")]
            if not ops:
                raise CorrectionError("Đề xuất này không có thao tác sửa tự động; chỉ có thể Từ chối hoặc xử lý thủ công ở nguồn.")
            changed = skipped = 0
            for op in ops:
                outcome = _apply_op(conn, op)
                if outcome == "skipped":
                    skipped += 1
                    continue
                changed += 1
                row_before = outcome.split(":", 1)[1] if outcome.startswith("changed:") else None
                conn.execute(text("""
                    INSERT INTO analytics.cdm_correction
                      (run_id, group_id, rule_id, table_name, record_id, op, column_name, old_value, new_value, row_before, reviewer, reason)
                    VALUES (:run, :grp, :rule, :tbl, :rid, :op, :col, :old, :new, CAST(:rb AS jsonb), :rev, :reason)"""),
                    {"run": run_id, "grp": group_id, "rule": prop["rule_id"], "tbl": op.table, "rid": op.record_id, "op": op.kind,
                     "col": op.column, "old": op.old, "new": op.new if op.kind == "update" else None, "rb": row_before,
                     "rev": reviewer, "reason": reason})
            conn.execute(text("""
                UPDATE analytics.cdm_proposal
                SET status = 'approved', reviewer = :rev, reviewed_at = NOW(), reason = :reason,
                    applied_status = 'applied', applied_at = NOW(), applied_rows = :n, apply_error = NULL
                WHERE run_id = :r AND group_id = :g"""), {"rev": reviewer, "reason": reason, "n": changed, "r": run_id, "g": group_id})
        return ApplyResult(True, f"Đã áp dụng {changed} thay đổi" + (f" ({skipped} đã đúng sẵn)" if skipped else "") + ".", changed, skipped)
    except CorrectionError as exc:
        _record_failure(engine, run_id, group_id, str(exc))
        return ApplyResult(False, str(exc))


def _record_failure(engine, run_id: str, group_id: str, message: str) -> None:
    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE analytics.cdm_proposal SET applied_status = 'failed', apply_error = :m "
                              "WHERE run_id = :r AND group_id = :g AND status = 'pending'"), {"m": message[:500], "r": run_id, "g": group_id})
    except Exception:  # best effort: the user already gets the message
        pass


def rollback_proposal(engine, run_id: str, group_id: str, reviewer: str) -> ApplyResult:
    """Undo an applied proposal from the ledger. Refuses if any cell was changed again afterwards."""
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise ValueError("Cần tên người thực hiện hoàn tác.")
    try:
        with engine.begin() as conn:
            _lock(conn)
            prop = _load_proposal(conn, run_id, group_id)
            if prop["applied_status"] != "applied":
                raise CorrectionError("Đề xuất này chưa được áp dụng hoặc đã hoàn tác.")
            entries = conn.execute(text("""
                SELECT correction_id, table_name, record_id, op, column_name, old_value, new_value, row_before
                FROM analytics.cdm_correction
                WHERE run_id = :r AND group_id = :g AND rolled_back_at IS NULL ORDER BY correction_id DESC"""),
                {"r": run_id, "g": group_id}).mappings().all()
            for e in entries:
                table, pk = e["table_name"], PK[e["table_name"]]
                if e["op"] == "delete":
                    if conn.execute(text(f"SELECT 1 FROM cdm.{table} WHERE {pk} = :id"), {"id": e["record_id"]}).first():
                        raise CorrectionError(f"Không thể khôi phục {table}#{e['record_id']}: ID đã tồn tại lại.")
                    conn.execute(text(f"INSERT INTO cdm.{table} SELECT * FROM jsonb_populate_record(NULL::cdm.{table}, CAST(:row AS jsonb))"),
                                 {"row": json.dumps(e["row_before"]) if not isinstance(e["row_before"], str) else e["row_before"]})
                else:
                    typ = column_type(table, e["column_name"])
                    res = conn.execute(text(
                        f"UPDATE cdm.{table} SET {e['column_name']} = CAST(:old AS {typ}) "
                        f"WHERE {pk} = :id AND {e['column_name']} IS NOT DISTINCT FROM CAST(:new AS {typ})"),
                        {"id": e["record_id"], "old": e["old_value"], "new": e["new_value"]})
                    if res.rowcount != 1:
                        raise CorrectionError(f"Không thể hoàn tác {table}#{e['record_id']}.{e['column_name']}: giá trị đã bị sửa lại sau đó.")
                conn.execute(text("UPDATE analytics.cdm_correction SET rolled_back_at = NOW(), rolled_back_by = :who WHERE correction_id = :id"),
                             {"who": reviewer, "id": e["correction_id"]})
            conn.execute(text("""
                UPDATE analytics.cdm_proposal SET status = 'pending', reviewer = NULL, reviewed_at = NULL,
                    applied_status = 'rolled_back', applied_rows = NULL, apply_error = NULL
                WHERE run_id = :r AND group_id = :g"""), {"r": run_id, "g": group_id})
        return ApplyResult(True, f"Đã hoàn tác {len(entries)} thay đổi.", len(entries))
    except CorrectionError as exc:
        return ApplyResult(False, str(exc))
