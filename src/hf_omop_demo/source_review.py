"""Read-only Bronze comparison and atomic reviewer decisions for one registry batch."""

import json
import math
from collections import defaultdict
from uuid import uuid4

from sqlalchemy import text

from agent.harmonizer.catalog import MEASUREMENT_SLOT_META, normalize_ascii_unit
from agent.harmonizer.sql_compiler import _safe_date_expr

from . import verification as v
from .gold import REVIEW_LOCK, assess, lock_demo_source

LIMIT = 50
ANNUAL = "IF_PATIENT_YEAR_FEATURES"


def evidence(row):
    try:
        obj = json.loads(row["evidence_json"])
        return obj if isinstance(obj, dict) else {}
    except (ValueError, TypeError):
        return {}


def validate_selection(rows, revoke):
    if not 1 <= len(rows) <= LIMIT:
        raise ValueError(f"Chọn từ 1 đến {LIMIT} cảnh báo.")
    if len({r["issue_id"] for r in rows}) != len(rows):
        raise ValueError("Trùng cảnh báo.")
    if len({(r["run_id"], r["rule_id"]) for r in rows}) != 1:
        raise ValueError("Chỉ chọn cùng quy tắc trong một lần kiểm định.")
    if len(rows) > 1 and not rows[0]["rule_id"].startswith("IQR_"):
        raise ValueError("Bất thường theo năm cần được đánh giá riêng.")
    if any(bool(r["verified"]) != revoke for r in rows):
        raise ValueError("Trạng thái duyệt đã thay đổi.")


def _number(x):
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError, OverflowError):
        return False


def _same(x, y):
    return (
        _number(x)
        and _number(y)
        and math.isclose(float(x), float(y), rel_tol=1e-9, abs_tol=1e-10)
    )


def _comparison(m, sources, slots):
    name = m["label"]
    meta = next(
        ((s, x) for s, x in MEASUREMENT_SLOT_META.items() if x["label"] == name), None
    )
    col = slots.get(meta[0]) if meta else None
    raw = matches = []
    mode = "ánh xạ"
    if col:
        raw = []
        for key, fields in sources:
            value = str(
                fields.get(col["source_column"])
                if fields.get(col["source_column"]) is not None
                else ""
            ).strip()
            unit_col = slots.get(meta[1].get("unit_col_slot"))
            override = (
                str(fields.get(unit_col["source_column"]) or "").strip()
                if unit_col
                else ""
            )
            unit = (
                override
                or normalize_ascii_unit(col.get("unit"))
                or meta[1]["default_unit"]
            )
            origin = (
                "cột nguồn"
                if override
                else ("ánh xạ" if col.get("unit") else "mặc định")
            )
            raw.append((key, value, unit, origin))
        matches = [s for s in raw if s[1] == m["original"] and s[2] == m["unit"]]
    chosen = matches[0] if len(matches) == 1 else (raw[0] if len(raw) == 1 else None)
    key, value, unit, mode = chosen or ("—", "—", "—", "—")
    if not col:
        status = "Thiếu ánh xạ"
    elif not sources:
        status = "Không tìm thấy dòng nguồn"
    elif len(matches) > 1 or m["copies"] > 1 or m["pid_count"] != 1:
        status = "Nhiều bản ghi có thể khớp"
    elif not matches or not _same(value, m["num"]):
        status = "Sai khác trị số hoặc đơn vị"
    elif not m["feature"] or not m["canonical_unit"] or not _number(m["canonical"]):
        status = "Không đủ thông tin quy đổi"
    else:
        status = "Khớp"
    return {
        "Ngày": str(m["day"]),
        "Mã đo": m["mid"],
        "Chỉ số": name,
        "Mã dòng nguồn": str(key or "—"),
        "Cột gốc": col["source_column"] if col else "—",
        "Giá trị gốc": value,
        "Đơn vị": unit,
        "Căn cứ đơn vị": mode,
        "Giá trị OMOP": str(m["num"]),
        "Đơn vị OMOP": m["unit"],
        "Sau quy đổi": format(m["canonical"], ".12g")
        if _number(m["canonical"])
        else "…",
        "Đơn vị chuẩn": m["canonical_unit"],
        "Đối chiếu": status,
    }


