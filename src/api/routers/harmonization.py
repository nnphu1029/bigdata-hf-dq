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

    retry_run_id: Annotated[
        str,
        Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,249}$"),
    ] | None = None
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

    from api.services.harmonization_resume_service import (
        find_reusable_snapshot,
        ResumeDiscoveryError,
    )

    client = get_airflow_client()

    conf = request.model_dump(
        mode="json",
        exclude={"retry_run_id"},
    )

    # Reconcile the same idempotency key before discovering
    # a potentially different snapshot.
    try:
        existing = client.get_dag_run(DAG_ID, run_id)
    except AirflowNotFoundError:
        existing = None
    except (AirflowError, AirflowAuthenticationError):
        raise HTTPException(
            503, "Retry with the same Idempotency-Key"
        ) from None

    if existing is not None:
        stored = existing.get("conf") or {}

        fields = (
            "source", "batch_id", "approval_id", "allow_partial",
        )

        if not request.retry_run_id:
            fields += ("attempt_id", "report_sha")

        if (
            existing.get("dag_id") != DAG_ID
            or existing.get("dag_run_id") != run_id
            or any(stored.get(k) != conf.get(k) for k in fields)
        ):
            raise HTTPException(409, "Run configuration conflict")

        result = {"run": existing, "reused": True}
        conf = stored

    else:
        if request.retry_run_id:
            if request.attempt_id or request.report_sha:
                raise HTTPException(
                    422, "Automatic retry cannot specify a snapshot"
                )

            previous = airflow_call(
                client.get_dag_run,
                DAG_ID,
                request.retry_run_id,
            )

            previous_conf = previous.get("conf") or {}

            if (
                previous.get("dag_id") != DAG_ID
                or previous.get("dag_run_id") != request.retry_run_id
                or previous.get("state") != "failed"
                or any(
                    previous_conf.get(k) != conf[k]
                    for k in ("source", "batch_id", "approval_id")
                )
            ):
                raise HTTPException(
                    409, "Previous execution is not eligible for retry"
                )

            try:
                candidate = find_reusable_snapshot(
                    request.source,
                    request.batch_id,
                    request.approval_id,
                    request.allow_partial,
                )
            except ResumeDiscoveryError as exc:
                raise HTTPException(409, str(exc)) from None
            except (ClientError, BotoCoreError):
                raise HTTPException(
                    503, "Snapshot storage unavailable"
                ) from None

            if candidate:
                conf["attempt_id"] = candidate["attempt_id"]
                conf["report_sha"] = candidate["report_sha"]

        result = airflow_call(
            client.trigger_dag,
            DAG_ID,
            run_id,
            conf,
        )

    return {
        "dag_id": DAG_ID,
        "run_id": run_id,
        "state": result["run"]["state"],
        "reused": result["reused"],
        "execution_mode": (
            "RESUME_PUBLICATION"
            if conf.get("attempt_id") and conf.get("report_sha")
            else "VALIDATE_EXISTING"
            if conf.get("attempt_id")
            else "NEW_ATTEMPT"
        ),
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


class HarmonizationResult(BaseModel):
    run_id: str
    source: Source
    batch_id: HexID
    approval_id: HexID
    attempt_id: HexID
    status: str
    partial: bool


@router.get(
    "/runs/{run_id}/result",
    response_model=HarmonizationResult,
)
def execution_result(run_id: str, response: Response):
    from api.services.harmonization_result_service import (
        get_harmonization_result,
        HarmonizationResultError,
    )

    response.headers["Cache-Control"] = "no-store"

    if not re.fullmatch(
        r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,249}", run_id
    ):
        raise HTTPException(422, "Invalid run ID")

    try:
        return airflow_call(
            get_harmonization_result,
            get_airflow_client(),
            run_id,
        )
    except HarmonizationResultError:
        raise HTTPException(
            409, "Execution result verification failed"
        ) from None


@router.get("/history/{source}/{batch_id}/{approval_id}")
def execution_history(
    source: Source,
    batch_id: HexID,
    approval_id: HexID,
    response: Response,
):
    from api.services.harmonization_history_service import (
        list_executions,
    )

    response.headers["Cache-Control"] = "no-store"

    return airflow_call(
        list_executions,
        get_airflow_client(),
        source,
        batch_id,
        approval_id,
    )
