"""Data Quality pipeline API."""

import hashlib
import re

from typing import Annotated

from fastapi import (
    APIRouter,
    Header,
    HTTPException,
    Response,
)
from pydantic import BaseModel, ConfigDict, Field
from botocore.exceptions import ClientError, BotoCoreError

from api.services.airflow_client import get_airflow_client
from api.routers.harmonization import airflow_call
from lakehouse.bronze_reader import get_s3_client
from lakehouse.dq_reader import DQReader
from lakehouse.dq_results_reader_v4 import DQResultsReader


router = APIRouter(
    prefix="/api/v1/pipelines/data-quality",
    tags=["Data Quality"],
)

DAG_ID = "medharmoniq_data_quality_pipeline"
PREFIX = "/api/v1/pipelines/data-quality"

HexID = Annotated[
    str,
    Field(pattern=r"^[a-f0-9]{32}$"),
]

Source = Annotated[
    str,
    Field(pattern=r"^[A-Za-z0-9_-]{1,128}$"),
]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    batch_id: HexID
    approval_id: HexID
    attempt_id: HexID
    allow_partial: bool = False


def build_run_ids(key):
    digest = hashlib.sha256(
        (DAG_ID + ":" + key).encode("utf-8")
    ).hexdigest()

    run_id = "api_dq_" + digest

    dq_run_id = hashlib.sha256(
        ("dq:" + run_id).encode("utf-8")
    ).hexdigest()[:32]

    return run_id, dq_run_id


def storage_call(fn):
    s3 = None

    try:
        s3 = get_s3_client()
        return fn(s3)

    except ClientError as exc:
        if exc.response["Error"]["Code"] in (
            "404", "NoSuchKey", "NotFound"
        ):
            raise HTTPException(
                404, "Published snapshot not found"
            ) from None

        raise HTTPException(
            503, "Storage unavailable"
        ) from None

    except BotoCoreError:
        raise HTTPException(
            503, "Storage unavailable"
        ) from None

    except (
        ValueError,
        RuntimeError,
        KeyError,
        TypeError,
    ):
        raise HTTPException(
            409, "Snapshot verification failed"
        ) from None

    finally:
        if s3 is not None:
            s3.close()


def results_url(conf):
    return (
        f"{PREFIX}/published/"
        f"{conf['source']}/"
        f"{conf['batch_id']}/"
        f"{conf['approval_id']}/"
        f"{conf['attempt_id']}/"
        f"{conf['dq_run_id']}"
        f"?allow_partial="
        f"{str(conf['allow_partial']).lower()}"
    )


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
    run_id, dq_run_id = build_run_ids(
        idempotency_key
    )

    conf = {
        **request.model_dump(mode="json"),
        "dq_run_id": dq_run_id,
    }

    # Verify Silver before consuming Spark resources.
    storage_call(
        lambda s3: DQReader(
            s3=s3,
            **conf,
        ).contract
    )

    result = airflow_call(
        get_airflow_client().trigger_dag,
        DAG_ID,
        run_id,
        conf,
    )

    return {
        "dag_id": DAG_ID,
        "run_id": run_id,
        "dq_run_id": dq_run_id,
        "state": result["run"]["state"],
        "reused": result["reused"],
        "status_url":
            f"{PREFIX}/runs/{run_id}",
        "results_url": results_url(conf),
    }


@router.get("/runs/{run_id}")
def status(run_id: str, response: Response):
    response.headers["Cache-Control"] = "no-store"

    if not re.fullmatch(
        r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,249}",
        run_id,
    ):
        raise HTTPException(422, "Invalid run ID")

    result = airflow_call(
        get_airflow_client().get_dag_run,
        DAG_ID,
        run_id,
    )

    output = {
        key: result.get(key)
        for key in (
            "dag_id",
            "dag_run_id",
            "state",
            "start_date",
            "end_date",
            "conf",
        )
    }

    conf = result.get("conf") or {}

    output["dq_run_id"] = conf.get("dq_run_id")

    required = {
        "source",
        "batch_id",
        "approval_id",
        "attempt_id",
        "dq_run_id",
        "allow_partial",
    }

    output["results_url"] = (
        results_url(conf)
        if required <= conf.keys()
        else None
    )

    return output


@router.get(
    "/published/{source}/{batch_id}/"
    "{approval_id}/{attempt_id}/{dq_run_id}"
)
def published(
    source: Source,
    batch_id: HexID,
    approval_id: HexID,
    attempt_id: HexID,
    dq_run_id: HexID,
    response: Response,
    allow_partial: bool = False,
):
    response.headers["Cache-Control"] = "no-store"

    return storage_call(
        lambda s3: DQResultsReader(
            s3=s3,
            source=source,
            batch_id=batch_id,
            approval_id=approval_id,
            attempt_id=attempt_id,
            dq_run_id=dq_run_id,
            allow_partial=allow_partial,
        ).manifest
    )


