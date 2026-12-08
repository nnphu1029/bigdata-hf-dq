"""Profile row counts and NULL rates for the selected OMOP clinical tables.

One aggregate SELECT is issued per table. It calculates the table row count and
all field-level NULL counts in the same scan, rather than scanning once per
column. Identifiers are taken only from the static OMOP schema allowlist.
"""
from __future__ import annotations

import pandas as pd
from sqlalchemy.engine import Engine

from .schema_spec import SCHEMA_SPEC


def collect_data_profile(engine: Engine) -> tuple[dict[str, int], pd.DataFrame]:
    """Return exact row counts and field completeness using one scan per table."""
    counts: dict[str, int] = {}
    results: list[dict] = []

    with engine.connect() as connection:
        for table_name, table_spec in SCHEMA_SPEC.items():
            # Column names are controlled by schema_spec.py, never user input.
            count_expressions = ["COUNT(*) AS row_count"]
            for index, field_name in enumerate(table_spec["columns"]):
                count_expressions.append(
                    f'COUNT(*) FILTER (WHERE "{field_name}" IS NULL) AS missing_{index}'
                )

            query = (
                "SELECT " + ", ".join(count_expressions)
                + f' FROM cdm."{table_name}"'
            )
            row = connection.exec_driver_sql(query).mappings().one()
            row_count = int(row["row_count"])
            counts[table_name] = row_count

            for index, field_name in enumerate(table_spec["columns"]):
                missing_count = int(row[f"missing_{index}"])
                results.append({
                    "table_name": table_name.upper(),
                    "field_name": field_name,
                    "row_count": row_count,
                    "missing_count": missing_count,
                    "missing_rate": (missing_count / row_count) if row_count else 0.0,
                })

    return counts, pd.DataFrame(results)


def collect_input_counts(engine: Engine) -> dict[str, int]:
    """Compatibility wrapper returning only the table row counts."""
    counts, _ = collect_data_profile(engine)
    return counts


def collect_completeness(engine: Engine) -> pd.DataFrame:
    """Compatibility wrapper returning only the field-level NULL metrics."""
    _, metrics = collect_data_profile(engine)
    return metrics
