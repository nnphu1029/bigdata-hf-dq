"""Read-only batch deletion eligibility checks."""

from sqlalchemy import text

from hf_omop_demo.db import get_engine
from lakehouse import landing, bronze
from api.services.airflow_client import get_airflow_client

TABLES = (
    "analytics.lakehouse_gold_release_v4",
    "analytics.lakehouse_review_run_v4",
    "dq_serving.runs",
)

DAGS = (
    "medharmoniq_ingestion_pipeline",
    "medharmoniq_bronze_pipeline",
    "medharmoniq_mapping_pipeline",
    "medharmoniq_harmonization_pipeline",
    "medharmoniq_data_quality_pipeline",
    "medharmoniq_correction_pipeline",
    "medharmoniq_manual_review_pipeline",
    "medharmoniq_correction_proposal_pipeline",
    "medharmoniq_correction_lifecycle_pipeline",
    "medharmoniq_gold_pipeline",
)


def build_delete_plan(source, batch_id):
    prefix = landing.batch_prefix(source, batch_id)
    blockers = []
    dependencies = {}

    s3 = landing.get_s3_client()

    try:
        if not landing.batch_ready(s3, source, batch_id):
            return None

        manifest = landing.read_manifest(
            s3, source, batch_id
        )

        has_bronze = bool(s3.list_objects_v2(
            Bucket=bronze.BUCKET,
            Prefix=bronze.batch_prefix(source, batch_id),
            MaxKeys=1,
        ).get("Contents"))

        dependencies["bronze"] = has_bronze

        if has_bronze:
            blockers.append("PROCESSED_BATCH")

    finally:
        s3.close()

    engine = get_engine()

    try:
        with engine.connect() as conn:
            for table in TABLES:
                exists = conn.execute(
                    text("SELECT to_regclass(:name)"),
                    {"name": table},
                ).scalar_one()

                if exists is None:
                    dependencies[table] = False
                    continue

                found = conn.execute(text(f"""
                    SELECT EXISTS (
                        SELECT 1 FROM {table}
                        WHERE batch_id = :batch_id
                    )
                """), {
                    "batch_id": batch_id,
                }).scalar_one()

                dependencies[table] = bool(found)

                if found:
                    blockers.append(
                        f"DEPENDENCY:{table}"
                    )
    finally:
        engine.dispose()

    client = get_airflow_client()
    active_runs = []

    for dag_id in DAGS:
        result = client.get_authenticated(
            f"/api/v2/dags/{dag_id}/dagRuns",
            params={
                "limit": 100,
                "state": ["queued", "running"],
            },
        )

        runs = result["dag_runs"]
        total = result["total_entries"]

        if (
            not isinstance(runs, list)
            or type(total) is not int
            or total != len(runs)
        ):
            raise RuntimeError(
                "Incomplete Airflow state"
            )

        for run in runs:
            # Conservative: any active pipeline blocks
            # deletion until batch identity is verified.
            if run.get("state") not in (
                "success", "failed"
            ):
                active_runs.append({
                    "dag_id": dag_id,
                    "run_id": run["dag_run_id"],
                    "state": run["state"],
                })

    if active_runs:
        blockers.append("ACTIVE_PIPELINE")

    return {
        "source": source,
        "batch_id": batch_id,
        "scope": "landing",
        "eligible": not blockers,
        "blockers": blockers,
        "dependencies": dependencies,
        "active_runs": active_runs,
        "landing_prefix": prefix,
        "file_count": manifest["file_count"],
        "size_bytes": sum(
            f["size_bytes"] for f in manifest["files"]
        ),
        "execution_enabled": False,
    }
