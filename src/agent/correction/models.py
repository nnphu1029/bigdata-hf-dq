"""Data structures shared by fixers, the agent engine, the executor and the UI."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from dataclasses import asdict, dataclass, field
from typing import Any

from hf_omop_demo.schema_spec import SCHEMA_SPEC

CDM_TABLES = tuple(SCHEMA_SPEC)  # person, condition_occurrence, measurement, drug_exposure
PK = {t: spec["primary_key"] for t, spec in SCHEMA_SPEC.items()}
# information_schema type -> SQL cast used by guarded updates
_CAST = {
    "integer": "integer", "date": "date", "double precision": "double precision",
    "timestamp without time zone": "timestamp", "character varying": "varchar", "bigint": "bigint",
}


def column_type(table: str, column: str) -> str:
    """Return the SQL cast type for a whitelisted ``table.column`` or raise ValueError."""
    spec = SCHEMA_SPEC.get(table)
    if spec is None or column not in spec["columns"]:
        raise ValueError(f"Cột không nằm trong danh sách cho phép: {table}.{column}")
    return _CAST[spec["columns"][column][0]]


def validate_new_value(table: str, column: str, new: str | None) -> None:
    """Validate simple CDM type/requiredness before sending a write to PostgreSQL.

    Clinical plausibility must still be reviewed separately; this is not a medical rule.
    """
    sql_type, max_chars, nullable = SCHEMA_SPEC[table]["columns"][column]
    if new is None:
        if not nullable:
            raise ValueError(f"Giá trị bắt buộc không được NULL: {table}.{column}")
        return
    val = str(new)
    try:
        if sql_type in {"integer", "bigint"}:
            if not val.lstrip("+-").isdigit():
                raise ValueError("invalid integer")
            n = int(val)
            limit = (2 ** 31) if sql_type == "integer" else (2 ** 63)
            if not -limit <= n < limit:
                raise ValueError("integer overflow")
        elif sql_type == "double precision":
            if not math.isfinite(float(val)):
                raise ValueError("nonfinite number")
        elif sql_type == "date":
            date.fromisoformat(val)
        elif sql_type == "timestamp without time zone":
            stamp = datetime.fromisoformat(val)
            if stamp.tzinfo is not None:
                raise ValueError("unexpected timezone")
        elif sql_type == "character varying":
            if max_chars is not None and len(val) > max_chars:
                raise ValueError("text too long")
    except (OverflowError, ValueError, TypeError) as exc:
        raise ValueError(f"Giá trị mới không hợp lệ cho {table}.{column}: {val!r}") from exc


@dataclass(frozen=True)
class FixOp:
    """One reversible change on one row. Values are text (None = SQL NULL)."""
    kind: str                      # "update" | "delete"
    table: str                     # lowercase cdm table
    record_id: int
    column: str | None = None
    old: str | None = None         # value the proposal was built against (guard)
    new: str | None = None
    # For destructive operations, pin BOTH complete PostgreSQL JSONB rows as reviewed.
    # Old proposals without snapshots are intentionally rejected and must be rebuilt.
    expected_row: dict[str, Any] | None = None
    keeper_row: dict[str, Any] | None = None

    def validate(self) -> None:
        if self.kind not in {"update", "delete"}:
            raise ValueError(f"kind không hợp lệ: {self.kind}")
        if self.table not in PK or isinstance(self.record_id, bool) or self.record_id <= 0:
            raise ValueError(f"Bảng hoặc ID không hợp lệ: {self.table}#{self.record_id}")
        if self.kind == "update":
            if not self.column or self.column in {PK[self.table], "person_id"}:
                raise ValueError(f"Không được sửa cột {self.column!r}")
            column_type(self.table, self.column)
            validate_new_value(self.table, self.column, self.new)
            if self.expected_row is not None or self.keeper_row is not None:
                raise ValueError("Snapshot nguyên dòng chỉ sử dụng cho phép xóa.")
        else:
            if self.table == "person":
                raise ValueError("Không được tự động xóa bệnh nhân.")
            if self.column is not None or self.old is not None:
                raise ValueError("Thao tác xóa chỉ dùng snapshot và keeper ID.")
            try:
                keeper_id = int(self.new)
            except (ValueError, TypeError):
                raise ValueError("Thao tác xóa thiếu ID bản ghi cần giữ.") from None
            if keeper_id <= 0 or keeper_id == self.record_id:
                raise ValueError("ID bản ghi cần giữ không hợp lệ.")
            pk = PK[self.table]
            if not isinstance(self.expected_row, dict) or not isinstance(self.keeper_row, dict):
                raise ValueError("Thiếu snapshot đầy đủ của 2 bản ghi; phải tạo lại đề xuất.")
            if (self.expected_row.get(pk) != self.record_id
                    or self.keeper_row.get(pk) != keeper_id):
                raise ValueError("Snapshot bản ghi không khớp ID.")
            if ({k: v for k, v in self.expected_row.items() if k != pk}
                    != {k: v for k, v in self.keeper_row.items() if k != pk}):
                raise ValueError("Bản ghi nghi trùng không giống nhau trên tất cả các cột.")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FixOp":
        op = cls(kind=str(data["kind"]), table=str(data["table"]), record_id=int(data["record_id"]),
                 column=data.get("column"), old=data.get("old"), new=data.get("new"),
                 expected_row=data.get("expected_row"), keeper_row=data.get("keeper_row"))
        op.validate()
        return op


def validate_proposal_ops(ops: list[FixOp]) -> None:
    """Reject inconsistent proposals before any database mutation."""
    targets: dict[tuple[str, int, str | None], FixOp] = {}
    by_row: dict[tuple[str, int], set[str]] = {}
    for op in ops:
        op.validate()
        key = (op.table, op.record_id, op.column if op.kind == "update" else None)
        if key in targets:
            raise ValueError(f"Thao tác trùng trên {key}; phải xây dựng lại đề xuất.")
        targets[key] = op
        by_row.setdefault((op.table, op.record_id), set()).add(op.kind)
    if any(len(kinds) > 1 for kinds in by_row.values()):
        raise ValueError("Không thể vừa sửa vừa xóa cùng một bản ghi trong một đề xuất.")


@dataclass
class Proposal:
    group_id: str
    rule_id: str
    table: str
    recommendation: str                 # short text kept in analytics.cdm_proposal.recommendation
    explanation: str = ""               # agent's plain-language reasoning shown to the reviewer
    fix_type: str = "MANUAL"            # e.g. SWAP_RANGE, SET_NULL, DELETE_DUPLICATE, MANUAL
    confidence: float = 0.0
    risk: str = "high"                  # low | medium | high
    source: str = "rule"                # rule | llm | none
    ops: list[FixOp] = field(default_factory=list)
    finding_count: int = 0
    sql_preview: str | None = None

    @property
    def auto_fixable(self) -> bool:
        return bool(self.ops)

    @property
    def affected_rows(self) -> int:
        return len({(o.table, o.record_id) for o in self.ops})

    def ops_json(self) -> str:
        return json.dumps([asdict(o) for o in self.ops], ensure_ascii=False, separators=(",", ":"))

    def fingerprint(self) -> str:
        """Stable hash of what applying this proposal would do (used to carry review state across runs)."""
        return hashlib.sha256(self.ops_json().encode()).hexdigest()[:16]
