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
