"""Per-measurement edits for registry submissions. Never modify Bronze or the detector."""

from __future__ import annotations

import json
import math
import re
from uuid import uuid4

from sqlalchemy import text

from agent.correction.executor import _LATEST_RUN, _apply_op, _lock
from agent.correction.models import FixOp
from hf_omop_demo.registry_batches import batch_engine, review_current_batch

MISSING = "MEASUREMENT_RESULT_MISSING"
UNIT = "MEASUREMENT_UNIT_UNMAPPED"
RANGE = "MEASUREMENT_OUTSIDE_RECORDED_RANGE"
RULES = {
    MISSING: "Bổ sung kết quả thiếu",
    UNIT: "Sửa nhãn đơn vị chưa nhận diện",
    RANGE: "Sửa trị số ngoài khoảng ghi nhận",
}
IQR = "IQR"
DDL = """CREATE TABLE IF NOT EXISTS analytics.manual_review (
 correction_id bigint PRIMARY KEY REFERENCES analytics.cdm_correction,
 after_row jsonb NOT NULL, undo_reason text, source_ref text NOT NULL, source_snapshot jsonb NOT NULL
)"""


def _reserved(c, run):
    out = set()
    for ops in c.execute(
        text("""SELECT ops_json FROM analytics.cdm_proposal
            WHERE run_id=:r AND status='pending' AND ops_json IS NOT NULL"""),
        {"r": run},
    ).scalars():
        for op in json.loads(ops):
            if op["table"] == "measurement":
                out.add(int(op["record_id"]))
                if op["kind"] == "delete":
                    out.add(int(op["new"]))
    return out


def _last(c, mid):
    return c.execute(
        text("""SELECT coalesce(max(correction_id),0), count(rolled_back_at)
        FROM analytics.cdm_correction WHERE table_name='measurement' AND record_id=:m"""),
        {"m": mid},
    ).one()


def _guard(c, run):
    _lock(c)
    if (
        c.execute(text(_LATEST_RUN)).scalar() != run
        or c.execute(
            text("""
        SELECT run_id FROM analytics.dq_run WHERE summary_json::jsonb->>'purpose' IS DISTINCT FROM 'measurement'
        ORDER BY started_at DESC,run_id DESC LIMIT 1""")
        ).scalar()
        != run
    ):
        raise ValueError("Kết quả kiểm định đã cũ. Tải lại lô.")
    if (
        c.exec_driver_sql("SELECT to_regclass('gold.omop_release')").scalar()
        and c.execute(
            text("SELECT 1 FROM gold.omop_release WHERE run_id=:r"), {"r": run}
        ).first()
    ):
        raise ValueError("Lô đã phát hành.")


def candidates(c, run, *, issue=None, person=None, page=1, kind=None, size=50):
    """Surface at most one action per measurement, prioritizing unit and direct checks."""
    reserved = _reserved(c, run)
    return [
        dict(r)
        for r in c.execute(
            text("""
        WITH ranked AS (
        SELECT DISTINCT ON (m.measurement_id) i.issue_id, i.run_id,i.rule_id,i.person_id,
               m.measurement_id mid,m.measurement_date AS day,m.measurement_source_value label,
               m.value_as_number::text val,m.unit_source_value AS unit,
               CASE WHEN i.engine='IQR' THEN 'IQR' ELSE i.rule_id END kind
        FROM analytics.issue_detail i JOIN cdm.measurement m
          ON m.measurement_id::text=i.record_id AND m.person_id=i.person_id
        WHERE i.run_id=:run AND i.table_name='MEASUREMENT' AND i.scope='RECORD'
          AND (i.rule_id=ANY(:rules) OR (i.engine='IQR' AND i.issue_type='UNIVARIATE_OUTLIER' AND i.severity='REVIEW'))
          AND (i.rule_id <> 'MEASUREMENT_RESULT_MISSING' OR m.value_as_number IS NULL)
          AND (CAST(:pid AS integer) IS NULL OR i.person_id=:pid)
          AND NOT (m.measurement_id=ANY(CAST(:reserved AS integer[])))
          AND NOT EXISTS (SELECT 1 FROM analytics.cdm_correction a
              WHERE a.run_id=i.run_id AND a.record_id=m.measurement_id AND a.table_name='measurement'
                AND a.rolled_back_at IS NULL)
        ORDER BY m.measurement_id, CASE i.rule_id WHEN 'MEASUREMENT_UNIT_UNMAPPED' THEN 0
               WHEN 'MEASUREMENT_RESULT_MISSING' THEN 1 WHEN 'MEASUREMENT_OUTSIDE_RECORDED_RANGE' THEN 2 ELSE 3 END,i.issue_id)
        SELECT * FROM ranked WHERE (CAST(:issue AS text) IS NULL OR issue_id=:issue)
          AND (CAST(:kind AS text) IS NULL OR kind=:kind)
        ORDER BY person_id,mid LIMIT :take OFFSET :skip
    """),
            {
                "run": run,
                "issue": issue,
                "kind": kind,
                "rules": list(RULES),
                "reserved": list(reserved),
                "pid": person,
                "skip": (page - 1) * size,
                "take": size + 1,
            },
        ).mappings()
    ]


