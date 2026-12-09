"""Map Bronze sources into the selected OMOP CDM 5.4 tables."""
from __future__ import annotations

import json
import uuid

from sqlalchemy import text

from .config_loader import load_configuration
from .db import SOURCE_ROOT, execute_sql_file, get_engine
from .gold import set_demo_revision
from .schema_spec import SCHEMA_SPEC
from .schema_validation import validate_schema


def _prepare_cdm_targets(engine) -> list[str]:
    execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")
    validate_schema(engine)
    with engine.connect() as conn:
        has_config = conn.execute(text("SELECT EXISTS (SELECT 1 FROM dq_config.measurement_definition)")).scalar_one()
    if not has_config:
        load_configuration(engine)
    return [name.lower() for name in SCHEMA_SPEC]


def normalize_bronze(engine=None):
    """Legacy fixed mapping from the three hospital_* tables into cdm.*."""
    engine = engine or get_engine()
    table_names = _prepare_cdm_targets(engine)
    tables = ", ".join(f"cdm.{name}" for name in table_names)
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
                  for table in table_names}
        if not managed and any(counts.values()):
            raise ValueError("CDM đã chứa dữ liệu ngoài demo Bronze. Hãy dùng database demo riêng.")
        conn.exec_driver_sql(f"TRUNCATE TABLE {tables}")
        conn.exec_driver_sql(mapping, execution_options={"no_parameters": True})
        set_demo_revision(conn)
        return {table: conn.exec_driver_sql(f"SELECT count(*) FROM cdm.{table}").scalar_one() for table in counts}


def normalize_from_mapping(spec, engine=None, *, reviewer: str = "steward") -> dict:
    """Compile a reviewed MappingSpec, execute Bronze -> CDM ETL, and update demo revision."""
    from agent.harmonizer.sql_compiler import compile_bronze_to_cdm_sql, get_bronze_columns

    engine = engine or get_engine()
    table_names = _prepare_cdm_targets(engine)
    tables = ", ".join(f"cdm.{name}" for name in table_names)
    available_cols = get_bronze_columns(engine, spec.source_table)
    compiled_sql = compile_bronze_to_cdm_sql(spec, available_cols, source_table=spec.source_table)
    harmonization_id = str(uuid.uuid4())

    with engine.begin() as conn:
        conn.exec_driver_sql(f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE")
        conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS analytics.bronze_demo_load (
                singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton)
            )
        """)
        managed = conn.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM analytics.bronze_demo_load)").scalar_one()
        existing_counts = {
            table: conn.exec_driver_sql(f"SELECT count(*) FROM cdm.{table}").scalar_one()
            for table in table_names
        }
        if not managed and any(existing_counts.values()):
            raise ValueError("CDM đã chứa dữ liệu ngoài demo Bronze. Hãy dùng database demo riêng.")

        conn.exec_driver_sql(f"TRUNCATE TABLE {tables}")
        conn.exec_driver_sql(compiled_sql, execution_options={"no_parameters": True})
        set_demo_revision(conn)
        cdm_counts = {
            table: int(conn.exec_driver_sql(f"SELECT count(*) FROM cdm.{table}").scalar_one())
            for table in table_names
        }
        conn.execute(
            text("""
                INSERT INTO analytics.harmonization_run (
                    harmonization_id, source_name, source_table, mode,
                    system1_backend, system2_backend, reviewer,
                    mapping_spec_json, metrics_json, cdm_counts_json, status
                ) VALUES (
                    :harmonization_id, :source_name, :source_table, :mode,
                    :system1_backend, :system2_backend, :reviewer,
                    :mapping_spec_json, :metrics_json, :cdm_counts_json, 'APPLIED'
                )
            """),
            {
                "harmonization_id": harmonization_id,
                "source_name": spec.source_name,
                "source_table": spec.source_table,
                "mode": spec.metrics.mode,
                "system1_backend": spec.metrics.system1_backend,
                "system2_backend": spec.metrics.system2_backend,
                "reviewer": reviewer,
                "mapping_spec_json": spec.model_dump_json(),
                "metrics_json": spec.metrics.model_dump_json(),
                "cdm_counts_json": json.dumps(cdm_counts),
            },
        )
        return cdm_counts
