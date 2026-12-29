import logging

from fastapi import APIRouter, HTTPException

from api.services.batch_service import (
    get_batch,
    list_batches
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/batches",
    tags=["Batches"]
)


@router.get("")
def get_batches(source: str | None = None):
    try:
        return list_batches(source)

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        ) from exc

    except Exception as exc:
        logger.exception("Failed to list batches")
        raise HTTPException(
            status_code=500,
            detail="Failed to list batches"
        ) from exc


@router.get("/{source}/{batch_id}")
def get_batch_detail(source: str, batch_id: str):
    try:
        batch = get_batch(source, batch_id)

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        ) from exc

    except Exception as exc:
        logger.exception("Failed to read batch")
        raise HTTPException(
            status_code=500,
            detail="Failed to read batch"
        ) from exc

    if batch is None:
        raise HTTPException(
            status_code=404,
            detail="Ready batch not found"
        )

    return batch


@router.get("/{source}/{batch_id}/delete-plan")
def get_delete_plan(source: str, batch_id: str):
    from api.services.batch_delete_service import (
        build_delete_plan,
    )

    try:
        plan = build_delete_plan(source, batch_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        logger.exception("Batch delete preflight failed")
        raise HTTPException(
            503, "Unable to verify deletion safety"
        ) from exc

    if plan is None:
        raise HTTPException(404, "Ready batch not found")

    return plan


@router.post("/reset-all")
def reset_all_batches(confirm: str):
    from api.services.batch_cleanup_control import maintenance_guard
    from api.services.batch_cleanup_storage import (
        ALLOWED_BUCKETS, purge_scope,
    )
    from api.services.batch_cleanup_database import (
        purge_database,
    )
    from api.services.batch_cleanup_orchestrator import (
        reserve_cleanup,
        cancel_planned_cleanup,
        cleanup_worker_guard,
        advance_cleanup,
        mark_cleanup_failed,
        complete_cleanup,
    )
    from api.services.batch_delete_service import DAGS
    from api.services.airflow_client import get_airflow_client
    from lakehouse import landing

    if confirm != "DELETE_ALL":
        raise HTTPException(400, "Confirmation required")

    with cleanup_worker_guard():
        job_id = reserve_cleanup(
            "RESET_ALL", {"scope": "distributed"}
        )

        try:
            client = get_airflow_client()

            for dag_id in DAGS:

                dag = client.get_authenticated(
                    f"/api/v2/dags/{dag_id}"
                )
                if dag.get("is_paused") is not True:
                    raise RuntimeError("Pipeline not paused")

                result = client.get_authenticated(
                    f"/api/v2/dags/{dag_id}/dagRuns",
                    params={
                        "limit": 100,
                        "state": ["queued", "running"],
                    },
                )

                if result["total_entries"] != 0 or result["dag_runs"]:
                    raise RuntimeError("Pipeline still active")

        except Exception as exc:
            cancel_planned_cleanup(job_id)
            raise HTTPException(
                409, "Unable to confirm pipelines are idle"
            ) from exc

        try:
            advance_cleanup(
                job_id, "PLANNED", "QUIESCED",
                {"dags_paused": True}
            )

            s3 = landing.get_s3_client()
            try:
                receipts = [
                    purge_scope(
                        s3, bucket, "",
                        reset_all=True,
                        writers_quiesced=True,
                    )
                    for bucket in sorted(ALLOWED_BUCKETS)
                ]
            finally:
                s3.close()

            advance_cleanup(
                job_id, "QUIESCED", "STORAGE_CLEARED",
                {"storage": receipts}
            )

            database = purge_database(
                writers_quiesced=True
            )

            advance_cleanup(
                job_id, "STORAGE_CLEARED",
                "DATABASE_CLEARED", database
            )

            advance_cleanup(
                job_id, "DATABASE_CLEARED",
                "AIRFLOW_CLEARED",
                {"history_preserved": True}
            )

            from api.services.batch_cleanup_storage import (
                inspect_reset_all,
            )
            from api.services.batch_cleanup_database import (
                inspect_database,
            )

            if any(
                x["object_count"]
                for x in inspect_reset_all()
            ):
                raise RuntimeError("Storage not empty")

            if any(inspect_database().values()):
                raise RuntimeError("Database not empty")

            advance_cleanup(
                job_id, "AIRFLOW_CLEARED", "VERIFIED",
                {"verified_empty": True}
            )

            complete_cleanup(job_id)

            return {
                "status": "COMPLETED",
                "job_id": job_id,
                "storage": receipts,
                "database": database,
            }

        except Exception as exc:
            mark_cleanup_failed(job_id, str(exc))
            logger.exception("Reset failed")
            raise HTTPException(
                500, "Reset incomplete; maintenance retained"
            ) from exc
