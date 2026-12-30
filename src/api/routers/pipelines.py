import logging

from typing import Annotated

from fastapi import (
    APIRouter,
    Header,
    HTTPException,
    status,
)

from api.schemas import (
    IngestionRequest,
    IngestionResponse,
)

from api.services.ingestion_service import (
    submit_ingestion,
    IngestionBatchNotFoundError,
    IngestionPolicyError,
    IngestionPhaseError,
)

from api.services.airflow_auth import (
    AirflowAuthenticationError,
)

from api.services.airflow_errors import (
    AirflowConflictError,
    AirflowPermissionError,
    AirflowValidationError,
    AirflowTriggerUncertainError,
    AirflowUnavailableError,
    AirflowError,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/pipelines",
    tags=["Pipelines"],
)


@router.post(
    "/ingestion",
    response_model=IngestionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_ingestion(
    request: IngestionRequest,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=128,
            pattern=r"^[A-Za-z0-9_-]{16,128}$",
        ),
    ],
):
    try:
        return submit_ingestion(
            request,
            idempotency_key,
        )

    except IngestionBatchNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Ready batch not found",
        ) from None

    except IngestionPhaseError:
        raise HTTPException(
            status_code=422,
            detail="Submit Bronze and Mapping separately"
        ) from None

    except IngestionPolicyError:
        raise HTTPException(
            status_code=403,
            detail="Mapping mode disabled by server policy",
        ) from None

    except AirflowConflictError:
        raise HTTPException(
            status_code=409,
            detail=(
                "Idempotency-Key already used "
                "with a different configuration"
            ),
        ) from None

    except AirflowTriggerUncertainError:
        raise HTTPException(
            status_code=503,
            detail=(
                "Trigger outcome uncertain. "
                "Retry using the same Idempotency-Key."
            ),
            headers={"Retry-After": "5"},
        ) from None

    except AirflowUnavailableError:
        raise HTTPException(
            status_code=503,
            detail=(
                "Pipeline service temporarily unavailable. "
                "Retry using the same Idempotency-Key."
            ),
            headers={"Retry-After": "5"},
        ) from None

    except (
        AirflowAuthenticationError,
        AirflowPermissionError,
    ):
        logger.error(
            "Airflow service account authentication "
            "or authorization failed"
        )

        raise HTTPException(
            status_code=502,
            detail="Pipeline service authentication failed",
        ) from None

    except AirflowValidationError:
        logger.error(
            "Airflow rejected ingestion configuration"
        )

        raise HTTPException(
            status_code=502,
            detail="Pipeline configuration rejected",
        ) from None

    except AirflowError:
        logger.error("Airflow upstream request failed")

        raise HTTPException(
            status_code=502,
            detail="Pipeline service request failed",
        ) from None

    except Exception as exc:
        logger.error(
            "Unexpected ingestion error: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=500,
            detail="Failed to submit ingestion pipeline",
        ) from None


from fastapi import Path, Response

from api.schemas import PipelineStatusResponse

from api.services.pipeline_status_service import (
    UnsupportedPipelineError,
)

from api.services.pipeline_status_normalizer import (
    get_pipeline_status,
)

from api.services.airflow_errors import (
    AirflowNotFoundError,
)


@router.get(
    "/{dag_id}/{run_id}",
    response_model=PipelineStatusResponse,
    status_code=status.HTTP_200_OK,
)
def read_pipeline_status(
    response: Response,

    dag_id: Annotated[
        str,
        Path(
            min_length=1,
            max_length=250,
            pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,249}$",
        ),
    ],

    run_id: Annotated[
        str,
        Path(
            min_length=1,
            max_length=250,
            pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,249}$",
        ),
    ],
):
    response.headers["Cache-Control"] = "no-store"

    try:
        return get_pipeline_status(
            dag_id,
            run_id,
        )

    except UnsupportedPipelineError:
        raise HTTPException(
            status_code=404,
            detail="Pipeline not supported",
        ) from None

    except AirflowNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Pipeline run not found",
        ) from None

    except AirflowUnavailableError:
        raise HTTPException(
            status_code=503,
            detail="Pipeline service temporarily unavailable",
            headers={"Retry-After": "5"},
        ) from None

    except (
        AirflowAuthenticationError,
        AirflowPermissionError,
    ):
        logger.error(
            "Pipeline status authentication "
            "or authorization failed"
        )

        raise HTTPException(
            status_code=502,
            detail="Pipeline service authentication failed",
        ) from None

    except AirflowError:
        logger.error(
            "Pipeline status upstream request failed"
        )

        raise HTTPException(
            status_code=502,
            detail="Failed to retrieve pipeline status",
        ) from None

    except Exception as exc:
        logger.error(
            "Unexpected pipeline status error: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve pipeline status",
        ) from None


@router.get("/{dag_id}/{run_id}/task-progress")
def read_task_progress(
    dag_id: str,
    run_id: str,
    response: Response,
):
    from api.services.airflow_client import (
        get_airflow_client, validate_identifier,
    )
    from api.services.pipeline_status_normalizer import (
        normalize_state,
    )

    supported = {
        "medharmoniq_data_quality_pipeline",
        "medharmoniq_correction_pipeline",
        "medharmoniq_manual_review_pipeline",
        "medharmoniq_correction_proposal_pipeline",
        "medharmoniq_correction_lifecycle_pipeline",
        "medharmoniq_gold_pipeline",
    }

    if dag_id not in supported:
        raise HTTPException(404, "Unsupported pipeline")

    try:
        validate_identifier(run_id)
    except ValueError:
        raise HTTPException(422, "Invalid run identifier")

    response.headers["Cache-Control"] = "no-store"

    try:
        result = get_airflow_client().get_authenticated(
            f"/api/v2/dags/{dag_id}/dagRuns/"
            f"{run_id}/taskInstances",
            params={"limit": 100},
        )

        items = result.get("task_instances")

        if (
            not isinstance(items, list)
            or result.get("total_entries") != len(items)
            or result.get("next_cursor")
        ):
            raise HTTPException(502, "Incomplete task metadata")

        tasks = []
        seen = set()

        for item in items:
            task_id = item.get("task_id")

            if (
                not isinstance(task_id, str)
                or task_id in seen
                or item.get("dag_id") != dag_id
                or item.get("dag_run_id") != run_id
                or item.get("map_index") != -1
            ):
                raise HTTPException(502, "Invalid task identity")

            seen.add(task_id)

            tasks.append({
                "task_id": task_id,
                "state": normalize_state(item.get("state")),
                "duration_seconds": item.get("duration"),
            })

        return {
            "dag_id": dag_id,
            "run_id": run_id,
            "tasks": tasks,
        }

    except AirflowNotFoundError:
        raise HTTPException(404, "Pipeline run not found") from None
    except AirflowUnavailableError:
        raise HTTPException(503, "Pipeline unavailable") from None
    except AirflowError:
        raise HTTPException(502, "Task status unavailable") from None
