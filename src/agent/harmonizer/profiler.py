"""Sample-bounded column and pairwise profiler for hospital sources."""
from __future__ import annotations

import re
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy.engine import Engine

from .models import ColumnProfile, TableProfile

_NULL_TOKENS = {"", "nan", "none", "nat", "<na>", "null", "na"}
_RE_DATE_YMD = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$")
_RE_DATE_SLASH = re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")
_RE_ICD10 = re.compile(r"^[A-TV-Z][0-9][0-9A-Z](?:\.?[0-9A-Z]{1,4})?$", re.IGNORECASE)
_RE_NUM = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_RE_NONFINITE = re.compile(r"^(?:nan|[+-]?inf(?:inity)?)$", re.IGNORECASE)
_KNOWN_UNIT_TOKENS = {
    "%", "pg/ml", "ng/l", "mg/dl", "umol/l", "µmol/l", "μmol/l",
    "mmol/l", "meq/l", "/min", "bpm", "mmhg", "demo_unmapped_unit",
}


def _clean_series_text(series: pd.Series) -> pd.Series:
    raw = series.where(series.notna(), None)
    def _norm(val: Any) -> str | None:
        if val is None or pd.isna(val):
            return None
        s = str(val).strip()
        return None if s.lower() in _NULL_TOKENS else s
    return raw.map(_norm)


def _date_pattern_rates(non_null: pd.Series) -> dict[str, float]:
    total = len(non_null)
    if total == 0:
        return {}
    ymd = float(non_null.str.match(_RE_DATE_YMD).mean())
    slash_mask = non_null.str.match(_RE_DATE_SLASH)
    slash_rate = float(slash_mask.mean())
    dmy_only = 0.0
    mdy_only = 0.0
    if slash_rate > 0:
        slash_vals = non_null[slash_mask].str.split("/", expand=True)
        p1 = pd.to_numeric(slash_vals[0], errors="coerce")
        p2 = pd.to_numeric(slash_vals[1], errors="coerce")
        dmy_only = float(((p1 > 12) & (p2 <= 12)).mean())
        mdy_only = float(((p2 > 12) & (p1 <= 12)).mean())
    return {
        "date_ymd": round(ymd, 4),
        "date_slash": round(slash_rate, 4),
        "date_dmy_only": round(dmy_only, 4),
        "date_mdy_only": round(mdy_only, 4),
    }


def _try_parse_date_series(non_null: pd.Series, pattern_rates: dict[str, float]) -> pd.Series | None:
    if pattern_rates.get("date_ymd", 0.0) >= 0.6:
        return pd.to_datetime(non_null, format="%Y-%m-%d", errors="coerce")
    if pattern_rates.get("date_slash", 0.0) >= 0.6:
        if pattern_rates.get("date_mdy_only", 0.0) > pattern_rates.get("date_dmy_only", 0.0):
            return pd.to_datetime(non_null, format="%m/%d/%Y", errors="coerce")
        return pd.to_datetime(non_null, format="%d/%m/%Y", errors="coerce")
    return None