def source_available(source):
    return bool(
        source
        and source["Đối chiếu"]
        not in (
            "Nhiều bản ghi có thể khớp",
            "Không tìm thấy dòng nguồn",
            "Thiếu ánh xạ",
        )
        and source["Đơn vị"] != "—"
    )


def inspect_edit(c, batch, issue, lock=False):
    run = batch["run_id"]
    found = candidates(c, run, issue=issue)
    if len(found) != 1:
        raise ValueError(
            "Phép đo không còn khả dụng hoặc đang có đề xuất của Agent. Hãy kiểm định lại."
        )
    item = found[0]
    mid = item["mid"]
    row = c.execute(
        text(
            "SELECT to_jsonb(m) FROM cdm.measurement m WHERE measurement_id=:m"
            + (" FOR UPDATE" if lock else "")
        ),
        {"m": mid},
    ).scalar_one()
    units = (
        c.execute(
            text("""SELECT DISTINCT source_unit FROM dq_config.measurement_unit_map
        WHERE is_active AND measurement_source_value=:label AND source_unit IS NOT NULL ORDER BY source_unit"""),
            {"label": item["label"]},
        )
        .scalars()
        .all()
    )
    # Share the existing, read-only Bronze resolver with statistical review.
    from hf_omop_demo.source_review import measurement_context

    matches = measurement_context(c, [item["person_id"]], batch["mapping_json"])
    context = matches.get(mid, [])
    reviewed = 0
    if c.exec_driver_sql("SELECT to_regclass('analytics.stat_review_event')").scalar():
        reviewed = c.execute(
            text(
                "SELECT count(*) FROM analytics.stat_review_event WHERE run_id=:r AND person_id=:p"
            ),
            {"r": run, "p": item["person_id"]},
        ).scalar_one()
    return dict(
        **item,
        review_version=reviewed,
        batch_id=batch["batch_id"],
        row=row,
        units=units,
        source=context,
        revision=tuple(_last(c, mid)),
    )


def plan(item, value):
    raw = value.strip()
    if item["kind"] == UNIT:
        if raw not in item["units"] or raw == item["unit"]:
            raise ValueError("Chọn đơn vị hợp lệ cho đúng chỉ số.")
        col, old = "unit_source_value", item["unit"]
    else:
        if item["kind"] not in (MISSING, RANGE, IQR):
            raise ValueError("Không hỗ trợ quy tắc này.")
        if not re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", raw) or len(raw) > 32:
            raise ValueError("Nhập số thập phân, không dùng dấu phân cách hàng nghìn.")
        raw = raw.replace(",", ".")
        x = float(raw)
        if not math.isfinite(x) or (
            item["val"] is not None and float(item["val"]) == x
        ):
            raise ValueError("Trị số mới không hợp lệ hoặc trùng giá trị hiện tại.")
        if item["unit"] not in item["units"]:
            raise ValueError("Đơn vị chưa xác định. Kiểm tra dữ liệu nguồn trước.")
        if item["label"] == "LVEF" and item["unit"] == "%" and not 0 <= x <= 100:
            raise ValueError(
                "LVEF biểu diễn dưới dạng phần trăm phải trong khoảng 0 đến 100."
            )
        col, old = "value_as_number", item["val"]
    op = FixOp("update", "measurement", item["mid"], col, old, raw)
    op.validate()
    return op


def _identity(name, reason):
    if not name.strip() or len(reason.strip()) < 8:
        raise ValueError("Cần người duyệt và lý do ít nhất 8 ký tự.")


