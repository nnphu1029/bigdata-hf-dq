"""Load controlled measurement definitions and unit mappings outside OMOP CDM.

Production use is intentionally non-destructive: configuration is inserted
only when both operational mapping tables are empty. Synthetic demo reset is
an explicit separate code path guarded by ALLOW_DEMO_RESET.
"""
from __future__ import annotations

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .db import ROOT


def read_configuration_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read CSV configuration and coerce nullable IDs to integer-or-NULL."""
    definitions = pd.read_csv(ROOT / "config" / "measurement_definitions.csv")
    unit_map = pd.read_csv(ROOT / "config" / "unit_mapping.csv")

    # pandas normally represents nullable integer columns as floats. Convert
    # those values before SQLAlchemy sends them to PostgreSQL INTEGER columns.
    for frame, columns in (
        (definitions, ["measurement_concept_id"]),
        (unit_map, ["measurement_concept_id", "unit_concept_id"]),
    ):
        for column in columns:
            values = pd.to_numeric(frame[column], errors="coerce")
            frame[column] = values.map(
                lambda value: int(value) if pd.notna(value) else None
            )

    # Empty CSV cells become SQL NULL; booleans and conversion factors retain
    # their inferred types so PostgreSQL does not receive the strings "True".
    definitions = definitions.astype(object).where(pd.notna(definitions), None)
    unit_map = unit_map.astype(object).where(pd.notna(unit_map), None)
    return definitions, unit_map


def load_configuration(engine: Engine, *, replace_existing: bool = False) -> None:
    """Load mappings; replacement is reserved for the protected demo seed."""
    definitions, unit_map = read_configuration_frames()

    with engine.begin() as connection:
        definition_count = int(connection.execute(text(
            "SELECT COUNT(*) FROM dq_config.measurement_definition"
        )).scalar_one())
        mapping_count = int(connection.execute(text(
            "SELECT COUNT(*) FROM dq_config.measurement_unit_map"
        )).scalar_one())

        if replace_existing:
            # Only seed_demo() calls this mode, after explicit reset opt-in.
            connection.execute(text(
                "TRUNCATE TABLE dq_config.measurement_unit_map, "
                "dq_config.measurement_definition RESTART IDENTITY"
            ))
        elif definition_count or mapping_count:
            raise RuntimeError(
                "dq_config tables are not empty. Refusing to overwrite approved "
                "measurement configuration; use the governed configuration "
                "migration process instead."
            )

        # Insert both files in the same transaction so a partial configuration
        # is rolled back if either CSV conflicts with the database constraints.
        definitions.to_sql(
            "measurement_definition", connection, schema="dq_config", if_exists="append",
            index=False, chunksize=500, method="multi",
        )
        unit_map.to_sql(
            "measurement_unit_map", connection, schema="dq_config", if_exists="append",
            index=False, chunksize=500, method="multi",
        )
