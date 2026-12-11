"""Deterministic, evidence-driven fixers (one per rule). No SQL strings from users/LLMs are ever executed.

Each fixer reads the *current* row values from ``cdm.*`` (not only the evidence snapshot),
returns reversible ``FixOp`` objects, and states its assumption in Vietnamese so the reviewer
can judge it. Rules whose correct value cannot be derived from the data (future dates, orphan
person ids, before-birth events, ...) intentionally have no fixer: they stay manual.
"""
from __future__ import annotations

import calendar
import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy import text

from .models import PK, FixOp, column_type

NONFINITE = ("NaN", "Infinity", "-Infinity")


@dataclass
class Ctx:
    conn: Any
    table: str                                   # lowercase cdm table
    rule_id: str
    findings: list[tuple[int, dict[str, Any]]]   # (record_id, evidence)


@dataclass
class FixResult:
    ops: list[FixOp] = field(default_factory=list)
    fix_type: str = "MANUAL"
    confidence: float = 0.0
    risk: str = "high"
    explanation: str = ""
    recommendation: str = ""
    skipped: int = 0                             # findings the fixer could not repair safely


def fetch_rows(conn, table: str, ids: list[int], columns: list[str]) -> dict[int, dict[str, str | None]]:
    """Current values (as text) of whitelisted columns for the given primary keys."""
    for c in columns:
        column_type(table, c)                    # raises on anything outside SCHEMA_SPEC
    if not ids:
        return {}
    cols = ", ".join(f"{c}::text AS {c}" for c in columns)
    sql = f"SELECT {PK[table]} AS _id, {cols} FROM cdm.{table} WHERE {PK[table]} = ANY(:ids)"
    return {int(r["_id"]): {c: r[c] for c in columns} for r in conn.execute(text(sql), {"ids": ids}).mappings()}


def _ids(ctx: Ctx) -> list[int]:
    return sorted({rid for rid, _ in ctx.findings})