def _lookup(conn, ids, mapping):
    spec = json.loads(mapping) if isinstance(mapping, str) else mapping or {}
    slots = {
        a["semantic_slot"]: a
        for a in spec.get("mappings", [])
        if a.get("source_column")
    }
    pid = slots.get("person_source_value")
    date = slots.get("event_date") or slots.get("drug_start_date")
    if (
        not pid
        or not date
        or not conn.exec_driver_sql("SELECT to_regclass('bronze.raw_source')").scalar()
    ):
        return None

    # Select only mapped measurement columns. Column names are bound JSON keys.
    cols = [m["source_column"] for s, m in slots.items() if s.startswith("meas_")]
    date_sql = _safe_date_expr("(obj ->> CAST(:day AS text))", date.get("date_format"))
    data = conn.execute(
        text(f"""
        WITH b AS (SELECT to_jsonb(b) AS obj FROM bronze.raw_source b)
        SELECT p.person_id, {date_sql} AS day, obj ->> CAST(:rec AS text) AS rec,
          (SELECT jsonb_object_agg(k, obj ->> k) FROM unnest(CAST(:cols AS text[])) AS t(k)) AS vals
        FROM b JOIN cdm.person p ON p.person_source_value=trim(obj ->> CAST(:pid AS text))
        WHERE p.person_id=ANY(:ids) AND length(p.person_source_value) BETWEEN 1 AND 49
    """),
        {
            "pid": pid["source_column"],
            "day": date["source_column"],
            "ids": ids,
            "cols": cols,
            "rec": slots.get("source_record_id", {}).get("source_column"),
        },
    )
    sources = defaultdict(list)
    for p, day, key, values in data:
        sources[p, day].append((key, values or {}))
    measures = conn.execute(
        text("""
        WITH persons AS (SELECT person_id, count(*) OVER (PARTITION BY person_source_value) AS pid_count
                          FROM cdm.person)
        SELECT m.person_id AS pid, p.pid_count, m.measurement_id AS mid, m.measurement_date AS day,
          m.measurement_source_value AS label, m.value_as_number AS num, m.value_source_value AS original,
          m.unit_source_value AS unit, d.feature_name AS feature, u.canonical_unit,
          m.value_as_number*u.multiplier+u.conversion_offset AS canonical,
          count(*) OVER (PARTITION BY m.person_id,m.measurement_date,m.measurement_source_value,
            m.value_source_value,m.unit_source_value) AS copies
        FROM cdm.measurement m JOIN persons p USING(person_id)
        LEFT JOIN dq_config.measurement_definition d ON d.is_active
          AND d.measurement_source_value=m.measurement_source_value
        LEFT JOIN dq_config.measurement_unit_map u ON u.is_active
          AND u.measurement_source_value=m.measurement_source_value AND u.source_unit=m.unit_source_value
        WHERE m.person_id=ANY(:ids) ORDER BY m.measurement_id
    """),
        {"ids": ids},
    ).mappings()
    by_person = defaultdict(list)
    for m in measures:
        by_person[m["pid"]].append(m)
    return slots, sources, by_person


def measurement_context(c, ids, mapping):
    lookup = _lookup(c, ids, mapping)
    if lookup is None:
        return {}
    slots, sources, by_person = lookup
    return {
        m["mid"]: _comparison(m, sources[m["pid"], m["day"]], slots)
        for rows in by_person.values()
        for m in rows
    }


def _documented_changes(conn, people):
    if not conn.exec_driver_sql(
        "SELECT to_regclass('analytics.manual_review')"
    ).scalar():
        return {}
    return {
        r.mid: r
        for r in conn.execute(
            text("""
        SELECT a.record_id AS mid, x.source_snapshot AS original, x.source_ref AS ref, a.correction_id AS cid
        FROM analytics.manual_review x JOIN analytics.cdm_correction a USING(correction_id)
        JOIN cdm.measurement m ON m.measurement_id=a.record_id AND to_jsonb(m)=x.after_row
        WHERE m.person_id=ANY(:ids) AND a.rolled_back_at IS NULL
          AND NOT EXISTS(SELECT 1 FROM analytics.cdm_correction z WHERE z.table_name=a.table_name
            AND z.record_id=a.record_id AND z.correction_id>a.correction_id AND z.rolled_back_at IS NULL)
    """),
            dict(ids=list(people)),
        )
    }


