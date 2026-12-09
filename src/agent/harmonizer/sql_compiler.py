"""Safe dynamic SQL compiler and transaction-isolated dry-run preview for bronze -> cdm."""
from __future__ import annotations

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .catalog import MEASUREMENT_SLOT_META, SLOT_BY_NAME, normalize_ascii_unit
from .models import ColumnMapping, MappingSpec

_TARGET_TABLES = ("person", "condition_occurrence", "measurement", "drug_exposure")


def quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _by_slot(spec: MappingSpec) -> dict[str, ColumnMapping]:
    return {
        m.semantic_slot: m
        for m in spec.mappings
        if m.semantic_slot != "unmapped_ignore"
    }


def validate_mapping_spec(spec: MappingSpec, available_columns: list[str]) -> list[str]:
    """Validate mapping spec against actual columns in bronze.raw_source."""
    errors: list[str] = []
    avail = set(available_columns)
    seen_unique: dict[str, str] = {}

    for m in spec.mappings:
        if m.source_column not in avail:
            errors.append(f"Cột nguồn không tồn tại trong bảng Bronze: {m.source_column!r}")
        if m.semantic_slot not in SLOT_BY_NAME:
            errors.append(f"Semantic slot không hợp lệ: {m.semantic_slot!r}")
            continue
        slot_spec = SLOT_BY_NAME[m.semantic_slot]
        if slot_spec.unique_per_table:
            if m.semantic_slot in seen_unique:
                errors.append(
                    f"Slot duy nhất '{m.semantic_slot}' bị gán trùng cho '{seen_unique[m.semantic_slot]}' và '{m.source_column}'."
                )
            seen_unique[m.semantic_slot] = m.source_column

    if "person_source_value" not in seen_unique:
        errors.append("Thiếu cột bắt buộc 'person_source_value' (mã bệnh nhân).")
    if "year_of_birth" not in seen_unique and "birth_date" not in seen_unique:
        errors.append("Thiếu cột năm sinh ('year_of_birth') hoặc ngày sinh ('birth_date').")
    if "event_date" not in seen_unique and "drug_start_date" not in seen_unique:
        errors.append("Thiếu cột ngày sự kiện ('event_date') hoặc ngày bắt đầu thuốc ('drug_start_date').")

    return errors


def _safe_int_expr(col_ref: str) -> str:
    txt = f"NULLIF(TRIM({col_ref}::text), '')"
    return (
        f"CASE WHEN {txt} ~ '^[+-]?[0-9]+(\\.[0-9]+)?$' "
        f"AND ABS(({txt})::numeric) <= 2147483647 "
        f"THEN ({txt})::numeric::integer ELSE NULL::integer END"
    )


def _safe_float_expr(col_ref: str) -> str:
    txt = f"NULLIF(TRIM({col_ref}::text), '')"
    return (
        "CASE "
        f"WHEN {txt} IS NULL THEN NULL::double precision "
        f"WHEN LOWER({txt}) = 'nan' THEN 'NaN'::double precision "
        f"WHEN LOWER({txt}) IN ('inf', '+inf', 'infinity', '+infinity') THEN 'Infinity'::double precision "
        f"WHEN LOWER({txt}) IN ('-inf', '-infinity') THEN '-Infinity'::double precision "
        f"WHEN {txt} ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$' THEN ({txt})::double precision "
        "ELSE NULL::double precision END"
    )


def _calendar_guard(y_expr: str, m_expr: str, d_expr: str, make_expr: str) -> str:
    return (
        f"CASE WHEN ({y_expr}) BETWEEN 1850 AND 2200 "
        f"AND ({m_expr}) BETWEEN 1 AND 12 "
        f"AND ({d_expr}) BETWEEN 1 AND 31 "
        f"AND NOT (({m_expr}) IN (4, 6, 9, 11) AND ({d_expr}) > 30) "
        f"AND NOT (({m_expr}) = 2 AND ({d_expr}) > 29) "
        f"AND NOT (({m_expr}) = 2 AND ({d_expr}) = 29 AND NOT (({y_expr}) % 4 = 0 AND (({y_expr}) % 100 <> 0 OR ({y_expr}) % 400 = 0))) "
        f"THEN {make_expr} ELSE NULL::date END"
    )