@router.get("/history/{source}/{batch_id}")
def execution_history(
    source: Source,
    batch_id: HexID,
    response: Response,
):
    from api.services.dq_history_service import list_executions

    response.headers["Cache-Control"] = "no-store"

    return airflow_call(
        list_executions,
        get_airflow_client(),
        source,
        batch_id,
    )


@router.get(
    "/input/{source}/{batch_id}/{approval_id}/{attempt_id}"
)
def verify_input(
    source: Source,
    batch_id: HexID,
    approval_id: HexID,
    attempt_id: HexID,
    response: Response,
    allow_partial: bool = False,
):
    response.headers["Cache-Control"] = "no-store"

    contract = storage_call(
        lambda s3: DQReader(
            s3=s3,
            source=source,
            batch_id=batch_id,
            approval_id=approval_id,
            attempt_id=attempt_id,
            dq_run_id="0" * 32,
            allow_partial=allow_partial,
        ).contract
    )

    return {
        "status": "VERIFIED",
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
        "attempt_id": attempt_id,
        "allow_partial": allow_partial,
        "partial": contract["partial"],
        "publication_sha256": contract["publication_sha256"],
        "input_counts": contract["tables"],
        "record_quarantine_count":
            contract["record_quarantine_count"],
    }


@router.get("/current/{source}/{batch_id}")
def current_revision(
    source: Source,
    batch_id: HexID,
    response: Response,
):
    from sqlalchemy import text
    from api.routers.correction_lifecycle import (
        database_call,
        table_exists,
    )
    from lakehouse.review_control_v4 import RUN
    from lakehouse.execution_publication_v4 import EXECUTION
    from lakehouse.recheck_ledger_v4 import LEDGER
    from lakehouse.rollback_revision_v4 import ROLLBACK

    response.headers["Cache-Control"] = "no-store"

    def query(conn):
        if not table_exists(conn, RUN):
            return {"status": "NO_REVIEW"}

        active = conn.execute(text(f"""
            SELECT correction_run_id, dq_run_id,
                   dq_manifest_sha256, status
            FROM {RUN}
            WHERE source = :source
              AND batch_id = :batch_id
              AND status <> 'CLOSED'
        """), {
            "source": source,
            "batch_id": batch_id,
        }).mappings().all()

        if not active:
            return {"status": "NO_REVIEW"}

        if len(active) != 1:
            raise HTTPException(409, "Ambiguous DQ revision")

        row = active[0]
        state = row["status"]

        if state in ("OPEN", "RELEASED"):
            return {
                "status": "VERIFIED",
                "dq_run_id": row["dq_run_id"],
                "manifest_sha256": row["dq_manifest_sha256"],
            }

        if state not in (
            "APPLIED_RECHECK_REQUIRED",
            "ROLLED_BACK_RECHECK_REQUIRED",
        ):
            return {"status": "TRANSITIONING"}

        execution = conn.execute(text(f"""
            SELECT execution_id, status
            FROM {EXECUTION}
            WHERE correction_run_id = :id
        """), {
            "id": row["correction_run_id"],
        }).mappings().one_or_none()

        if execution is None:
            return {"status": "TRANSITIONING"}

        if state == "APPLIED_RECHECK_REQUIRED":
            if execution["status"] != "APPLIED":
                return {"status": "TRANSITIONING"}

            sql = f"""
                SELECT dq_run_id, manifest_sha256
                FROM {LEDGER}
                WHERE execution_id = :id
            """
        else:
            if execution["status"] != "ROLLED_BACK":
                return {"status": "TRANSITIONING"}

            sql = f"""
                SELECT dq_run_id,
                       recheck_manifest_sha256 AS manifest_sha256
                FROM {ROLLBACK}
                WHERE execution_id = :id
                  AND status = 'VERIFIED'
            """

        verified = conn.execute(text(sql), {
            "id": execution["execution_id"],
        }).mappings().one_or_none()

        if verified is None:
            return {"status": "TRANSITIONING"}

        return {
            "status": "VERIFIED",
            **dict(verified),
        }

    return database_call(query)


@router.get(
    "/revision/{source}/{batch_id}/"
    "{approval_id}/{attempt_id}/{dq_run_id}"
)
def revision_manifest(
    source: Source,
    batch_id: HexID,
    approval_id: HexID,
    attempt_id: HexID,
    dq_run_id: HexID,
    response: Response,
    allow_partial: bool = False,
):
    from lakehouse.correction_input_resolver_v4 import (
        resolve_inputs,
    )
    from lakehouse.validation_contract_v4 import digest

    response.headers["Cache-Control"] = "no-store"

    def read(s3):
        silver, manifest, _ = resolve_inputs(
            s3,
            source=source,
            batch_id=batch_id,
            approval_id=approval_id,
            attempt_id=attempt_id,
            dq_run_id=dq_run_id,
            allow_partial=allow_partial,
        )

        if (
            manifest["status"] != "PUBLISHED"
            or manifest["publication_sha256"]
                != silver["publication_sha256"]
            or (manifest["partial"] and not allow_partial)
        ):
            raise RuntimeError("Revision verification failed")

        return {
            "manifest": manifest,
            "manifest_sha256": digest(manifest),
        }

    return storage_call(read)
