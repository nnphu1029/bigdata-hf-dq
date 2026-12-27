import hashlib
import re

from typing import Annotated
from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field, ConfigDict, model_validator
from botocore.exceptions import ClientError, BotoCoreError

from api.services.airflow_client import get_airflow_client
from api.services.airflow_auth import AirflowAuthenticationError
from api.services.airflow_errors import (
    AirflowError,
    AirflowConflictError,
    AirflowUnavailableError,
    AirflowNotFoundError,
)
from lakehouse.bronze_reader import get_s3_client
from lakehouse.silver_publication_v4 import read_published


router = APIRouter(
    prefix="/api/v1/pipelines/harmonization",
    tags=["Harmonization"],
)

DAG_ID = "medharmoniq_harmonization_pipeline"

HexID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Source = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    batch_id: HexID
    approval_id: HexID
    allow_partial: bool = False
    attempt_id: HexID | None = None
    report_sha: Annotated[
        str, Field(pattern=r"^[a-f0-9]{64}$")
    ] | None = None

    @model_validator(mode="after")
    def check_report(self):
        if self.report_sha and not self.attempt_id:
            raise ValueError("Report requires attempt_id")
        return self


def airflow_call(fn, *args):
    try:
        return fn(*args)
    except AirflowConflictError:
        raise HTTPException(409, "Run configuration conflict") from None
    except AirflowNotFoundError:
        raise HTTPException(404, "DAG or run not found") from None
    except AirflowUnavailableError:
        raise HTTPException(
            503, "Retry with the same Idempotency-Key"
        ) from None
    except (AirflowError, AirflowAuthenticationError):
        raise HTTPException(502, "Airflow request failed") from None


@router.post("", status_code=202)
def submit(
    request: Request,
    idempotency_key: Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            pattern=r"^[A-Za-z0-9_-]{16,128}$",
        ),
    ],
):
    run_id = "api_harmonization_" + hashlib.sha256(
        (DAG_ID + ":" + idempotency_key).encode()
    ).hexdigest()

    result = airflow_call(
        get_airflow_client().trigger_dag,
        DAG_ID,
        run_id,
        request.model_dump(mode="json"),
    )

    return {
        "dag_id": DAG_ID,
        "run_id": run_id,
        "state": result["run"]["state"],
        "reused": result["reused"],
        "status_url":
            f"/api/v1/pipelines/harmonization/runs/{run_id}",
    }


@router.get("/runs/{run_id}")
def status(run_id: str, response: Response):
    response.headers["Cache-Control"] = "no-store"

    if not re.fullmatch(
        r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,249}", run_id
    ):
        raise HTTPException(422, "Invalid run ID")

    result = airflow_call(
        get_airflow_client().get_dag_run,
        DAG_ID,
        run_id,
    )

    return {
        key: result.get(key)
        for key in (
            "dag_id", "dag_run_id", "state",
            "start_date", "end_date", "conf",
        )
    }


@router.get(
    "/published/{source}/{batch_id}/{approval_id}/{attempt_id}"
)
def published(
    source: Source,
    batch_id: HexID,
    approval_id: HexID,
    attempt_id: HexID,
    response: Response,
    allow_partial: bool = False,
):
    response.headers["Cache-Control"] = "no-store"
    s3 = get_s3_client()

    try:
        return read_published(
            s3, source, batch_id, approval_id,
            attempt_id, allow_partial
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] in (
            "404", "NoSuchKey", "NotFound"
        ):
            raise HTTPException(404, "Snapshot not found") from None
        raise HTTPException(503, "Storage unavailable") from None
    except BotoCoreError:
        raise HTTPException(503, "Storage unavailable") from None
    except (ValueError, RuntimeError, KeyError, TypeError):
        raise HTTPException(
            409, "Snapshot verification failed"
        ) from None
    finally:
        s3.close()