def profile_dataframe(
    df: pd.DataFrame,
    source_name: str = "raw_source",
    *,
    sample_rows: int = 1000,
    total_row_count: int | None = None,
) -> TableProfile:
    """Profile a hospital flat DataFrame using at most `sample_rows` rows."""
    if df is None or len(df.columns) == 0:
        raise ValueError("Bảng dữ liệu không có cột để phân tích.")

    sample_df = df.head(sample_rows)
    row_count = total_row_count if total_row_count is not None else len(df)
    sample_size = len(sample_df)

    col_profiles: list[ColumnProfile] = []
    numeric_cache: dict[str, pd.Series] = {}
    date_cache: dict[str, pd.Series] = {}

    for col_name in sample_df.columns:
        cleaned = _clean_series_text(sample_df[col_name])
        non_null = cleaned.dropna()
        non_null_count = int(len(non_null))
        null_rate = round(1.0 - (non_null_count / sample_size), 4) if sample_size else 1.0
        unique_count = int(non_null.nunique()) if non_null_count else 0
        unique_ratio = round(unique_count / max(1, non_null_count), 4) if non_null_count else 0.0

        if non_null_count == 0:
            col_profiles.append(
                ColumnProfile(
                    name=str(col_name),
                    inferred_dtype="empty",
                    row_count=sample_size,
                    non_null_count=0,
                    null_rate=1.0,
                    unique_count=0,
                    unique_ratio=0.0,
                )
            )
            continue

        date_rates = _date_pattern_rates(non_null)
        icd_rate = round(float(non_null.str.match(_RE_ICD10).mean()), 4)
        unit_rate = round(float(non_null.str.lower().isin(_KNOWN_UNIT_TOKENS).mean()), 4)
        alpha_rate = round(float(non_null.str.contains(r"[A-Za-z]", regex=True).mean()), 4)

        num_mask = non_null.str.match(_RE_NUM)
        nonfinite_mask = non_null.str.match(_RE_NONFINITE)
        numeric_ratio = float((num_mask | nonfinite_mask).mean())

        regex_rates: dict[str, float] = {
            **date_rates,
            "icd10": icd_rate,
            "unit_token": unit_rate,
            "has_alpha": alpha_rate,
            "numeric_str": round(numeric_ratio, 4),
        }

        numeric_stats: dict[str, float] | None = None
        int_ratio = 0.0

        parsed_dates = _try_parse_date_series(non_null, date_rates)
        if parsed_dates is not None and float(parsed_dates.notna().mean()) >= 0.6:
            inferred_dtype = "date"
            date_cache[col_name] = parsed_dates.reindex(sample_df.index)
        elif numeric_ratio >= 0.70:
            parsed_num = pd.to_numeric(non_null.where(num_mask), errors="coerce")
            finite = parsed_num[np.isfinite(parsed_num)]
            if len(finite) > 0:
                int_ratio = round(float((np.floor(finite) == finite).mean()), 4)
                numeric_stats = {
                    "min": float(finite.min()),
                    "p05": float(finite.quantile(0.05)),
                    "median": float(finite.median()),
                    "p95": float(finite.quantile(0.95)),
                    "max": float(finite.max()),
                    "mean": float(finite.mean()),
                    "std": float(finite.std(ddof=0)),
                }
                regex_rates["year_4d"] = round(float(((finite >= 1900) & (finite <= 2030) & (np.floor(finite) == finite)).mean()), 4)
                regex_rates["negative_rate"] = round(float((finite < 0).mean()), 4)
                numeric_cache[col_name] = pd.to_numeric(cleaned, errors="coerce")
            inferred_dtype = "integer" if (int_ratio >= 0.98 and unique_count > 12) else (
                "categorical" if (unique_count <= 8 and int_ratio >= 0.98) else "numeric"
            )
            if inferred_dtype == "categorical" and numeric_stats and numeric_stats["max"] > 10:
                inferred_dtype = "integer"
        elif unique_count <= 15:
            inferred_dtype = "categorical"
        else:
            inferred_dtype = "text"

        top_values: list[str] = []
        if unique_count <= 15:
            top_values = [str(v)[:40] for v in non_null.value_counts().head(8).index.tolist()]
        sample_values = [str(v)[:40] for v in non_null.drop_duplicates().head(5).tolist()]

        col_profiles.append(
            ColumnProfile(
                name=str(col_name),
                inferred_dtype=inferred_dtype,
                row_count=sample_size,
                non_null_count=non_null_count,
                null_rate=null_rate,
                unique_count=unique_count,
                unique_ratio=unique_ratio,
                int_ratio=int_ratio,
                numeric_stats=numeric_stats,
                regex_rates=regex_rates,
                top_values=top_values,
                sample_values=sample_values,
            )
        )

    pairwise_hints = _compute_pairwise_hints(col_profiles, numeric_cache, date_cache)
    return TableProfile(
        source_name=source_name,
        row_count=row_count,
        sample_size=sample_size,
        columns=col_profiles,
        pairwise_hints=pairwise_hints,
    )


