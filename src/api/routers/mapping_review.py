"""Mapping review and approval API."""

import logging
from typing import Annotated

from fastapi import (
    APIRouter,
    Header,
    HTTPException,
    Response,
    Path,
)
from pydantic import BaseModel, ConfigDict, Field
from botocore.exceptions import ClientError, BotoCoreError

from lakehouse.bronze_reader import get_s3_client
from lakehouse.review_contract import BatchReviewRequest
from lakehouse.review_service import (
    get_dataset_review,
    StaleReviewError,
    ReviewDatasetNotFoundError,
)
from lakehouse.approval_service import submit_approval
from lakehouse.approval_recovery import ApprovalConflictError


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/mapping-review",
    tags=["Mapping Review and Approval"],
)

Source = Annotated[
    str,
    Path(pattern=r"^[A-Za-z0-9_-]{1,128}$"),
]

HexID = Annotated[
    str,
    Path(pattern=r"^[a-f0-9]{32}$"),
]

DatasetID = Annotated[
    str,
    Path(
        max_length=128,
        pattern=r"^file-[0-9]{4,}(?:-sheet-[0-9]{4,})?$",
    ),
]


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review: BatchReviewRequest
    reviewer: str = Field(min_length=1, max_length=128)
    reason_code: str = Field(min_length=1, max_length=128)


def execute(response, fn, *args, **kwargs):

    response.headers["Cache-Control"] = "no-store"
    s3 = None

    try:
        s3 = get_s3_client()
        return fn(s3, *args, **kwargs)

    except (StaleReviewError, ApprovalConflictError):
        raise HTTPException(
            409, "Review or approval conflict"
        ) from None

    except ReviewDatasetNotFoundError:
        raise HTTPException(
            404, "Dataset not found"
        ) from None

    except ClientError as exc:
        code = exc.response["Error"]["Code"]

        if code in ("404", "NoSuchKey", "NotFound"):
            raise HTTPException(
                404, "Referenced metadata not found"
            ) from None

        raise HTTPException(
            503, "Storage unavailable"
        ) from None

    except BotoCoreError:
        raise HTTPException(
            503, "Storage unavailable"
        ) from None

    except ValueError as exc:
        logger.warning(
            "Mapping review validation failed: %s",
            type(exc).__name__,
        )
        raise HTTPException(
            422, "Invalid review or approval"
        ) from None

    except Exception as exc:
        logger.error(
            "Mapping review operation failed: %s",
            type(exc).__name__,
        )
        raise HTTPException(
            500, "Mapping review operation failed"
        ) from None

    finally:
        if s3 is not None:
            s3.close()


@router.get(
    "/{source}/{batch_id}/{proposal_id}/datasets/{dataset_id}"
)
def review_dataset(
    source: Source,
    batch_id: HexID,
    proposal_id: HexID,
    dataset_id: DatasetID,
    response: Response,
):
    return execute(
        response,
        get_dataset_review,
        source,
        batch_id,
        proposal_id,
        dataset_id,
    )


@router.post("/approvals")
def approve(
    request: ApprovalRequest,
    response: Response,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=16,
            max_length=128,
        ),
    ],
):
    return execute(
        response,
        submit_approval,
        request.review,
        reviewer=request.reviewer,
        reason_code=request.reason_code,
        idempotency_key=idempotency_key,
    )


@router.get("/approvals/{source}/{batch_id}")
def approval_history(
    source: Source,
    batch_id: HexID,
    response: Response,
):
    from api.services.approval_history_service import (
        list_approvals,
    )

    return execute(
        response,
        list_approvals,
        source,
        batch_id,
    )