def _parse_finite(raw: str | None) -> float | None:
    try:
        val = float(str(raw).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _fmt_num(val: float) -> str:
    return repr(int(val)) if float(val).is_integer() else repr(val)


def _upd(table: str, rid: int, column: str, old: str | None, new: str | None) -> FixOp:
    return FixOp("update", table, rid, column, old, new)


# ── value / range cleaning ────────────────────────────────────────────────────

def fix_concept_negative(ctx: Ctx) -> FixResult:
    cols = sorted({str(e.get("field_name")) for _, e in ctx.findings if str(e.get("field_name", "")).endswith("_concept_id")})
    rows = fetch_rows(ctx.conn, ctx.table, _ids(ctx), cols) if cols else {}
    ops, skipped = [], 0
    for rid, ev in ctx.findings:
        col = str(ev.get("field_name"))
        cur = rows.get(rid, {}).get(col) if col in cols else None
        if cur is not None and cur.lstrip("-").isdigit() and int(cur) < 0:
            ops.append(_upd(ctx.table, rid, col, cur, "0"))
        else:
            skipped += 1
    return FixResult(ops, "SET_CONCEPT_ZERO", 0.9, "low",
                     "Mã concept âm không tồn tại trong OMOP. Đặt về 0 (\"No matching concept\") – giá trị chuẩn cho mã chưa ánh xạ; giá trị nguồn vẫn còn ở cột *_source_value để ánh xạ lại.",
                     "Đặt mã concept âm về 0 (chưa ánh xạ).", skipped)


def fix_negative_to_null(column: str, label: str) -> Callable[[Ctx], FixResult]:
    def _fix(ctx: Ctx) -> FixResult:
        rows = fetch_rows(ctx.conn, ctx.table, _ids(ctx), [column])
        ops, skipped = [], 0
        for rid, _ in ctx.findings:
            cur = rows.get(rid, {}).get(column)
            val = _parse_finite(cur)
            if val is not None and val < 0:
                ops.append(_upd(ctx.table, rid, column, cur, None))
            else:
                skipped += 1
        return FixResult(ops, "SET_NULL", 0.85, "low",
                         f"{label} không thể âm. Đặt về NULL (trường tùy chọn) để không đưa số liệu sai vào phân tích; cần đối chiếu hồ sơ nguồn nếu muốn bổ sung giá trị đúng.",
                         f"Đặt {column} âm về NULL.", skipped)
    return _fix


def fix_nonfinite(columns: tuple[str, ...]) -> Callable[[Ctx], FixResult]:
    def _fix(ctx: Ctx) -> FixResult:
        extra = ["value_source_value"] if ctx.table == "measurement" else []
        rows = fetch_rows(ctx.conn, ctx.table, _ids(ctx), [*columns, *extra])
        ops, recovered, skipped = [], 0, 0
        for rid in _ids(ctx):
            row, touched = rows.get(rid, {}), False
            for col in columns:
                cur = row.get(col)
                if cur not in NONFINITE:
                    continue
                new = None
                if col == "value_as_number":                       # recover the raw source value when it is a clean number
                    src = _parse_finite(row.get("value_source_value"))
                    if src is not None:
                        new, recovered = _fmt_num(src), recovered + 1
                ops.append(_upd(ctx.table, rid, col, cur, new))
                touched = True
            skipped += 0 if touched else 1
        conf = 0.9 if recovered else 0.85
        why = "Giá trị NaN/Infinity không phải số hợp lệ trong CDM. "
        why += (f"{recovered} dòng khôi phục được từ value_source_value (giá trị gốc hợp lệ); " if recovered else "")
        why += "các dòng còn lại đặt NULL để không làm sai thống kê."
        return FixResult(ops, "RECOVER_OR_NULL", conf, "low", why, "Thay NaN/Infinity bằng giá trị gốc hoặc NULL.", skipped)
    return _fix


def fix_range_order(ctx: Ctx) -> FixResult:
    rows = fetch_rows(ctx.conn, "measurement", _ids(ctx), ["range_low", "range_high"])
    ops, skipped = [], 0
    for rid in _ids(ctx):
        lo, hi = rows.get(rid, {}).get("range_low"), rows.get(rid, {}).get("range_high")
        lov, hiv = _parse_finite(lo), _parse_finite(hi)
        if lov is not None and hiv is not None and lov > hiv:
            ops += [_upd("measurement", rid, "range_low", lo, hi), _upd("measurement", rid, "range_high", hi, lo)]
        else:
            skipped += 1
    return FixResult(ops, "SWAP_RANGE", 0.92, "low",
                     "Cận dưới lớn hơn cận trên – dấu hiệu nhập đảo vị trí. Hoán đổi range_low và range_high (giá trị không đổi, chỉ đúng chỗ).",
                     "Hoán đổi range_low/range_high.", skipped)


def fix_result_conflict(ctx: Ctx) -> FixResult:
    rows = fetch_rows(ctx.conn, "measurement", _ids(ctx), ["value_as_number", "value_as_concept_id"])
    ops, skipped = [], 0
    for rid in _ids(ctx):
        r = rows.get(rid, {})
        if r.get("value_as_number") is not None and r.get("value_as_concept_id") == "0":
            ops.append(_upd("measurement", rid, "value_as_concept_id", "0", None))
        else:
            skipped += 1
    return FixResult(ops, "CLEAR_PLACEHOLDER_CONCEPT", 0.9, "low",
                     "Đã có kết quả số nhưng value_as_concept_id = 0 (placeholder “không có concept”) gây mâu thuẫn. Xóa placeholder (NULL), giữ kết quả số.",
                     "Xóa value_as_concept_id=0 khi đã có value_as_number.", skipped)


def fix_result_missing(ctx: Ctx) -> FixResult:
    rows = fetch_rows(ctx.conn, "measurement", _ids(ctx), ["value_as_number", "value_source_value"])
    ops, skipped = [], 0
    for rid in _ids(ctx):
        r = rows.get(rid, {})
        src = _parse_finite(r.get("value_source_value"))
        if r.get("value_as_number") is None and src is not None:
            ops.append(_upd("measurement", rid, "value_as_number", None, _fmt_num(src)))
        else:
            skipped += 1
    return FixResult(ops, "RECOVER_FROM_SOURCE", 0.9, "low",
                     f"Chỉ sửa các dòng còn giá trị gốc dạng số ở value_source_value ({len(ops)} dòng). {skipped} dòng còn lại không có giá trị nguồn – agent không tự bịa số, cần bổ sung từ hồ sơ nguồn.",
                     "Khôi phục value_as_number từ value_source_value.", skipped)


# ── dates ─────────────────────────────────────────────────────────────────────

def _ts(raw: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _d(raw: str | None) -> date | None:
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


_DT_PAIRS = {
    "condition_occurrence": [("condition_start_date", "condition_start_datetime"), ("condition_end_date", "condition_end_datetime")],
    "drug_exposure": [("drug_exposure_start_date", "drug_exposure_start_datetime"), ("drug_exposure_end_date", "drug_exposure_end_datetime")],
    "measurement": [("measurement_date", "measurement_datetime")],
}


def fix_datetime_mismatch(ctx: Ctx) -> FixResult:
    pairs = _DT_PAIRS[ctx.table]
    rows = fetch_rows(ctx.conn, ctx.table, _ids(ctx), [c for p in pairs for c in p])
    ops, skipped = [], 0
    for rid in _ids(ctx):
        r, touched = rows.get(rid, {}), False
        for dcol, tcol in pairs:
            d, t = _d(r.get(dcol)), _ts(r.get(tcol))
            if d and t and t.date() != d:
                new = datetime.combine(d, t.time()).isoformat(sep=" ")
                ops.append(_upd(ctx.table, rid, tcol, r[tcol], new))
                touched = True
        skipped += 0 if touched else 1
    return FixResult(ops, "ALIGN_DATETIME", 0.8, "medium",
                     "Phần ngày của *_datetime lệch so với cột *_date. Agent coi cột *_date (bắt buộc, dùng cho mọi luật/giai đoạn phân tích) là chuẩn và dời *_datetime về cùng ngày, giữ nguyên giờ-phút. Nếu thực tế *_datetime mới đúng, hãy Từ chối đề xuất này.",
                     "Căn *_datetime theo *_date (giữ giờ).", skipped)


def _order_fix(table: str, start: str, end: str, sdt: str, edt: str) -> Callable[[Ctx], FixResult]:
    def _fix(ctx: Ctx) -> FixResult:
        rows = fetch_rows(ctx.conn, table, _ids(ctx), [start, end, sdt, edt])
        ops, skipped = [], 0
        for rid in _ids(ctx):
            r = rows.get(rid, {})
            s, e, st, et = _d(r.get(start)), _d(r.get(end)), _ts(r.get(sdt)), _ts(r.get(edt))
            new: dict[str, str | None] = {}
            if s and e and e < s:                                   # date range reversed → swap, re-align datetimes
                new[start], new[end] = r[end], r[start]
                if st:
                    new[sdt] = datetime.combine(e, st.time()).isoformat(sep=" ")
                if et:
                    new[edt] = datetime.combine(s, et.time()).isoformat(sep=" ")
            elif st and et and et < st:                             # only datetimes reversed
                new[sdt], new[edt] = r[edt], r[sdt]
            for col, val in new.items():
                if r.get(col) != val:
                    ops.append(_upd(table, rid, col, r.get(col), val))
            skipped += 0 if new else 1
        return FixResult(ops, "SWAP_DATES", 0.7, "medium",
                         "Ngày kết thúc sớm hơn ngày bắt đầu – thường do nhập đảo hai mốc. Agent hoán đổi hai mốc (và căn lại giờ nếu có). Nếu một trong hai mốc là nhập sai thật sự (không chỉ đảo), hãy Từ chối và đối chiếu nguồn.",
                         "Hoán đổi ngày bắt đầu/kết thúc bị đảo.", skipped)
    return _fix


def fix_duration_mismatch(ctx: Ctx) -> FixResult:
    cols = ["days_supply", "drug_exposure_start_date", "drug_exposure_end_date"]
    rows = fetch_rows(ctx.conn, "drug_exposure", _ids(ctx), cols)
    ops, skipped = [], 0
    for rid in _ids(ctx):
        r = rows.get(rid, {})
        s, e = _d(r.get(cols[1])), _d(r.get(cols[2]))
        if s and e and e >= s:
            ops.append(_upd("drug_exposure", rid, "days_supply", r.get("days_supply"), str((e - s).days + 1)))
        else:
            skipped += 1
    return FixResult(ops, "RECOMPUTE_DAYS_SUPPLY", 0.65, "medium",
                     "days_supply lệch quá 1 ngày so với khoảng start–end (tính cả hai đầu). Agent tính lại days_supply từ hai mốc ngày. Chỉ hợp lý nếu hai mốc ngày đúng; với thuốc có refill hoặc dùng ngắt quãng, days_supply có thể khác khoảng ngày một cách hợp lệ → cần người duyệt xác nhận.",
                     "Tính lại days_supply theo khoảng ngày.", skipped)


# ── person birth ──────────────────────────────────────────────────────────────

def fix_birth_components(ctx: Ctx) -> FixResult:
    cols = ["year_of_birth", "month_of_birth", "day_of_birth"]
    rows = fetch_rows(ctx.conn, "person", _ids(ctx), cols)
    ops, skipped = [], 0
    for rid in _ids(ctx):
        r = rows.get(rid, {})
        y = int(r["year_of_birth"]) if (r.get("year_of_birth") or "").isdigit() else None
        m = int(r["month_of_birth"]) if r.get("month_of_birth") not in (None, "") else None
        d = int(r["day_of_birth"]) if r.get("day_of_birth") not in (None, "") else None
        new: dict[str, str | None] = {}
        if m is not None and not 1 <= m <= 12:
            new["month_of_birth"] = None
            if d is not None:
                new["day_of_birth"] = None            # a day without a valid month is meaningless
        elif d is not None and (m is None or (y and not 1 <= d <= calendar.monthrange(y, m)[1])):
            new["day_of_birth"] = None
        for col, val in new.items():
            ops.append(_upd("person", rid, col, r.get(col), val))
        skipped += 0 if new else 1
    return FixResult(ops, "NULL_INVALID_BIRTH_PART", 0.85, "low",
                     "Tháng/ngày sinh không tồn tại trên lịch. OMOP cho phép thiếu tháng/ngày nên agent đặt phần sai về NULL, không đoán giá trị (tránh bịa ngày sinh). Năm sinh được giữ nguyên.",
                     "Đặt tháng/ngày sinh không hợp lệ về NULL.", skipped)


def fix_birth_datetime_mismatch(ctx: Ctx) -> FixResult:
    cols = ["birth_datetime", "year_of_birth", "month_of_birth", "day_of_birth"]
    rows = fetch_rows(ctx.conn, "person", _ids(ctx), cols)
    ops, skipped = [], 0
    for rid in _ids(ctx):
        r = rows.get(rid, {})
        bd = _ts(r.get("birth_datetime"))
        if not bd:
            skipped += 1
            continue
        want = {"year_of_birth": str(bd.year), "month_of_birth": str(bd.month), "day_of_birth": str(bd.day)}
        touched = False
        for col, val in want.items():
            cur = r.get(col)
            # mirror the rule: the year is always compared; month/day only when present
            if cur != val and (col == "year_of_birth" or cur is not None):
                ops.append(_upd("person", rid, col, cur, val))
                touched = True
        skipped += 0 if touched else 1
    return FixResult(ops, "ALIGN_BIRTH_PARTS", 0.7, "medium",
                     "Năm/tháng/ngày sinh mâu thuẫn với birth_datetime. Agent coi birth_datetime (đầy đủ ngày-giờ) là nguồn chính xác hơn và căn các thành phần theo nó. Nếu bản ghi nguồn cho thấy các thành phần mới đúng, hãy Từ chối. Sau khi duyệt hãy chạy lại kiểm tra vì các luật 'trước ngày sinh' phụ thuộc vào ngày sinh.",
                     "Căn năm/tháng/ngày sinh theo birth_datetime.", skipped)


# ── duplicates ────────────────────────────────────────────────────────────────

def fix_duplicates(ctx: Ctx) -> FixResult:
    keep_delete: dict[int, int] = {}
    for rid, ev in ctx.findings:
        ids = sorted({int(i) for i in ev.get("duplicate_record_ids", []) if str(i).lstrip("-").isdigit()} | {rid})
        keeper = ids[0]
        for other in ids[1:]:
            keep_delete[other] = keeper
    live = fetch_rows(ctx.conn, ctx.table, sorted(keep_delete) + sorted(set(keep_delete.values())), [PK[ctx.table]])
    ops = [FixOp("delete", ctx.table, dup, None, None, str(keep_delete[dup])) for dup in sorted(keep_delete)
           if dup in live and keep_delete[dup] in live]
    return FixResult(ops, "DELETE_DUPLICATE", 0.8, "medium",
                     "Các bản ghi trùng toàn bộ khóa lâm sàng (người bệnh, mã, thời điểm, giá trị). Agent giữ bản ghi có ID nhỏ nhất và xóa các bản còn lại. Mỗi dòng bị xóa được lưu nguyên vẹn trong sổ cái nên có thể hoàn tác. Từ chối nếu đây là các lần đo/dùng thuốc lặp lại hợp lệ.",
                     "Giữ 1 bản ghi, xóa bản trùng (có thể hoàn tác).", len(ctx.findings) - len(ops))


# ── registry ──────────────────────────────────────────────────────────────────

FIXERS: dict[str, Callable[[Ctx], FixResult]] = {
    "CONCEPT_ID_NEGATIVE": fix_concept_negative,
    "DRUG_NEGATIVE_REFILLS": fix_negative_to_null("refills", "Số lần refill"),
    "DRUG_NEGATIVE_DAYS_SUPPLY": fix_negative_to_null("days_supply", "Số ngày cấp thuốc"),
    "DRUG_NONFINITE_QUANTITY": fix_nonfinite(("quantity",)),
    "MEASUREMENT_NONFINITE_VALUE": fix_nonfinite(("value_as_number", "range_low", "range_high")),
    "MEASUREMENT_RANGE_ORDER": fix_range_order,
    "MEASUREMENT_RESULT_CONFLICT": fix_result_conflict,
    "MEASUREMENT_RESULT_MISSING": fix_result_missing,
    "CONDITION_DATETIME_MISMATCH": fix_datetime_mismatch,
    "DRUG_DATETIME_MISMATCH": fix_datetime_mismatch,
    "MEASUREMENT_DATETIME_MISMATCH": fix_datetime_mismatch,
    "CONDITION_DATE_ORDER": _order_fix("condition_occurrence", "condition_start_date", "condition_end_date", "condition_start_datetime", "condition_end_datetime"),
    "DRUG_DATE_ORDER": _order_fix("drug_exposure", "drug_exposure_start_date", "drug_exposure_end_date", "drug_exposure_start_datetime", "drug_exposure_end_datetime"),
    "DRUG_DURATION_MISMATCH": fix_duration_mismatch,
    "PERSON_BIRTH_COMPONENTS_INVALID": fix_birth_components,
    "PERSON_BIRTH_DATETIME_MISMATCH": fix_birth_datetime_mismatch,
    "CONDITION_DUPLICATE_CANDIDATE": fix_duplicates,
    "DRUG_DUPLICATE_CANDIDATE": fix_duplicates,
    "MEASUREMENT_DUPLICATE_CANDIDATE": fix_duplicates,
}

# Why a rule is deliberately left to the human reviewer (shown instead of a fix).
MANUAL_REASONS: dict[str, str] = {
    "CONDITION_BEFORE_BIRTH": "Sự kiện xảy ra trước ngày sinh: có thể sai ngày sự kiện, sai ngày sinh hoặc gắn nhầm người bệnh. Dữ liệu không đủ để agent biết bên nào sai.",
    "DRUG_BEFORE_BIRTH": "Sự kiện xảy ra trước ngày sinh: có thể sai ngày sự kiện, sai ngày sinh hoặc gắn nhầm người bệnh.",
    "MEASUREMENT_BEFORE_BIRTH": "Sự kiện xảy ra trước ngày sinh: có thể sai ngày sự kiện, sai ngày sinh hoặc gắn nhầm người bệnh.",
    "CONDITION_FUTURE_DATE": "Ngày nằm sau ngày hiện tại: có thể là lịch hẹn/kế hoạch hợp lệ hoặc gõ nhầm năm; cần xác nhận với nguồn.",
    "DRUG_FUTURE_DATE": "Ngày nằm sau ngày hiện tại: có thể là đơn thuốc dự kiến hợp lệ hoặc gõ nhầm năm; cần xác nhận với nguồn.",
    "MEASUREMENT_FUTURE_DATE": "Ngày đo nằm sau ngày hiện tại: không thể đo trong tương lai nhưng agent không biết ngày đúng.",
    "CONDITION_PERSON_REFERENCE": "person_id không tồn tại trong cdm.person: cần tra lại mã người bệnh ở nguồn, agent không được đoán người bệnh.",
    "DRUG_PERSON_REFERENCE": "person_id không tồn tại trong cdm.person: cần tra lại mã người bệnh ở nguồn.",
    "MEASUREMENT_PERSON_REFERENCE": "person_id không tồn tại trong cdm.person: cần tra lại mã người bệnh ở nguồn.",
    "DRUG_NEGATIVE_QUANTITY": "Số lượng âm có thể là bút toán hoàn/hủy thuốc hợp lệ; sửa thành dương hay NULL phụ thuộc nghiệp vụ.",
    "PERSON_BIRTH_YEAR_RANGE": "Năm sinh ngoài khoảng hợp lý, không có nguồn thứ hai trong CDM để suy ra năm đúng.",
    "MEASUREMENT_UNIT_UNMAPPED": "Đơn vị chưa có trong bảng quy đổi: cần Data Steward thêm ánh xạ đơn vị vào dq_config.measurement_unit_map (cấu hình, không phải dữ liệu lâm sàng).",
    "MEASUREMENT_DEFINITION_UNMAPPED": "Phép đo chưa có định nghĩa trong dq_config.measurement_definition: cần Data Steward bổ sung cấu hình.",
    "MEASUREMENT_OUTSIDE_RECORDED_RANGE": "Giá trị ngoài khoảng tham chiếu có thể là kết quả bệnh lý thật, không phải lỗi dữ liệu.",
}
