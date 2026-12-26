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
