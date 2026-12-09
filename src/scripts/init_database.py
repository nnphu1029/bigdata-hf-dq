"""Initialize the selected CDM subset and operational schemas without seeding data.

This script does not truncate, insert, update, or otherwise modify clinical
records. It creates missing schemas/tables and then validates the four-table
OMOP CDM 5.4 contract. Run it first against an isolated/staging database.
"""
from __future__ import annotations

from hf_omop_demo.db import SOURCE_ROOT, execute_sql_file, get_engine
from hf_omop_demo.schema_validation import validate_schema


def main() -> None:
    """Create idempotent DDL objects and validate the clinical table contract."""
    engine = get_engine()
    execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")
    report = validate_schema(engine)
    print("Database initialization completed; selected OMOP CDM schema passed.")
    for table_name, details in report["tables"].items():
        print(
            f"cdm.{table_name}: {details['column_count']} columns; "
            f"primary key={details['primary_key'][0]}"
        )
    print("Clinical tables were not truncated or populated by this script.")
    print("Next: load approved dq_config mappings, then run the registry ETL and DQ pipeline.")


if __name__ == "__main__":
    main()