def compare(conn, rows, mapping):
    """Resolve by full patient key + event date + mapped cell, never row position."""
    if not rows:
        return {}
    bad = {
        r["issue_id"]: {
            "ok": False,
            "lines": [],
            "note": "Thiếu bảng nguồn hoặc ánh xạ người bệnh và ngày.",
        }
        for r in rows
    }
    lookup = _lookup(conn, sorted({r["person_id"] for r in rows}), mapping)
    if lookup is None:
        return bad
    slots, sources, by_person = lookup
    changes = _documented_changes(conn, by_person)
    result = {}
    for row in rows:
        ev = evidence(row)
        annual = row["rule_id"] == ANNUAL
        lines = []
        for m in by_person[row["person_id"]]:
            if annual:
                if m["day"].year != ev.get("measurement_year") or (
                    m["num"] is None and not m["original"]
                ):
                    continue
            elif str(m["mid"]) != row["record_id"]:
                continue
            line = _comparison(m, sources[m["pid"], m["day"]], slots)
            edit = changes.get(m["mid"])
            if edit and line["Đối chiếu"] == "Sai khác trị số hoặc đơn vị":
                fields = (
                    "Ngày",
                    "Mã đo",
                    "Chỉ số",
                    "Mã dòng nguồn",
                    "Cột gốc",
                    "Giá trị gốc",
                    "Đơn vị",
                    "Căn cứ đơn vị",
                )
                if (
                    all(line[k] == edit.original.get(k) for k in fields)
                    and line["Đơn vị"] != "—"
                    and m["canonical_unit"]
                    and _number(m["canonical"])
                ):
                    line["Đối chiếu"] = "Đã sửa có chứng từ"
                    line["Chứng từ"] = f"#{edit.cid} · {edit.ref}"
            if not annual and not (
                m["feature"] == ev.get("feature_name")
                and row["rule_id"] == "IQR_" + str(m["feature"])
                and _same(m["canonical"], ev.get("canonical_value"))
                and m["canonical_unit"] == ev.get("canonical_unit")
                and str(row["event_timestamp"])[:10] == str(m["day"])
            ):
                line["Đối chiếu"] = "Khác kết quả kiểm định"
            lines.append(line)
        ok = bool(lines) and all(
            x["Đối chiếu"] in ("Khớp", "Đã sửa có chứng từ") for x in lines
        )
        if annual:
            ok = ok and bool(ev.get("features")) and _number(ev.get("anomaly_score"))
        else:
            ok = ok and len(lines) == 1
        result[row["issue_id"]] = {
            "ok": ok,
            "lines": lines,
            "note": "Có chứng từ"
            if ok and any("Chứng từ" in x for x in lines)
            else "Khớp"
            if ok
            else "Thiếu, khác hoặc không xác định duy nhất nguồn. Kiểm tra thủ công.",
        }
    return result


def decide(engine, rows, shown, mapping, reviewer, reason, *, revoke=False):
    """Call under review_current_batch. All decisions commit or all roll back."""
    validate_selection(rows, revoke)
    user, why = reviewer.strip(), reason.strip()
    if not user or len(why) < 8:
        raise ValueError("Cần người xác minh và căn cứ ít nhất 8 ký tự.")
    run = rows[0]["run_id"]
    token = str(uuid4())
    with engine.begin() as c:
        c.exec_driver_sql("SELECT pg_advisory_xact_lock(%s)", (REVIEW_LOCK,))
        lock_demo_source(c)
        gate = assess(c, 90)
        if not gate or gate["run_id"] != run or gate["published"]:
            raise ValueError("Lần kiểm định không còn hợp lệ.")
        from .gold import pending_edits
        if not revoke and pending_edits(c,run):
            raise ValueError("Hãy xử lý đề xuất của Agent trước khi xác minh.")
        c.exec_driver_sql(v.DDL)
        fresh = v.list_findings(c, run, selected=[r["issue_id"] for r in rows])
        if {r["issue_id"]: r for r in fresh} != {r["issue_id"]: r for r in rows}:
            raise ValueError("Cảnh báo đã thay đổi. Hủy toàn bộ và xem lại.")
        if not revoke:
            c.exec_driver_sql(
                "LOCK TABLE bronze.raw_source, dq_config.measurement_definition, dq_config.measurement_unit_map IN SHARE MODE"
            )
            checked = compare(c, fresh, mapping)
            if checked != shown or not all(x["ok"] for x in checked.values()):
                raise ValueError(
                    "Có dữ liệu thay đổi hoặc chưa khớp nguồn. Không ghi quyết định nào."
                )
        c.exec_driver_sql("""CREATE TABLE IF NOT EXISTS analytics.stat_review_context (
            run_id varchar(36), issue_id varchar(40), version integer, group_id uuid NOT NULL,
            comparison jsonb NOT NULL, PRIMARY KEY(run_id,issue_id,version),
            FOREIGN KEY(run_id,issue_id,version) REFERENCES analytics.stat_review_event)""")
        params = [
            dict(
                **{
                    k: r[k]
                    for k in (
                        "run_id",
                        "issue_id",
                        "person_id",
                        "record_id",
                        "rule_id",
                        "event_timestamp",
                        "evidence_json",
                    )
                },
                version=(r["version"] or 0) + 1,
                reviewer=user,
                reason=why,
                decision="revoked" if revoke else "verified_valid",
                group_id=token,
                snapshot=json.dumps(shown.get(r["issue_id"], {}), ensure_ascii=False),
            )
            for r in rows
        ]
        c.execute(text(v.INSERT_EVENT), params)
        c.execute(
            text("""INSERT INTO analytics.stat_review_context
            VALUES (:run_id,:issue_id,:version,CAST(:group_id AS uuid),CAST(:snapshot AS jsonb))"""),
            params,
        )
    return token


