"""Strict structural validation for the four selected OMOP CDM 5.4 tables."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

from .schema_spec import SCHEMA_SPEC


class SchemaValidationError(RuntimeError):
    """Raised when the selected clinical tables do not match the OMOP subset."""


def validate_schema(engine: Engine) -> dict:
    """Compare column names, SQL types, lengths, nullability and primary keys."""
    problems: list[str] = []
    table_summary: dict[str, dict] = {}

    with engine.connect() as connection:
        for table_name, definition in SCHEMA_SPEC.items():
            exists = connection.execute(
                text("""
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.tables
                        WHERE table_schema = 'cdm' AND table_name = :table_name
                    )
                """),
                {"table_name": table_name},
            ).scalar_one()
            if not exists:
                details = {
                    "row_count": None,
                    "column_count": 0,
                    "missing_columns": sorted(definition["columns"]),
                    "extra_columns": [],
                    "type_mismatches": [],
                    "nullable_mismatches": [],
                    "primary_key": [],
                    "expected_primary_key": [definition["primary_key"]],
                }
                table_summary[table_name] = details
                problems.append(f"{table_name}: table does not exist")
                continue

            rows = connection.execute(
                text("""
                    SELECT column_name, data_type, character_maximum_length, is_nullable
                    FROM information_schema.columns
                    WHERE table_schema = 'cdm' AND table_name = :table_name
                """),
                {"table_name": table_name},
            ).mappings().all()

            actual = {row["column_name"]: row for row in rows}
            expected_columns = definition["columns"]
            missing = sorted(set(expected_columns) - set(actual))
            extra = sorted(set(actual) - set(expected_columns))
            type_mismatches = []
            nullable_mismatches = []

            for column_name, (expected_type, expected_length, nullable) in expected_columns.items():
                row = actual.get(column_name)
                if row is None:
                    continue
                if row["data_type"] != expected_type:
                    type_mismatches.append(
                        f"{column_name}: expected {expected_type}, got {row['data_type']}"
                    )
                if expected_length is not None and row["character_maximum_length"] != expected_length:
                    type_mismatches.append(
                        f"{column_name}: expected VARCHAR({expected_length}), "
                        f"got VARCHAR({row['character_maximum_length']})"
                    )
                expected_nullable = "YES" if nullable else "NO"
                if row["is_nullable"] != expected_nullable:
                    nullable_mismatches.append(
                        f"{column_name}: expected nullable={nullable}, got {row['is_nullable']}"
                    )

            pk_rows = connection.execute(
                text("""
                    SELECT a.attname AS column_name
                    FROM pg_index i
                    JOIN pg_class t ON t.oid = i.indrelid
                    JOIN pg_namespace n ON n.oid = t.relnamespace
                    JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(i.indkey)
                    WHERE n.nspname = 'cdm' AND t.relname = :table_name AND i.indisprimary
                    ORDER BY a.attnum
                """),
                {"table_name": table_name},
            ).scalars().all()
            expected_pk = [definition["primary_key"]]
            pk_mismatch = list(pk_rows) != expected_pk

            details = {
                # Row counts are collected once by profiling.py after the
                # structural gate, avoiding a second full table scan here.
                "row_count": None,
                "column_count": len(actual),
                "missing_columns": missing,
                "extra_columns": extra,
                "type_mismatches": type_mismatches,
                "nullable_mismatches": nullable_mismatches,
                "primary_key": list(pk_rows),
                "expected_primary_key": expected_pk,
            }
            table_summary[table_name] = details

            if missing or extra or type_mismatches or nullable_mismatches or pk_mismatch:
                problems.append(f"{table_name}: {details}")

    if problems:
        raise SchemaValidationError(
            "Selected OMOP CDM 5.4 schema validation failed:\n- " + "\n- ".join(problems)
        )

    return {"passed": True, "tables": table_summary}