def _compute_pairwise_hints(
    profiles: list[ColumnProfile],
    numeric_cache: dict[str, pd.Series],
    date_cache: dict[str, pd.Series],
) -> dict[str, Any]:
    """Compute pairwise hints using cached NumPy arrays."""

    prof_by_name = {p.name: p for p in profiles}

    bp_pairs = []
    range_pairs = []
    date_pairs = []

    # Convert each column only once.
    numeric = {}

    for name, series in numeric_cache.items():
        values = series.to_numpy(
            dtype=np.float64,
            na_value=np.nan
        )

        valid = np.isfinite(values)

        if np.count_nonzero(valid) >= 20:
            numeric[name] = (values, valid)

    num_cols = list(numeric)

    for i, col_a in enumerate(num_cols):
        sa, valid_a = numeric[col_a]
        pa = prof_by_name[col_a]

        for col_b in num_cols[i + 1:]:
            sb, valid_b = numeric[col_b]
            pb = prof_by_name[col_b]

            valid = valid_a & valid_b
            count = int(np.count_nonzero(valid))

            if count < 20:
                continue

            va = sa[valid]
            vb = sb[valid]

            # Both rules require a strong ordering.
            a_gt_b = float(
                np.count_nonzero(va > vb) / count
            )

            b_gt_a = float(
                np.count_nonzero(vb > va) / count
            )

            if max(a_gt_b, b_gt_a) < 0.95:
                continue

            med_a = float(np.median(va))
            med_b = float(np.median(vb))

            med_min = min(med_a, med_b)
            med_max = max(med_a, med_b)

            if 50 <= med_min and med_max <= 210:

                if (
                    a_gt_b >= 0.95
                    and 0.45 <= (
                        med_b / max(1e-6, med_a)
                    ) <= 0.85
                ):
                    bp_pairs.append({
                        "higher": col_a,
                        "lower": col_b,
                        "gt_rate": round(a_gt_b, 3)
                    })

                elif (
                    b_gt_a >= 0.95
                    and 0.45 <= (
                        med_a / max(1e-6, med_b)
                    ) <= 0.85
                ):
                    bp_pairs.append({
                        "higher": col_b,
                        "lower": col_a,
                        "gt_rate": round(b_gt_a, 3)
                    })

            if (
                pa.unique_count <= 10
                and pb.unique_count <= 10
                and 0 <= med_min
                and med_max <= 120
            ):
                if b_gt_a >= 0.95:
                    range_pairs.append({
                        "low": col_a,
                        "high": col_b
                    })

                elif a_gt_b >= 0.95:
                    range_pairs.append({
                        "low": col_b,
                        "high": col_a
                    })

    # Cache date arrays and validity masks.
    dates = {}

    for name, series in date_cache.items():
        values = series.to_numpy(
            dtype="datetime64[ns]"
        )

        valid = ~np.isnat(values)

        if np.count_nonzero(valid) >= 10:
            dates[name] = (values, valid)

    date_cols = list(dates)

    for i, col_a in enumerate(date_cols):
        da, valid_a = dates[col_a]

        for col_b in date_cols[i + 1:]:
            db, valid_b = dates[col_b]

            valid = valid_a & valid_b
            count = int(np.count_nonzero(valid))

            if count < 10:
                continue

            va = da[valid]
            vb = db[valid]

            eq_rate = float(
                np.count_nonzero(va == vb) / count
            )

            if eq_rate >= 0.95:
                date_pairs.append({
                    "col_a": col_a,
                    "col_b": col_b,
                    "relation": "identical",
                    "rate": round(eq_rate, 3)
                })
                continue

            le_rate = float(
                np.count_nonzero(va <= vb) / count
            )

            if le_rate >= 0.90:
                date_pairs.append({
                    "earlier": col_a,
                    "later": col_b,
                    "relation": "ordered",
                    "rate": round(le_rate, 3)
                })
                continue

            ge_rate = float(
                np.count_nonzero(vb <= va) / count
            )

            if ge_rate >= 0.90:
                date_pairs.append({
                    "earlier": col_b,
                    "later": col_a,
                    "relation": "ordered",
                    "rate": round(ge_rate, 3)
                })

    return {
        "bp_pairs": bp_pairs,
        "range_pairs": range_pairs,
        "date_pairs": date_pairs,
    }


def profile_bronze_table(
    engine: Engine,
    table: str = "bronze.raw_source",
    source_name: str = "bronze.raw_source",
    *,
    sample_rows: int = 1000,
) -> TableProfile:
    """Profile an already-loaded PostgreSQL Bronze table in O(sample_rows) time."""
    if "." not in table:
        raise ValueError(f"Expected qualified table name schema.table, got {table!r}")
    schema, rel = table.split(".", 1)
    q_schema = f'"{schema.replace(chr(34), chr(34) * 2)}"'
    q_rel = f'"{rel.replace(chr(34), chr(34) * 2)}"'
    with engine.connect() as conn:
        total_rows = int(conn.exec_driver_sql(f"SELECT COUNT(*) FROM {q_schema}.{q_rel}").scalar_one())
        sample_df = pd.read_sql_query(f"SELECT * FROM {q_schema}.{q_rel} LIMIT {int(sample_rows)}", conn)
    return profile_dataframe(
        sample_df,
        source_name=source_name,
        sample_rows=sample_rows,
        total_row_count=total_rows,
    )
