"""Generic single-source loader into bronze.raw_source using PostgreSQL COPY."""
from __future__ import annotations

import csv
import io
import json
import re
import uuid
from pathlib import Path

import pandas as pd

from .db import get_engine

RAW_BRONZE_SCHEMA = "bronze"
RAW_BRONZE_TABLE = "raw_source"


def sanitize_columns(columns: list[str]) -> list[str]:
    """Normalize blank or duplicate source header names into valid PostgreSQL names."""
    seen: dict[str, int] = {}
    cleaned: list[str] = []
    for index, raw_col in enumerate(columns, start=1):
        base = re.sub(r"\s+", " ", str(raw_col or "").strip())
        if not base:
            base = f"col_{index}"
        base = base[:60]
        count = seen.get(base, 0) + 1
        seen[base] = count
        name = base if count == 1 else f"{base[:54]}_{count}"
        cleaned.append(name)
    return cleaned


def _detect_csv_delimiter(sample_text: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample_text, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        return ";" if sample_text.count(";") > sample_text.count(",") else ","


def read_uploaded_file(file_bytes_or_path: bytes | str | Path, filename: str | None = None) -> pd.DataFrame:
    """Read an uploaded CSV or JSONL hospital file into a string DataFrame."""
    if isinstance(file_bytes_or_path, (str, Path)):
        path = Path(file_bytes_or_path)
        raw_bytes = path.read_bytes()
        name = filename or path.name
    else:
        raw_bytes = bytes(file_bytes_or_path)
        name = filename or "uploaded.csv"

    lower = name.lower()
    if lower.endswith((".jsonl", ".ndjson")):
        df = pd.read_json(io.BytesIO(raw_bytes), lines=True, dtype=str)
    else:
        head = raw_bytes[:8192].decode("utf-8-sig", errors="replace")
        sep = _detect_csv_delimiter(head)
        df = pd.read_csv(
            io.BytesIO(raw_bytes),
            sep=sep,
            dtype=str,
            encoding="utf-8-sig",
            keep_default_na=True,
        )

    df.columns = sanitize_columns(list(df.columns))
    return df


def _copy_dataframe_as_text(cur, schema: str, table: str, df: pd.DataFrame, chunksize: int = 100_000) -> int:
    columns = sanitize_columns(list(df.columns))
    if not columns:
        raise ValueError("Nguồn dữ liệu không có cột nào.")

    work_df = df.copy()
    work_df.columns = columns

    cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    cur.execute(f'DROP TABLE IF EXISTS "{schema}"."{table}"')
    col_defs = ", ".join(f'"{col.replace(chr(34), chr(34) * 2)}" TEXT' for col in columns)
    cur.execute(f'CREATE TABLE "{schema}"."{table}" ({col_defs})')

    total = len(work_df)
    for start in range(0, total, chunksize):
        chunk = work_df.iloc[start : start + chunksize].copy()
        for col in chunk.columns:
            series = chunk[col]
            null_mask = series.isna()
            text_vals = series.astype(str).replace({"nan": None, "None": None, "NaT": None, "<NA>": None})
            text_vals = text_vals.where(~null_mask, None)
            chunk[col] = text_vals
        buf = io.StringIO()
        chunk.to_csv(buf, index=False, header=False, na_rep="\\N")
        buf.seek(0)
        quoted_cols = ", ".join(f'"{col.replace(chr(34), chr(34) * 2)}"' for col in columns)
        cur.copy_expert(
            f'COPY "{schema}"."{table}" ({quoted_cols}) FROM STDIN WITH (FORMAT csv, NULL \'\\N\')',
            buf,
        )
    return total


def _ensure_source_upload_table(cur) -> None:
    cur.execute("CREATE SCHEMA IF NOT EXISTS analytics")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS analytics.source_upload (
            upload_id VARCHAR(36) PRIMARY KEY,
            source_name TEXT NOT NULL,
            target_table TEXT NOT NULL,
            row_count BIGINT NOT NULL,
            column_count INTEGER NOT NULL,
            columns_json TEXT NOT NULL,
            uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)


def load_single_source_dataframe(
    df: pd.DataFrame,
    source_name: str,
    engine=None,
    *,
    truth: pd.DataFrame | None = None,
    clean: pd.DataFrame | None = None,
) -> dict:
    """Load one flat hospital DataFrame into bronze.raw_source in a single transaction."""
    if df is None or df.empty:
        raise ValueError("Tập dữ liệu rỗng, không có dòng nào để nạp vào Bronze.")

    database_engine = engine or get_engine()
    upload_id = str(uuid.uuid4())
    clean_cols = sanitize_columns(list(df.columns))
    raw_conn = database_engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        row_count = _copy_dataframe_as_text(cur, RAW_BRONZE_SCHEMA, RAW_BRONZE_TABLE, df)
        if truth is not None:
            _copy_dataframe_as_text(cur, "eval", "ground_truth", truth)
        if clean is not None:
            _copy_dataframe_as_text(cur, "eval", "clean_truth", clean)

        _ensure_source_upload_table(cur)
        cur.execute(
            """
            INSERT INTO analytics.source_upload
                (upload_id, source_name, target_table, row_count, column_count, columns_json)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                upload_id,
                source_name,
                f"{RAW_BRONZE_SCHEMA}.{RAW_BRONZE_TABLE}",
                row_count,
                len(clean_cols),
                json.dumps(clean_cols, ensure_ascii=False),
            ),
        )
        raw_conn.commit()
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()

    return {
        "upload_id": upload_id,
        "source_table": f"{RAW_BRONZE_SCHEMA}.{RAW_BRONZE_TABLE}",
        "source_name": source_name,
        "row_count": row_count,
        "column_count": len(clean_cols),
        "columns": clean_cols,
    }
