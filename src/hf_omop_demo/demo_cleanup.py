"""Clear the known demo stores without dropping schemas or cascading."""
from .schema_spec import SCHEMA_SPEC


DEMO_TABLES = (
    "bronze.raw_source",
    "bronze.hospital_a", "bronze.hospital_b", "bronze.hospital_c",
    "eval.clean_truth", "eval.ground_truth",
    "silver.stg_records", "silver.care_site", "silver.person", "silver.visit_occurrence",
    "silver.condition_occurrence", "silver.measurement", "silver.observation", "silver.death",
    "analytics.cdm_correction_issue", "analytics.cdm_correction",
    "analytics.source_upload", "analytics.harmonization_run",
    "gold.releases", "gold.person", "gold.visit_occurrence", "gold.condition_occurrence",
    "gold.measurement", "gold.observation", "gold.death", "gold.omop_release",
    *(f"gold.omop_{table}" for table in SCHEMA_SPEC),
)


def clear_demo_stores(engine):
    with engine.begin() as conn:
        def existing(names):
            return [name for name in names if conn.exec_driver_sql(
                "SELECT to_regclass(%s) IS NOT NULL", (name,)
            ).scalar_one()]

        cdm_tables = existing(f"cdm.{table}" for table in SCHEMA_SPEC)
        if cdm_tables:
            conn.exec_driver_sql(f"LOCK TABLE {', '.join(cdm_tables)} IN ACCESS EXCLUSIVE MODE")
        marker = existing(["analytics.bronze_demo_load"])
        has_demo_marker = bool(marker) and conn.exec_driver_sql(
            "SELECT EXISTS (SELECT 1 FROM analytics.bronze_demo_load)"
        ).scalar_one()
        if not has_demo_marker and any(conn.exec_driver_sql(
            f"SELECT EXISTS (SELECT 1 FROM {table})"
        ).scalar_one() for table in cdm_tables):
            raise ValueError("CDM chứa dữ liệu chưa được đánh dấu là dữ liệu demo.")

        tables = existing(DEMO_TABLES) + cdm_tables
        if tables:
            conn.exec_driver_sql(f"TRUNCATE TABLE {', '.join(tables)} RESTART IDENTITY")
        if marker:
            conn.exec_driver_sql("DELETE FROM analytics.bronze_demo_load")