def save(registry, batch, seen, value, name, ref, reason):
    _identity(name, reason)
    if len(ref.strip()) < 3:
        raise ValueError("Cần mã chứng từ đối chiếu.")
    run = batch["run_id"]
    with (
        review_current_batch(registry, batch["batch_id"], run),
        batch_engine(batch["batch_id"]) as db,
        db.begin() as c,
    ):
        _guard(c, run)
        c.exec_driver_sql(
            "LOCK TABLE bronze.raw_source,dq_config.measurement_unit_map IN SHARE MODE"
        )
        item = inspect_edit(c, batch, seen["issue_id"], True)
        if item != seen:
            raise ValueError("Dữ liệu đã thay đổi. Xem lại trước khi lưu.")
        if not source_available(item["source"]):
            raise ValueError(
                "Không thể xác định một dòng nguồn. Hãy kiểm tra ánh xạ và bản ghi trùng."
            )
        op = plan(item, value)
        c.exec_driver_sql(DDL)
        if _apply_op(c, op) != "changed":
            raise ValueError("Không có thay đổi.")
        cid = c.execute(
            text("""INSERT INTO analytics.cdm_correction
            (run_id,group_id,rule_id,table_name,record_id,op,column_name,old_value,new_value,row_before,reviewer,reason)
            VALUES (:run,:gid,:rule,'measurement',:mid,'update',:col,:old,:new,CAST(:before AS jsonb),:who,:reason)
            RETURNING correction_id"""),
            {
                "run": run,
                "gid": "manual:" + uuid4().hex,
                "rule": item["rule_id"],
                "mid": op.record_id,
                "col": op.column,
                "old": op.old,
                "new": op.new,
                "before": json.dumps(item["row"]),
                "who": name.strip(),
                "reason": reason.strip(),
            },
        ).scalar_one()
        c.execute(
            text(
                "INSERT INTO analytics.cdm_correction_issue(correction_id,run_id,issue_id) VALUES(:id,:r,:i)"
            ),
            {"id": cid, "r": run, "i": item["issue_id"]},
        )
        c.execute(
            text("""INSERT INTO analytics.manual_review(correction_id,after_row,source_ref,source_snapshot)
                 SELECT :id,to_jsonb(m),:ref,CAST(:snapshot AS jsonb) FROM cdm.measurement m WHERE measurement_id=:mid"""),
            {
                "id": cid,
                "ref": ref.strip(),
                "mid": op.record_id,
                "snapshot": json.dumps(item["source"]),
            },
        )
        return cid


def history(c, person=None, page=1):
    if not c.exec_driver_sql("SELECT to_regclass('analytics.manual_review')").scalar():
        return []
    return [
        dict(r)
        for r in c.execute(
            text("""
        SELECT a.correction_id, a.record_id, a.row_before->>'person_id' AS pid,
        a.row_before->>'measurement_source_value' AS label, a.column_name,a.old_value,a.new_value,
        a.reviewer,a.reason,a.applied_at,a.rolled_back_at,a.rolled_back_by,x.source_ref,x.undo_reason,
        a.rolled_back_at IS NULL AND NOT EXISTS (
          SELECT 1 FROM analytics.cdm_correction z WHERE z.table_name=a.table_name
          AND z.record_id=a.record_id AND z.correction_id>a.correction_id AND z.rolled_back_at IS NULL) AS can_undo
        FROM analytics.cdm_correction a JOIN analytics.manual_review x USING(correction_id)
        WHERE CAST(:person AS text) IS NULL OR a.row_before->>'person_id'=CAST(:person AS text)
        ORDER BY a.correction_id DESC LIMIT 51 OFFSET :skip
    """),
            {"person": person, "skip": (page - 1) * 50},
        ).mappings()
    ]


def undo(registry, batch, cid, name, reason):
    _identity(name, reason)
    with (
        review_current_batch(registry, batch["batch_id"], batch["run_id"]),
        batch_engine(batch["batch_id"]) as db,
        db.begin() as c,
    ):
        _guard(c, batch["run_id"])
        record = (
            c.execute(
                text("""SELECT a.*,x.after_row FROM analytics.cdm_correction a
          JOIN analytics.manual_review x USING(correction_id) WHERE a.correction_id=:id AND a.rolled_back_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM analytics.cdm_correction z WHERE z.table_name=a.table_name AND
          z.record_id=a.record_id AND z.correction_id>a.correction_id AND z.rolled_back_at IS NULL)
          FOR UPDATE"""),
                {"id": cid},
            )
            .mappings()
            .first()
        )
        if not record or record["column_name"] not in (
            "value_as_number",
            "unit_source_value",
        ):
            raise ValueError(
                "Không thể hoàn tác. Quyết định đã cũ hoặc đã được hoàn tác."
            )
        from .models import column_type

        col = record["column_name"]
        typ = column_type("measurement", col)
        changed = c.execute(
            text(f"""UPDATE cdm.measurement m SET {col}=CAST(:old AS {typ})
           WHERE measurement_id=:mid AND to_jsonb(m)=CAST(:snapshot AS jsonb)"""),
            {
                "old": record["old_value"],
                "mid": record["record_id"],
                "snapshot": json.dumps(record["after_row"]),
            },
        )
        if changed.rowcount != 1:
            raise ValueError("Bản ghi đã thay đổi. Không hoàn tác.")
        c.execute(
            text(
                "UPDATE analytics.cdm_correction SET rolled_back_at=now(),rolled_back_by=:who WHERE correction_id=:id"
            ),
            {"who": name.strip(), "id": cid},
        )
        c.execute(
            text(
                "UPDATE analytics.manual_review SET undo_reason=:reason WHERE correction_id=:id"
            ),
            {"reason": reason.strip(), "id": cid},
        )
