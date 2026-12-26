"""Read-only mapping proposal endpoints."""

import logging

from typing import Annotated

from fastapi import (
    APIRouter,
    HTTPException,
    Path,
    Query,
    Response,
)

from api.mapping_schemas import (
    MappingProposalList,
    MappingProposalDetail,
)

from api.mapping_detail_schemas import (
    MappingDatasetDetail,
)

from api.services import mapping_proposal_service as service


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/mapping-proposals",
    tags=["Mapping Proposals"],
)


Source = Annotated[
    str,
    Path(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    ),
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


def execute_read(response, function, *args, **kwargs):

    response.headers["Cache-Control"] = "no-store"

    try:
        return function(*args, **kwargs)

    except service.ProposalInputError:
        raise HTTPException(
            status_code=422,
            detail="Invalid proposal request",
        ) from None

    except service.ProposalNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Published proposal or dataset not found",
        ) from None

    except service.ProposalIntegrityError:
        logger.error(
            "Mapping proposal integrity check failed"
        )

        raise HTTPException(
            status_code=502,
            detail="Invalid published proposal metadata",
        ) from None

    except service.ProposalStorageError:
        raise HTTPException(
            status_code=503,
            detail="Proposal storage unavailable",
            headers={"Retry-After": "5"},
        ) from None

    except Exception as exc:
        logger.error(
            "Unexpected proposal error: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve mapping proposal",
        ) from None


@router.get(
    "/{source}/{batch_id}",
    response_model=MappingProposalList,
)
def read_proposals(
    response: Response,
    source: Source,
    batch_id: HexID,
    limit: Annotated[
        int, Query(ge=1, le=50)
    ] = 20,
    cursor: Annotated[
        str | None,
        Query(pattern=r"^[a-f0-9]{32}$"),
    ] = None,
):
    return execute_read(
        response,
        service.list_proposals,
        source,
        batch_id,
        limit=limit,
        cursor=cursor,
    )


@router.get(
    "/{source}/{batch_id}/{proposal_id}",
    response_model=MappingProposalDetail,
)
def read_proposal(
    response: Response,
    source: Source,
    batch_id: HexID,
    proposal_id: HexID,
):
    return execute_read(
        response,
        service.get_proposal,
        source,
        batch_id,
        proposal_id,
    )


@router.get(
    "/{source}/{batch_id}/{proposal_id}/datasets/{dataset_id}",
    response_model=MappingDatasetDetail,
)
def read_dataset(
    response: Response,
    source: Source,
    batch_id: HexID,
    proposal_id: HexID,
    dataset_id: DatasetID,
):
    return execute_read(
        response,
        service.get_dataset,
        source,
        batch_id,
        proposal_id,
        dataset_id,
    )
