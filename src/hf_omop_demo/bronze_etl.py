"""Map the three synthetic Bronze sources into the selected OMOP tables."""
from sqlalchemy import text

from .config_loader import load_configuration
from .db import SOURCE_ROOT, execute_sql_file, get_engine
from .gold import set_demo_revision
from .schema_spec import SCHEMA_SPEC
from .schema_validation import validate_schema


def normalize_bronze(engine=None):
    engine = engine or get_engine()
    execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")
    validate_schema(engine)
    with engine.connect() as conn:
        has_config = conn.execute(text("SELECT EXISTS (SELECT 1 FROM dq_config.measurement_definition)")).scalar_one()
    if not has_config:
        load_configuration(engine)

    tables = ", ".join(f"cdm.{name.lower()}" for name in SCHEMA_SPEC)
    mapping = (SOURCE_ROOT / "sql" / "01_bronze_to_cdm.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        conn.exec_driver_sql(f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE")
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS analytics.bronze_demo_load (
                singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton)
            )
        """)
        managed = conn.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM analytics.bronze_demo_load)").scalar_one()
        counts = {table: conn.exec_driver_sql(f"SELECT count(*) FROM cdm.{table}").scalar_one()
                  for table in (name.lower() for name in SCHEMA_SPEC)}
        if not managed and any(counts.values()):
            raise ValueError("CDM đã chứa dữ liệu ngoài demo Bronze. Hãy dùng database demo riêng.")
        conn.exec_driver_sql(f"TRUNCATE TABLE {tables}")
        conn.exec_driver_sql(mapping, execution_options={"no_parameters": True})
        set_demo_revision(conn)
        return {table: conn.exec_driver_sql(f"SELECT count(*) FROM cdm.{table}").scalar_one() for table in counts}