def browse(c, run, *, rule=None, person=None, verified=False, page=1):
    has = v.has_history(c)
    join = f"LEFT JOIN analytics.stat_review_event v ON {v.LAST}" if has else ""
    flag = f"COALESCE(({v.MATCH}),false)" if has else "false"
    base = f"""FROM analytics.issue_detail i JOIN cdm.person p ON i.person_id=p.person_id
            {join} WHERE i.run_id=:run AND {v.REVIEWABLE}"""
    if rule is None:
        return c.execute(
            text(f"""SELECT i.rule_id, count(*), count(*) FILTER(WHERE {flag})
                      {base} GROUP BY i.rule_id ORDER BY i.rule_id"""),
            {"run": run},
        ).all()
    ids = (
        c.execute(
            text(f"""SELECT i.issue_id {base} AND i.rule_id=:rule AND ({flag})=:state
          AND (CAST(:person AS bigint) IS NULL OR i.person_id=:person)
          ORDER BY i.person_id,i.issue_id LIMIT {LIMIT} OFFSET :skip"""),
            {
                "run": run,
                "rule": rule,
                "state": verified,
                "person": person,
                "skip": (page - 1) * LIMIT,
            },
        )
        .scalars()
        .all()
    )
    return v.list_findings(c, run, selected=ids) if ids else []


def history(c, person=None, reviewer="", page=1, run=None):
    if not v.has_history(c):
        return []
    context = c.exec_driver_sql(
        "SELECT to_regclass('analytics.stat_review_context')"
    ).scalar()
    field = "x.group_id::text" if context else "NULL"
    join = (
        "LEFT JOIN analytics.stat_review_context x USING(run_id,issue_id,version)"
        if context
        else ""
    )
    return [
        dict(r)
        for r in c.execute(
            text(f"""
        SELECT decided_at AS "Thời điểm", reviewer AS "Người duyệt", person_id AS "Hồ sơ",
               rule_id AS "Quy tắc", CASE decision WHEN 'revoked' THEN 'Thu hồi' ELSE 'Xác minh' END AS "Thao tác",
               reason AS "Căn cứ", version AS "Phiên bản", run_id AS "Lần kiểm định",
               issue_id AS "Cảnh báo", {field} AS "Mã thao tác"
        FROM analytics.stat_review_event e {join}
        WHERE (CAST(:pid AS bigint) IS NULL OR person_id=:pid)
          AND (CAST(:run AS text) IS NULL OR run_id=:run)
          AND strpos(lower(reviewer),lower(:user_filter))>0
        ORDER BY decided_at DESC, run_id, issue_id, version DESC LIMIT {LIMIT} OFFSET :skip
    """),
            {
                "pid": person,
                "user_filter": reviewer.strip(),
                "run": run,
                "skip": (page - 1) * LIMIT,
            },
        ).mappings()
    ]


def other_blockers(c, run):
    """Count distinct people once even when multiple non-statistical checks fail."""
    return c.execute(
        text(f"""
        SELECT count(DISTINCT i.person_id)
        FROM analytics.issue_detail i JOIN cdm.person p ON p.person_id=i.person_id
        WHERE i.run_id=:run AND i.severity <> 'INFO'
          AND NOT COALESCE({v.REVIEWABLE},false)
    """),
        {"run": run},
    ).scalar_one()
