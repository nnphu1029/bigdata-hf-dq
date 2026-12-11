"""Data structures shared by fixers, the agent engine, the executor and the UI."""
from __future__ import annotations

import hashlib
import json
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


@dataclass(frozen=True)
class FixOp:
    """One reversible change on one row. Values are text (None = SQL NULL)."""
    kind: str                      # "update" | "delete"
    table: str                     # lowercase cdm table
    record_id: int
    column: str | None = None
    old: str | None = None         # value the proposal was built against (guard)
    new: str | None = None

    def validate(self) -> None:
        if self.kind not in {"update", "delete"}:
            raise ValueError(f"kind không hợp lệ: {self.kind}")
        if self.table not in PK:
            raise ValueError(f"Bảng không hợp lệ: {self.table}")
        if self.kind == "update":
            if not self.column or self.column == PK[self.table] or self.column == "person_id":
                raise ValueError(f"Không được sửa cột {self.column!r}")
            column_type(self.table, self.column)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FixOp":
        op = cls(kind=str(data["kind"]), table=str(data["table"]), record_id=int(data["record_id"]),
                 column=data.get("column"), old=data.get("old"), new=data.get("new"))
        op.validate()
        return op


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
