"""Correction proposal pipeline API."""

import hashlib
import re

from typing import Annotated

from fastapi import (
    APIRouter,
    Header,
    HTTPException,
    Response,
)

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from api.services.airflow_client import get_airflow_client

from api.routers.harmonization import airflow_call

from api.routers.data_quality import (
    HexID,
    Source,
    storage_call,
)

from hf_omop_demo.db import get_engine

from lakehouse.correction_reader_v4 import CorrectionReader

from lakehouse.review_control_v4 import RUN

from lakehouse.review_reader_v4 import (
    read_verified_proposals,
)


router = APIRouter(
    prefix="/api/v1/pipelines/correction",
    tags=["Correction"],
)

DAG_ID = "medharmoniq_correction_proposal_pipeline"
from api.services.correction_dispatch import trigger, status, UNIFIED_DAG
PREFIX = "/api/v1/pipelines/correction"


class Request(BaseModel):

    model_config = ConfigDict(extra="forbid")

    source: Source
    batch_id: HexID
    approval_id: HexID
    attempt_id: HexID
    dq_run_id: HexID
    allow_partial: bool = False


def build_run_ids(key):

    digest = hashlib.sha256(
        (DAG_ID + ":" + key).encode("utf-8")
    ).hexdigest()

    run_id = "api_correction_" + digest

    correction_run_id = hashlib.sha256(
        ("correction:" + run_id).encode("utf-8")
    ).hexdigest()[:32]

    return run_id, correction_run_id


def database_call(fn):

    engine = get_engine()

    try:

        with engine.connect() as conn:
            return fn(conn)

    except SQLAlchemyError:

        raise HTTPException(
            503, "Correction metadata unavailable"
        ) from None

    finally:
        engine.dispose()


def registered_run(correction_run_id):

    def query(conn):

        row = conn.execute(text(f"""
            SELECT *
            FROM {RUN}
            WHERE correction_run_id = :id
        """), {
            "id": correction_run_id,
        }).mappings().first()

        return dict(row) if row else None

    return database_call(query)


def active_run(source, batch_id):

    def query(conn):

        return conn.execute(text(f"""
            SELECT correction_run_id
            FROM {RUN}
            WHERE source = :source
              AND batch_id = :batch_id
              AND status <> 'CLOSED'
        """), {
            "source": source,
            "batch_id": batch_id,
        }).scalar_one_or_none()

    return database_call(query)


def results_url(correction_run_id):

    return (
        f"{PREFIX}/published/"
        f"{correction_run_id}"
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

    run_id, correction_run_id = build_run_ids(
        idempotency_key
    )

    identity = request.model_dump(mode="json")

    contract = storage_call(
        lambda s3: CorrectionReader(
            s3,
            **identity,
        ).contract
    )

    if "predecessor_execution_id" in contract:

        raise HTTPException(
            409,
            "Revision input requires successor pipeline",
        )

    current = active_run(
        request.source,
        request.batch_id,
    )

    if current is not None and current != correction_run_id:

        raise HTTPException(
            409,
            "Another active correction run exists",
        )

    conf = {
        **identity,
        "correction_run_id": correction_run_id,
    }

    result = airflow_call(
        lambda dag, run, conf: trigger(get_airflow_client(), dag, run, conf, "proposal"),
        DAG_ID,
        run_id,
        conf,
    )

    return {
        "dag_id": result.get("run", {}).get("dag_id", UNIFIED_DAG),
        "run_id": run_id,
        "correction_run_id": correction_run_id,
        "state": result["run"]["state"],
        "reused": result["reused"],
        "status_url": f"{PREFIX}/runs/{run_id}",
        "results_url": results_url(correction_run_id),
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
        lambda dag, run: status(get_airflow_client(), dag, run, "proposal"),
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

    correction_run_id = conf.get("correction_run_id")

    output["correction_run_id"] = correction_run_id

    output["results_url"] = (
        results_url(correction_run_id)
        if correction_run_id
        else None
    )

    return output


def verified_snapshot(
    correction_run_id,
    proposal_id=None,
):

    row = registered_run(correction_run_id)

    if row is None:

        raise HTTPException(
            404,
            "Correction run not registered",
        )

    snapshot = storage_call(
        lambda s3: read_verified_proposals(
            s3,
            row["manifest_key"],
            selected_proposal_id=proposal_id,
        )
    )

    for field in (
        "correction_run_id",
        "source",
        "batch_id",
        "dq_run_id",
        "manifest_sha256",
        "proposals_sha256",
        "dq_manifest_sha256",
        "silver_publication_sha256",
    ):

        if row[field] != snapshot[field]:

            raise HTTPException(
                409,
                "Correction publication identity mismatch",
            )

    return row, snapshot


@router.get("/published/{correction_run_id}")
def published(
    correction_run_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    row, snapshot = verified_snapshot(
        correction_run_id
    )

    proposals = list(
        snapshot["proposals"].values()
    )

    return {
        "correction_run_id": correction_run_id,
        "source": snapshot["source"],
        "batch_id": snapshot["batch_id"],
        "dq_run_id": snapshot["dq_run_id"],
        "status": row["status"],
        "allow_partial": snapshot["identity"]["allow_partial"],
        "manifest_sha256": snapshot["manifest_sha256"],
        "proposals_sha256": snapshot["proposals_sha256"],
        "total_proposals": len(proposals),
        "total_operations": sum(
            item["ops_count"]
            for item in proposals
        ),
        "proposals": proposals,
    }


@router.get(
    "/published/{correction_run_id}/proposals/{proposal_id}"
)
def proposal_detail(
    correction_run_id: HexID,
    proposal_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    row, snapshot = verified_snapshot(
        correction_run_id,
        proposal_id,
    )

    proposal = snapshot["selected_proposal"]

    if proposal is None:

        raise HTTPException(
            404,
            "Proposal not found",
        )

    return {
        "correction_run_id": correction_run_id,
        "status": row["status"],
        "manifest_sha256": snapshot["manifest_sha256"],
        "proposal_sha256": snapshot["proposals"][
            proposal_id
        ]["proposal_sha256"],
        "proposal": proposal,
    }


@router.get("/history/{source}/{batch_id}")
def correction_history(
    source: Source,
    batch_id: HexID,
    response: Response,
):
    from api.services.correction_history_service import (
        list_proposal_runs,
    )

    response.headers["Cache-Control"] = "no-store"

    def query(conn):
        rows = conn.execute(text(f"""
            SELECT
                correction_run_id,
                source,
                batch_id,
                dq_run_id,
                status,
                manifest_sha256,
                created_at
            FROM {RUN}
            WHERE source = :source
              AND batch_id = :batch_id
            ORDER BY created_at DESC, correction_run_id
        """), {
            "source": source,
            "batch_id": batch_id,
        }).mappings().all()

        return [dict(row) for row in rows]

    history = airflow_call(
        list_proposal_runs,
        get_airflow_client(),
        source,
        batch_id,
    )

    registered = database_call(query)

    active_registered = [
        item for item in registered
        if item["status"] != "CLOSED"
    ]

    return {
        "source": source,
        "batch_id": batch_id,
        "registered": registered,
        "active_registered": active_registered,
        "executions": history["executions"],
        "active_executions": history["active"],
        "total_registered": len(registered),
        "total_executions": history["total"],
    }