def _safe_date_expr(col_ref: str, date_format: str | None) -> str:
    txt = f"NULLIF(TRIM({col_ref}::text), '')"
    fmt = date_format or "AUTO"

    ymd_sub = f"SUBSTRING({txt} FROM 1 FOR 10)"
    ymd_guard = _calendar_guard(
        f"SPLIT_PART({ymd_sub}, '-', 1)::integer",
        f"SPLIT_PART({ymd_sub}, '-', 2)::integer",
        f"SPLIT_PART({ymd_sub}, '-', 3)::integer",
        f"MAKE_DATE(SPLIT_PART({ymd_sub}, '-', 1)::integer, SPLIT_PART({ymd_sub}, '-', 2)::integer, SPLIT_PART({ymd_sub}, '-', 3)::integer)",
    )
    ymd_cond = f"{txt} ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}([ T].*)?$'"

    dmy_guard = _calendar_guard(
        f"SPLIT_PART({txt}, '/', 3)::integer",
        f"SPLIT_PART({txt}, '/', 2)::integer",
        f"SPLIT_PART({txt}, '/', 1)::integer",
        f"MAKE_DATE(SPLIT_PART({txt}, '/', 3)::integer, SPLIT_PART({txt}, '/', 2)::integer, SPLIT_PART({txt}, '/', 1)::integer)",
    )
    mdy_guard = _calendar_guard(
        f"SPLIT_PART({txt}, '/', 3)::integer",
        f"SPLIT_PART({txt}, '/', 1)::integer",
        f"SPLIT_PART({txt}, '/', 2)::integer",
        f"MAKE_DATE(SPLIT_PART({txt}, '/', 3)::integer, SPLIT_PART({txt}, '/', 1)::integer, SPLIT_PART({txt}, '/', 2)::integer)",
    )
    slash_cond = f"{txt} ~ '^[0-9]{{1,2}}/[0-9]{{1,2}}/[0-9]{{4}}$'"

    if fmt == "YYYY-MM-DD":
        return f"CASE WHEN {ymd_cond} THEN {ymd_guard} WHEN {slash_cond} THEN {dmy_guard} ELSE NULL::date END"
    if fmt == "MM/DD/YYYY":
        return f"CASE WHEN {slash_cond} THEN {mdy_guard} WHEN {ymd_cond} THEN {ymd_guard} ELSE NULL::date END"
    if fmt == "DD/MM/YYYY":
        return f"CASE WHEN {slash_cond} THEN {dmy_guard} WHEN {ymd_cond} THEN {ymd_guard} ELSE NULL::date END"
    return f"CASE WHEN {ymd_cond} THEN {ymd_guard} WHEN {slash_cond} THEN {dmy_guard} ELSE NULL::date END"


def _gender_concept_expr(col_ref: str, gender_map: str | None) -> str:
    low = f"LOWER(NULLIF(TRIM({col_ref}::text), ''))"
    if gender_map == "NUM_0_1":
        return f"CASE WHEN {low} IN ('1', '1.0', 'm', 'male', 'nam') THEN 8507 WHEN {low} IN ('0', '0.0', 'f', 'female', 'nu', 'nữ') THEN 8532 ELSE 0 END"
    return (
        f"CASE WHEN {low} IN ('m', 'male', 'nam', '1', '1.0') THEN 8507 "
        f"WHEN {low} IN ('f', 'female', 'nu', 'nữ', '2', '2.0') THEN 8532 "
        "ELSE 0 END"
    )


def _split_qualified(table_name: str) -> str:
    if "." in table_name:
        schema, rel = table_name.split(".", 1)
        return f"{quote_ident(schema)}.{quote_ident(rel)}"
    return quote_ident(table_name)


