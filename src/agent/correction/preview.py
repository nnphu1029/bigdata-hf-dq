"""Human-readable previews: SQL text (display only, never executed) and before/after tables."""
from __future__ import annotations

from collections import defaultdict

import pandas as pd

from .models import PK, FixOp, column_type

PREVIEW_ROWS = 20


def _lit(value: str | None) -> str:
    return "NULL" if value is None else "'" + value.replace("'", "''") + "'"


def render_sql_preview(ops: list[FixOp]) -> str:
    """Evidence-guarded SQL equivalent of the ops. The executor does not run this text; it is for review."""
    parts: list[str] = []
    updates: dict[tuple[str, str], list[FixOp]] = defaultdict(list)
    deletes: dict[str, list[FixOp]] = defaultdict(list)
    for op in ops:
        (updates[(op.table, op.column or "")] if op.kind == "update" else deletes[op.table]).append(op)
    for (table, column), items in updates.items():
        typ = column_type(table, column)
        shown = ",\n".join(f"    ({o.record_id}, {_lit(o.old)}, {_lit(o.new)})" for o in items[:PREVIEW_ROWS])
        more = f"\n    -- … và {len(items) - PREVIEW_ROWS} dòng khác" if len(items) > PREVIEW_ROWS else ""
        parts.append(
            f"UPDATE cdm.{table} AS target\nSET {column} = CAST(fixes.new_value AS {typ})\nFROM (VALUES\n{shown}{more}\n) AS fixes(record_id, old_value, new_value)\n"
            f"WHERE target.{PK[table]} = fixes.record_id\n  AND target.{column} IS NOT DISTINCT FROM CAST(fixes.old_value AS {typ});")
    for table, items in deletes.items():
        ids = ", ".join(str(o.record_id) for o in items[:PREVIEW_ROWS]) + (f", … (+{len(items) - PREVIEW_ROWS})" if len(items) > PREVIEW_ROWS else "")
        parts.append(f"DELETE FROM cdm.{table}\nWHERE {PK[table]} IN ({ids});  -- giữ bản ghi có ID nhỏ nhất; dòng bị xóa được lưu trong sổ cái để hoàn tác")
    return "\n\n".join(parts)


def before_after_frame(ops: list[FixOp], limit: int | None = 200) -> pd.DataFrame:
    """One row per changed cell: so the reviewer sees the error next to the corrected value."""
    rows = []
    for op in ops:
        if op.kind == "update":
            rows.append({"Bảng": op.table, "ID": op.record_id, "Cột": op.column, "Trước (lỗi)": op.old, "Sau (agent sửa)": op.new})
        else:
            rows.append({"Bảng": op.table, "ID": op.record_id, "Cột": "(cả dòng)", "Trước (lỗi)": f"bản ghi trùng của #{op.new}", "Sau (agent sửa)": "xóa"})
    df = pd.DataFrame(rows, columns=["Bảng", "ID", "Cột", "Trước (lỗi)", "Sau (agent sửa)"])
    df = df.fillna("NULL") if not df.empty else df
    return df.head(limit) if limit else df
