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
from sqlalchemy.exc import SQLAlchemyError

from .models import PK, FixOp, column_type, validate_proposal_ops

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
    """CREATE TABLE IF NOT EXISTS analytics.cdm_correction_issue (
         correction_id BIGINT NOT NULL REFERENCES analytics.cdm_correction(correction_id),
         run_id VARCHAR(36) NOT NULL,
         issue_id VARCHAR(40) NOT NULL,
         PRIMARY KEY (correction_id, run_id, issue_id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_cdm_correction_issue_ref ON analytics.cdm_correction_issue (run_id, issue_id)",
    """CREATE OR REPLACE VIEW analytics.cdm_correction_issue_current AS
       SELECT ci.run_id, ci.issue_id, c.correction_id, c.group_id, c.table_name,
              c.record_id, c.column_name, c.op, c.old_value, c.new_value,
              c.applied_at, c.reviewer
       FROM analytics.cdm_correction_issue ci
       JOIN analytics.cdm_correction c USING (correction_id)
       WHERE c.rolled_back_at IS NULL""",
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
        # Existing databases were created with pending/approved/rejected only.
        # Add an explicit, non-misleading status for manual risk acceptance.
        needs_migration = conn.exec_driver_sql("""
            SELECT EXISTS (
              SELECT 1 FROM pg_constraint
              WHERE conrelid = 'analytics.cdm_proposal'::regclass
                AND conname = 'cdm_proposal_status_check'
                AND pg_get_constraintdef(oid) NOT ILIKE '%accepted_risk%'
            )
        """).scalar_one()
        if needs_migration:
            conn.exec_driver_sql(
                "ALTER TABLE analytics.cdm_proposal DROP CONSTRAINT cdm_proposal_status_check")
            conn.exec_driver_sql(
                "ALTER TABLE analytics.cdm_proposal ADD CONSTRAINT cdm_proposal_status_check "
                "CHECK (status IN ('pending','approved','rejected','accepted_risk'))")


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
        # Reviewer saw TWO exact database snapshots. Pin both with row locks
        # and refuse if either one changed since proposal generation.
        op.validate()
        keeper_id = int(op.new)
        actual = {int(r["_id"]): r["snapshot"] for r in conn.execute(
            text(f"SELECT {pk} AS _id, to_jsonb(t) AS snapshot FROM cdm.{table} t "
                 f"WHERE {pk} = ANY(:ids) ORDER BY {pk} FOR UPDATE"),
            {"ids": [op.record_id, keeper_id]}).mappings()}
        if op.record_id not in actual or keeper_id not in actual:
            raise CorrectionError("Bản ghi trùng hoặc bản ghi giữ lại đã mất; cần chạy lại DQ.")
        if actual[op.record_id] != op.expected_row or actual[keeper_id] != op.keeper_row:
            raise CorrectionError("Bản ghi nghi trùng đã thay đổi; không xóa. Hãy chạy lại kiểm tra.")
        result = conn.execute(
            text(f"DELETE FROM cdm.{table} t WHERE {pk} = :id "
                 "AND to_jsonb(t) IS NOT DISTINCT FROM CAST(:snapshot AS jsonb)"),
            {"id": op.record_id, "snapshot": json.dumps(op.expected_row, ensure_ascii=False, default=str)})
        if result.rowcount != 1:
            raise CorrectionError("Bản ghi đã thay đổi trước khi xóa; cần chạy lại kiểm tra.")
        return "changed:" + json.dumps(actual[op.record_id], ensure_ascii=False, default=str)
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
            validate_proposal_ops(ops)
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
                correction_id = conn.execute(text("""
                    INSERT INTO analytics.cdm_correction
                      (run_id, group_id, rule_id, table_name, record_id, op, column_name, old_value, new_value, row_before, reviewer, reason)
                    VALUES (:run, :grp, :rule, :tbl, :rid, :op, :col, :old, :new, CAST(:rb AS jsonb), :rev, :reason)
                    RETURNING correction_id"""),
                    {"run": run_id, "grp": group_id, "rule": prop["rule_id"], "tbl": op.table, "rid": op.record_id, "op": op.kind,
                     "col": op.column, "old": op.old, "new": op.new if op.kind == "update" else None, "rb": row_before,
                     "rev": reviewer, "reason": reason}).scalar_one()
                # Source issue ids are not necessarily one-to-one with a proposal group.
                # Link only findings for the row actually changed; never report a
                # whole group resolved just because one operation succeeded.
                conn.execute(text("""
                    INSERT INTO analytics.cdm_correction_issue(correction_id, run_id, issue_id)
                    SELECT :cid, d.run_id, d.issue_id FROM analytics.issue_detail d
                    JOIN analytics.issue_group g ON g.run_id = d.run_id
                      AND ROW(d.engine,d.category,d.issue_type,d.rule_id,d.severity,d.table_name)
                      IS NOT DISTINCT FROM
                          ROW(g.engine,g.category,g.issue_type,g.rule_id,g.severity,g.table_name)
                    WHERE g.run_id = :r AND g.group_id = :g AND d.record_id ~ '^[0-9]+$'
                      AND CAST(d.record_id AS BIGINT) = :rid
                    ON CONFLICT DO NOTHING
                """), {"cid": correction_id, "r": run_id, "g": group_id, "rid": op.record_id})
            if changed == 0:
                raise CorrectionError("Không có thay đổi nào được thực hiện; hãy chạy lại kiểm định để cập nhật lỗi.")
            issue_total = conn.execute(text("""
                SELECT issue_count FROM analytics.issue_group WHERE run_id = :r AND group_id = :g
            """), {"r": run_id, "g": group_id}).scalar_one()
            affected_issues = conn.execute(text("""
                SELECT COUNT(DISTINCT issue_id) FROM analytics.cdm_correction_issue
                WHERE run_id = :r AND correction_id IN (
                  SELECT correction_id FROM analytics.cdm_correction
                  WHERE run_id = :r AND group_id = :g AND rolled_back_at IS NULL)
            """), {"r": run_id, "g": group_id}).scalar_one()
            applied_status = (
                "not_applied" if changed == 0 else
                "applied_partial" if affected_issues < issue_total else
                "applied"
            )
            conn.execute(text("""
                UPDATE analytics.cdm_proposal
                SET status = 'approved', reviewer = :rev, reviewed_at = NOW(), reason = :reason,
                    applied_status = :applied_status, applied_at = CASE WHEN :n > 0 THEN NOW() ELSE NULL END,
                    applied_rows = :n, apply_error = NULL
                WHERE run_id = :r AND group_id = :g"""), {"rev": reviewer, "reason": reason, "n": changed, "applied_status": applied_status, "r": run_id, "g": group_id})
        return ApplyResult(True, f"Đã áp dụng {changed} thay đổi" + (f" ({skipped} đã đúng sẵn)" if skipped else "") + ".", changed, skipped)
    except (CorrectionError, ValueError, TypeError, KeyError, SQLAlchemyError) as exc:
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
            if prop["applied_status"] not in {"applied", "applied_partial"}:
                raise CorrectionError("Đề xuất này chưa được áp dụng hoặc đã hoàn tác.")
            entries = conn.execute(text("""
                SELECT correction_id, table_name, record_id, op, column_name, old_value, new_value, row_before
                FROM analytics.cdm_correction
                WHERE run_id = :r AND group_id = :g AND rolled_back_at IS NULL ORDER BY correction_id DESC"""),
                {"r": run_id, "g": group_id}).mappings().all()
            if not entries:
                raise CorrectionError("Không tìm thấy thay đổi để hoàn tác.")
            for e in entries:
                table, pk = e["table_name"], PK[e["table_name"]]
                # Prevent rollback of an old correction after any newer correction
                # touched the same row (even if the newer correction was reversed).
                superseded = conn.execute(text("""
                    SELECT EXISTS(
                        SELECT 1 FROM analytics.cdm_correction later
                        WHERE later.correction_id > :cid
                          AND later.table_name = :tbl AND later.record_id = :rid
                          AND NOT (later.run_id = :run_id AND later.group_id = :group_id)
                    )
                """), {"cid": e["correction_id"], "tbl": table,
                       "rid": e["record_id"], "run_id": run_id,
                       "group_id": group_id}).scalar_one()
                if superseded:
                    raise CorrectionError(
                        f"Không hoàn tác {table}#{e['record_id']}: đã có lần sửa mới hơn.")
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
    except (CorrectionError, ValueError, TypeError, KeyError, SQLAlchemyError) as exc:
        return ApplyResult(False, str(exc))