def compile_bronze_to_cdm_sql(
    spec: MappingSpec,
    available_columns: list[str],
    *,
    source_table: str | None = None,
    row_limit: int | None = None,
    temp_targets: bool = False,
) -> str:
    """Compile a validated MappingSpec into PostgreSQL 16 ETL SQL targeting the 4 OMOP CDM tables."""
    errors = validate_mapping_spec(spec, available_columns)
    if errors:
        raise ValueError("MappingSpec không hợp lệ: " + " | ".join(errors))

    by_slot = _by_slot(spec)
    src_ref = _split_qualified(source_table or spec.source_table)
    limit_clause = f" LIMIT {int(row_limit)}" if row_limit is not None else ""

    def tname(table: str) -> str:
        return f'pg_temp.{quote_ident("preview_" + table)}' if temp_targets else f'cdm.{quote_ident(table)}'

    def col_expr(slot: str) -> str | None:
        m = by_slot.get(slot)
        return f"raw.{quote_ident(m.source_column)}" if m else None

    pid_expr = col_expr("person_source_value")
    rec_expr = col_expr("source_record_id")
    site_expr = col_expr("care_site")
    gender_m = by_slot.get("gender")
    yob_expr = col_expr("year_of_birth")
    bdate_m = by_slot.get("birth_date")
    ev_m = by_slot.get("event_date") or by_slot.get("drug_start_date")

    safe_pid = f"COALESCE(NULLIF(TRIM({pid_expr}::text), ''), '__MISSING_PID_' || row_number() OVER ()::text)"
    safe_rec = (
        f"COALESCE(NULLIF(TRIM({rec_expr}::text), ''), '__ROW_' || row_number() OVER ()::text)"
        if rec_expr
        else "'__ROW_' || row_number() OVER ()::text"
    )
    gender_src = f"LEFT(NULLIF(TRIM(raw.{quote_ident(gender_m.source_column)}::text), ''), 50)" if gender_m else "NULL::varchar(50)"
    gender_cid = _gender_concept_expr(f"raw.{quote_ident(gender_m.source_column)}", gender_m.gender_map) if gender_m else "0"

    if yob_expr and bdate_m:
        bdate_parsed = _safe_date_expr(f"raw.{quote_ident(bdate_m.source_column)}", bdate_m.date_format)
        birth_year_sql = f"COALESCE({_safe_int_expr(yob_expr)}, EXTRACT(YEAR FROM ({bdate_parsed}))::integer, 0)"
        month_sql = f"EXTRACT(MONTH FROM ({bdate_parsed}))::integer"
        day_sql = f"EXTRACT(DAY FROM ({bdate_parsed}))::integer"
    elif yob_expr:
        birth_year_sql = f"COALESCE({_safe_int_expr(yob_expr)}, 0)"
        month_sql = "NULL::integer"
        day_sql = "NULL::integer"
    else:
        bdate_parsed = _safe_date_expr(f"raw.{quote_ident(bdate_m.source_column)}", bdate_m.date_format)  # type: ignore[union-attr]
        birth_year_sql = f"COALESCE(EXTRACT(YEAR FROM ({bdate_parsed}))::integer, 0)"
        month_sql = f"EXTRACT(MONTH FROM ({bdate_parsed}))::integer"
        day_sql = f"EXTRACT(DAY FROM ({bdate_parsed}))::integer"

    event_date_sql = _safe_date_expr(f"raw.{quote_ident(ev_m.source_column)}", ev_m.date_format)  # type: ignore[union-attr]
    care_site_sql = f"ABS(MOD(hashtext(TRIM({site_expr}::text)), 1000000)) + 1" if site_expr else "1"

    statements: list[str] = []
    statements.append(
        f"""
CREATE TEMP TABLE harmonized_source ON COMMIT DROP AS
WITH base AS (
    SELECT raw.*,
           {safe_pid} AS __pid_key,
           {safe_rec} AS __rec_key,
           ({event_date_sql}) AS __event_date
    FROM {src_ref} raw{limit_clause}
)
SELECT row_number() OVER (ORDER BY base.__rec_key)::integer AS event_id,
       dense_rank() OVER (ORDER BY base.__pid_key)::integer AS person_id,
       base.*
FROM base;
""".strip()
    )

    statements.append(
        f"""
INSERT INTO {tname("person")} (
    person_id, gender_concept_id, year_of_birth, month_of_birth, day_of_birth,
    race_concept_id, ethnicity_concept_id, care_site_id, person_source_value, gender_source_value
)
SELECT DISTINCT ON (s.person_id)
       s.person_id,
       ({gender_cid.replace('raw.', 's.')}) AS gender_concept_id,
       ({birth_year_sql.replace('raw.', 's.')}) AS year_of_birth,
       ({month_sql.replace('raw.', 's.')}) AS month_of_birth,
       ({day_sql.replace('raw.', 's.')}) AS day_of_birth,
       0, 0,
       ({care_site_sql.replace('raw.', 's.')}) AS care_site_id,
       LEFT(NULLIF(TRIM(s.{quote_ident(by_slot["person_source_value"].source_column)}::text), ''), 50),
       {gender_src.replace('raw.', 's.')}
FROM harmonized_source s
ORDER BY s.person_id, s.event_id;
""".strip()
    )

    # condition_occurrence
    cond_code_m = by_slot.get("condition_code")
    cond_end_m = by_slot.get("condition_end_date")
    cond_cid_m = by_slot.get("condition_concept_id")
    if cond_code_m or cond_cid_m:
        icd_col = f"s.{quote_ident(cond_code_m.source_column)}" if cond_code_m else "NULL::text"
        cond_src_sql = f"LEFT(NULLIF(TRIM({icd_col}::text), ''), 50)"
        cond_end_sql = (
            _safe_date_expr(f"s.{quote_ident(cond_end_m.source_column)}", cond_end_m.date_format)
            if cond_end_m
            else "NULL::date"
        )
        cond_override_sql = (
            _safe_int_expr(f"s.{quote_ident(cond_cid_m.source_column)}")
            if cond_cid_m
            else "NULL::integer"
        )
        where_parts = ["s.__event_date IS NOT NULL"]
        if cond_code_m and cond_cid_m:
            where_parts.append(f"(NULLIF(TRIM({icd_col}::text), '') IS NOT NULL OR ({cond_override_sql}) IS NOT NULL)")
        elif cond_code_m:
            where_parts.append(f"NULLIF(TRIM({icd_col}::text), '') IS NOT NULL")
        else:
            where_parts.append(f"({cond_override_sql}) IS NOT NULL")

        statements.append(
            f"""
INSERT INTO {tname("condition_occurrence")} (
    condition_occurrence_id, person_id, condition_concept_id,
    condition_start_date, condition_end_date, condition_type_concept_id, condition_source_value
)
SELECT row_number() OVER (ORDER BY s.event_id)::integer,
       s.person_id,
       COALESCE(({cond_override_sql}), concepts.id, 0),
       s.__event_date,
       ({cond_end_sql}),
       0,
       {cond_src_sql}
FROM harmonized_source s
LEFT JOIN (VALUES
    ('I500', 2000000111), ('I501', 2000000112), ('I509', 2000000113),
    ('I110', 2000000114), ('I130', 2000000115)
) concepts(code, id)
    ON concepts.code = REPLACE(UPPER(TRIM(COALESCE({icd_col}::text, ''))), '.', '')
WHERE {' AND '.join(where_parts)};
""".strip()
        )

    # measurement (wide -> long via CROSS JOIN LATERAL)
    meas_entries: list[str] = []
    rlow_m = by_slot.get("meas_lvef_range_low")
    rhigh_m = by_slot.get("meas_lvef_range_high")
    creat_unit_m = by_slot.get("meas_creatinine_unit_col")

    for slot_name, meta in MEASUREMENT_SLOT_META.items():
        mm = by_slot.get(slot_name)
        if not mm:
            continue
        col_ref = f"s.{quote_ident(mm.source_column)}"
        unit_val = normalize_ascii_unit(mm.unit) or meta["default_unit"]
        unit_expr = quote_literal(unit_val)
        if slot_name == "meas_creatinine" and creat_unit_m:
            ucol_ref = f"s.{quote_ident(creat_unit_m.source_column)}"
            unit_expr = f"COALESCE(LEFT(NULLIF(TRIM({ucol_ref}::text), ''), 50), {unit_expr})"

        rlow_expr = _safe_float_expr(f"s.{quote_ident(rlow_m.source_column)}") if (slot_name == "meas_lvef" and rlow_m) else "NULL::double precision"
        rhigh_expr = _safe_float_expr(f"s.{quote_ident(rhigh_m.source_column)}") if (slot_name == "meas_lvef" and rhigh_m) else "NULL::double precision"

        val_float = _safe_float_expr(col_ref)
        val_raw = f"LEFT(NULLIF(TRIM({col_ref}::text), ''), 50)"
        meas_entries.append(
            f"({quote_literal(meta['label'])}, ({val_float}), ({unit_expr}), ({val_raw}), ({rlow_expr}), ({rhigh_expr}))"
        )

    if meas_entries:
        values_block = ",\n    ".join(meas_entries)
        statements.append(
            f"""
INSERT INTO {tname("measurement")} (
    measurement_id, person_id, measurement_concept_id, measurement_date,
    measurement_type_concept_id, value_as_number, value_as_concept_id,
    measurement_source_value, unit_source_value, value_source_value, range_low, range_high
)
SELECT row_number() OVER (ORDER BY s.event_id, m.label)::integer,
       s.person_id,
       0,
       s.__event_date,
       0,
       m.val_num,
       NULL::integer,
       LEFT(m.label, 50),
       LEFT(m.unit_str, 50),
       m.val_raw,
       m.range_low,
       m.range_high
FROM harmonized_source s
CROSS JOIN LATERAL (VALUES
    {values_block}
) m(label, val_num, unit_str, val_raw, range_low, range_high)
WHERE s.__event_date IS NOT NULL;
""".strip()
        )

    # drug_exposure
    drug_m = by_slot.get("drug_code")
    if drug_m:
        drug_col = f"s.{quote_ident(drug_m.source_column)}"
        dstart_m = by_slot.get("drug_start_date")
        dend_m = by_slot.get("drug_end_date")
        dsupply_m = by_slot.get("drug_days_supply")
        dqty_m = by_slot.get("drug_quantity")
        drefills_m = by_slot.get("drug_refills")

        dstart_sql = (
            f"COALESCE(({_safe_date_expr(f's.{quote_ident(dstart_m.source_column)}', dstart_m.date_format)}), s.__event_date)"
            if dstart_m
            else "s.__event_date"
        )
        dsupply_sql = _safe_int_expr(f"s.{quote_ident(dsupply_m.source_column)}") if dsupply_m else "NULL::integer"
        dqty_sql = _safe_float_expr(f"s.{quote_ident(dqty_m.source_column)}") if dqty_m else "NULL::double precision"
        drefills_sql = _safe_int_expr(f"s.{quote_ident(drefills_m.source_column)}") if drefills_m else "NULL::integer"

        if dend_m:
            dend_raw_sql = _safe_date_expr(f"s.{quote_ident(dend_m.source_column)}", dend_m.date_format)
            dend_sql = f"COALESCE(({dend_raw_sql}), ({dstart_sql}) + GREATEST(0, COALESCE(({dsupply_sql}), 1) - 1))"
        else:
            dend_sql = f"({dstart_sql}) + GREATEST(0, COALESCE(({dsupply_sql}), 1) - 1)"

        statements.append(
            f"""
INSERT INTO {tname("drug_exposure")} (
    drug_exposure_id, person_id, drug_concept_id,
    drug_exposure_start_date, drug_exposure_end_date, drug_type_concept_id,
    refills, quantity, days_supply, drug_source_value
)
SELECT row_number() OVER (ORDER BY s.event_id)::integer,
       s.person_id,
       0,
       ({dstart_sql}),
       ({dend_sql}),
       0,
       ({drefills_sql}),
       ({dqty_sql}),
       ({dsupply_sql}),
       LEFT(NULLIF(TRIM({drug_col}::text), ''), 50)
FROM harmonized_source s
WHERE NULLIF(TRIM({drug_col}::text), '') IS NOT NULL
  AND ({dstart_sql}) IS NOT NULL
  AND ({dend_sql}) IS NOT NULL;
""".strip()
        )

    return "\n\n".join(statements)


