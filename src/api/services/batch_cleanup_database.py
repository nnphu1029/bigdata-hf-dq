"""Transactional database cleanup for distributed lakehouse."""

from sqlalchemy import text
from hf_omop_demo.db import get_engine

RESET_TABLES = (
    "analytics.cdm_correction_issue",
    "analytics.cdm_correction",
    "analytics.cdm_proposal",
    "analytics.dq_run",
    "analytics.event_log",
    "analytics.harmonization_run",
    "analytics.issue_detail",
    "analytics.issue_group",
    "analytics.lakehouse_execution",
    "analytics.lakehouse_execution_v4",
    "analytics.lakehouse_gold_release",
    "analytics.lakehouse_gold_release_v4",
    "analytics.lakehouse_recheck_v4",
    "analytics.lakehouse_review",
    "analytics.lakehouse_review_decision_v4",
    "analytics.lakehouse_review_proposal_v4",
    "analytics.lakehouse_review_run_v4",
    "analytics.lakehouse_rollback",
    "analytics.lakehouse_rollback_v4",
    "analytics.quality_metric",
    "analytics.rule_run_summary",
    "analytics.source_upload",
    "analytics.stat_review_event_v4",
    "dq_serving.findings",
    "dq_serving.issue_groups",
    "dq_serving.runs",
    "dq_serving.table_metrics",
)


def validate_tables(conn):
    for table in RESET_TABLES:
        exists = conn.execute(
            text("""
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class
                    WHERE oid = to_regclass(:name)
                      AND relkind = 'r'
                )
            """),
            {"name": table},
        ).scalar_one()

        if not exists:
            raise RuntimeError(
                f"Missing or invalid cleanup table: {table}"
            )


def inspect_database():
    engine = get_engine()

    try:
        with engine.connect() as conn:
            validate_tables(conn)

            return {
                table: conn.execute(
                    text(f"SELECT COUNT(*) FROM {table}")
                ).scalar_one()
                for table in RESET_TABLES
            }
    finally:
        engine.dispose()


def purge_database(*, writers_quiesced=False):
    if not writers_quiesced:
        raise RuntimeError("Writers must be quiesced")

    engine = get_engine()

    try:
        with engine.begin() as conn:
            conn.execute(text(
                "SET LOCAL lock_timeout = '5s'"
            ))

            validate_tables(conn)

            tables = ", ".join(RESET_TABLES)

            conn.execute(text(
                f"TRUNCATE TABLE {tables} "
                "RESTART IDENTITY RESTRICT"
            ))

            for table in RESET_TABLES:
                remaining = conn.execute(text(
                    f"SELECT EXISTS (SELECT 1 FROM {table})"
                )).scalar_one()

                if remaining:
                    raise RuntimeError(
                        f"Cleanup incomplete: {table}"
                    )

        return {
            "tables_cleared": len(RESET_TABLES),
            "verified_empty": True,
        }
    finally:
        engine.dispose()
