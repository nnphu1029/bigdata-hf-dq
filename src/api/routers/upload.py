import logging

from typing import Annotated

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    UploadFile,
    status
)

from api.services.upload_service import upload_files


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["Upload"]
)


@router.post(
    "/uploads",
    status_code=status.HTTP_201_CREATED
)
def create_upload(
    source: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File()]
):
    try:
        return upload_files(
            source=source,
            files=files
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        ) from exc

    except Exception as exc:
        logger.exception("Upload failed")

        raise HTTPException(
            status_code=500,
            detail="Upload failed"
        ) from exc