def get_bronze_columns(engine: Engine, source_table: str = "bronze.raw_source") -> list[str]:
    schema, table = source_table.split(".", 1)
    with engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = :schema AND table_name = :table
                ORDER BY ordinal_position
            """),
            {"schema": schema, "table": table},
        ).scalars().all()
    return list(rows)


def dry_run_preview(
    engine: Engine,
    spec: MappingSpec,
    *,
    sample_rows: int = 200,
    preview_rows: int = 15,
) -> dict:
    """Execute compiled SQL against temp tables only (no lock or mutation on cdm.*)."""
    avail = get_bronze_columns(engine, spec.source_table)
    sql_script = compile_bronze_to_cdm_sql(
        spec, avail, source_table=spec.source_table, row_limit=sample_rows, temp_targets=True
    )

    counts: dict[str, int] = {}
    previews: dict[str, pd.DataFrame] = {}
    with engine.begin() as conn:
        for table in _TARGET_TABLES:
            conn.exec_driver_sql(
                f"CREATE TEMP TABLE pg_temp.preview_{table} (LIKE cdm.{table}) ON COMMIT DROP"
            )
        conn.exec_driver_sql(sql_script, execution_options={"no_parameters": True})
        for table in _TARGET_TABLES:
            counts[table] = int(
                conn.exec_driver_sql(f"SELECT COUNT(*) FROM pg_temp.preview_{table}").scalar_one()
            )
            previews[table] = pd.read_sql_query(
                f"SELECT * FROM pg_temp.preview_{table} LIMIT {int(preview_rows)}", conn
            )
    return {"counts": counts, "previews": previews, "compiled_sql": sql_script}
