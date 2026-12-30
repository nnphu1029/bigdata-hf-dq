"""Human review API for immutable correction proposals."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from api.routers.data_quality import HexID, storage_call

from api.routers.correction import (
    database_call,
    registered_run,
)

from hf_omop_demo.db import get_engine

from lakehouse.review_control_v4 import (
    RUN,
    PROPOSAL,
    DECISION,
    record_agent_decision,
)


router = APIRouter(
    prefix="/api/v1/correction-review",
    tags=["Correction Review"],
)


class DecisionRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    manifest_sha256: str = Field(
        pattern=r"^[a-f0-9]{64}$",
    )

    proposal_sha256: str = Field(
        pattern=r"^[a-f0-9]{64}$",
    )

    decision: Literal[
        "approved_pending_apply",
        "rejected",
        "accepted_risk",
    ]

    reviewer: str = Field(
        min_length=1,
        max_length=128,
    )

    reason: str = Field(
        min_length=8,
        max_length=2000,
    )


def require_run(run_id):

    row = registered_run(run_id)

    if row is None:

        raise HTTPException(
            404,
            "Correction run not registered",
        )

    return row


@router.get("/{run_id}")
def review_status(
    run_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    def query(conn):

        row = conn.execute(text(f"""
            SELECT *
            FROM {RUN}
            WHERE correction_run_id = :id
            FOR SHARE
        """), {"id": run_id}).mappings().first()

        if row is None:

            raise HTTPException(
                404,
                "Correction run not registered",
            )

        rows = conn.execute(text(f"""
            SELECT
                COALESCE(d.decision, 'pending') AS status,
                COUNT(*) AS count
            FROM {PROPOSAL} p
            LEFT JOIN {DECISION} d
            USING (correction_run_id, proposal_id)
            WHERE p.correction_run_id = :id
            GROUP BY 1
        """), {"id": run_id}).all()

        counts = {
            "pending": 0,
            "approved_pending_apply": 0,
            "rejected": 0,
            "accepted_risk": 0,
        }

        counts.update(dict(rows))

        counts["total"] = sum(counts.values())

        return {
            "correction_run_id": run_id,
            "source": row["source"],
            "batch_id": row["batch_id"],
            "dq_run_id": row["dq_run_id"],
            "status": row["status"],
            "manifest_sha256": row["manifest_sha256"],
            "counts": counts,
            "review_enabled": row["status"] == "OPEN",
            "created_at": row["created_at"],
        }

    return database_call(query)


@router.get("/{run_id}/proposals")
def review_proposals(
    run_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    require_run(run_id)

    def query(conn):

        rows = conn.execute(text(f"""
            SELECT
                p.proposal_id,
                p.group_id,
                p.rule_id,
                p.origin,
                p.risk,
                p.ops_count,
                p.proposal_sha256,
                p.operations_sha256,
                COALESCE(
                    d.decision, 'pending'
                ) AS review_status,
                d.reviewer,
                d.reviewed_at
            FROM {PROPOSAL} p
            LEFT JOIN {DECISION} d
            USING (correction_run_id, proposal_id)
            WHERE p.correction_run_id = :id
            ORDER BY p.rule_id, p.proposal_id
        """), {"id": run_id}).mappings().all()

        return [dict(row) for row in rows]

    proposals = database_call(query)

    return {
        "correction_run_id": run_id,
        "total": len(proposals),
        "proposals": proposals,
    }


@router.get("/{run_id}/decisions")
def review_history(
    run_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    require_run(run_id)

    def query(conn):

        rows = conn.execute(text(f"""
            SELECT
                proposal_id,
                proposal_sha256,
                operations_sha256,
                decision,
                reviewer,
                reason,
                reviewed_at
            FROM {DECISION}
            WHERE correction_run_id = :id
            ORDER BY reviewed_at, proposal_id
        """), {"id": run_id}).mappings().all()

        return [dict(row) for row in rows]

    decisions = database_call(query)

    return {
        "correction_run_id": run_id,
        "total": len(decisions),
        "decisions": decisions,
    }


@router.post(
    "/{run_id}/proposals/{proposal_id}/decisions",
    status_code=201,
)
def submit_decision(
    run_id: HexID,
    proposal_id: HexID,
    request: DecisionRequest,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    row = require_run(run_id)

    if row["status"] != "OPEN":

        raise HTTPException(
            409,
            "Correction run blocked or requires DQ recheck",
        )

    def query(conn):

        return conn.execute(text(f"""
            SELECT origin, proposal_sha256
            FROM {PROPOSAL}
            WHERE correction_run_id = :run_id
              AND proposal_id = :proposal_id
        """), {
            "run_id": run_id,
            "proposal_id": proposal_id,
        }).mappings().first()

    proposal = database_call(query)

    if proposal is None:

        raise HTTPException(
            404,
            "Proposal not registered",
        )

    if proposal["origin"] != "agent":

        raise HTTPException(
            409,
            "Manual proposal requires manual review",
        )

    if (
        row["manifest_sha256"] != request.manifest_sha256
        or proposal["proposal_sha256"]
        != request.proposal_sha256
    ):

        raise HTTPException(
            409,
            "Proposal changed since inspection",
        )

    engine = get_engine()

    try:

        storage_call(
            lambda s3: record_agent_decision(
                engine=engine,
                s3=s3,
                manifest_key=row["manifest_key"],
                proposal_id=proposal_id,
                shown_manifest_sha256=request.manifest_sha256,
                shown_proposal_sha256=request.proposal_sha256,
                decision=request.decision,
                reviewer=request.reviewer,
                reason=request.reason,
            )
        )

    except SQLAlchemyError:

        raise HTTPException(
            503,
            "Review metadata unavailable",
        ) from None

    finally:

        engine.dispose()

    return {
        "correction_run_id": run_id,
        "proposal_id": proposal_id,
        "decision": request.decision,
        "status": "RECORDED",
        "execution_triggered": False,
    }


# Manual correction API
from api.routers.correction import verified_snapshot

from lakehouse.manual_review_v4 import (
    publish_manual_from_context,
    record_manual_decision,
)
from lakehouse.silver_publication_v4 import read_json


class ManualProposalRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    manual_id: HexID
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    context_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    value: str = Field(min_length=1, max_length=256)
    reviewer: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=8, max_length=2000)
    source_ref: str = Field(min_length=3, max_length=100)
    confirm_existing_unit: bool = Field(default=False, strict=True)


class ManualDecisionRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    proposal_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    decision: Literal["approved_pending_apply", "rejected"]
    reviewer: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=8, max_length=2000)


def manual_prefix(row, selection_id):

    root = row["manifest_key"].rsplit("/", 1)[0]

    if not root.startswith("correction_proposals_v4/"):
        raise HTTPException(409, "Invalid correction snapshot")

    return root.split("/", 1)[1] + "/selection_id=" + selection_id


def require_manual_open(row, expected_sha):

    if (
        row["status"] != "OPEN"
        or row["manifest_sha256"] != expected_sha
    ):
        raise HTTPException(409, "Correction revision changed")


@router.post(
    "/{run_id}/manual/{selection_id}/{context_id}/proposals",
    status_code=201,
)
def create_manual_proposal(
    run_id: HexID,
    selection_id: HexID,
    context_id: HexID,
    request: ManualProposalRequest,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    row, snapshot = verified_snapshot(run_id)
    require_manual_open(row, request.manifest_sha256)

    prefix = "manual_candidates_v4/" + manual_prefix(
        row, selection_id,
    )

    def publish(s3):

        metadata = publish_manual_from_context(
            s3=s3,
            snapshot=snapshot,
            selection_key=prefix + "/manifest.json",
            context_key=(
                prefix + "/contexts/context_id="
                + context_id + "/manifest.json"
            ),
            context_manifest_sha256=request.context_sha256,
            manual_id=request.manual_id,
            value=request.value,
            reviewer=request.reviewer,
            reason=request.reason,
            source_ref=request.source_ref,
            confirm_existing_unit=request.confirm_existing_unit,
        )

        manifest = read_json(
            s3,
            metadata["payload_manifest_key"],
            metadata["payload_manifest_sha256"],
        )

        return {
            **metadata,
            "manual_id": request.manual_id,
            "proposal": manifest["proposal"],
            "status": "PENDING_REVIEW",
            "execution_triggered": False,
        }

    return storage_call(publish)


@router.post(
    "/{run_id}/manual/{selection_id}/{manual_id}/decisions",
    status_code=201,
)
def decide_manual_proposal(
    run_id: HexID,
    selection_id: HexID,
    manual_id: HexID,
    request: ManualDecisionRequest,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    row = require_run(run_id)
    require_manual_open(row, request.manifest_sha256)

    key = (
        "manual_proposals_v4/"
        + manual_prefix(row, selection_id)
        + "/manual_proposal_id=" + manual_id
        + "/manifest.json"
    )

    engine = get_engine()

    try:
        storage_call(
            lambda s3: record_manual_decision(
                engine=engine,
                s3=s3,
                agent_manifest_key=row["manifest_key"],
                manual_manifest_key=key,
                shown_sha256=request.proposal_sha256,
                decision=request.decision,
                reviewer=request.reviewer,
                reason=request.reason,
            )
        )

    except SQLAlchemyError:
        raise HTTPException(
            503, "Review metadata unavailable"
        ) from None

    finally:
        engine.dispose()

    return {
        "correction_run_id": run_id,
        "proposal_id": "manual:" + manual_id,
        "decision": request.decision,
        "status": "RECORDED",
        "execution_triggered": False,
    }


import hashlib
import json

from api.services.airflow_client import get_airflow_client
from api.routers.harmonization import airflow_call
from lakehouse.correction_storage_v4 import read_json_rows
from lakehouse.validation_contract_v4 import digest


MANUAL_DAG = "medharmoniq_manual_review_pipeline"
from api.services.correction_dispatch import trigger, status, UNIFIED_DAG


class ManualSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selection_id: HexID
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ManualContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context_id: HexID
    issue_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def launch_manual_job(row, mode, selection_id, **extra):

    conf = {
        "source": row["source"],
        "batch_id": row["batch_id"],
        "correction_run_id": row["correction_run_id"],
        "mode": mode,
        "selection_id": selection_id,
        **extra,
    }

    job_id = "api_manual_" + digest(conf)

    result = airflow_call(
        lambda dag, run, conf: trigger(get_airflow_client(), dag, run, conf, "manual"),
        MANUAL_DAG,
        job_id,
        conf,
    )

    return {
        "dag_id": result.get("run", {}).get("dag_id", UNIFIED_DAG),
        "run_id": job_id,
        "state": result["run"]["state"],
        "reused": result["reused"],
        **conf,
    }


def read_manual_selection(s3, row, selection_id):

    prefix = "manual_candidates_v4/" + manual_prefix(
        row, selection_id,
    )

    key = prefix + "/manifest.json"
    selection = read_json(s3, key)

    if (
        selection["status"] != "CANDIDATES_PREPARED"
        or selection["selection_id"] != selection_id
        or selection["proposal_manifest_key"] != row["manifest_key"]
        or selection["proposal_manifest_sha256"] != row["manifest_sha256"]
        or selection["summary"]["serving_rows"]
        != selection["artifact"]["rows"]
    ):
        raise ValueError("Manual selection identity mismatch")

    s3.head_object(
        Bucket="silver",
        Key=prefix + "/serving/_SUCCESS",
    )

    return prefix, selection


@router.post("/{run_id}/manual/selections", status_code=202)
def start_manual_selection(
    run_id: HexID,
    request: ManualSelectionRequest,
):

    row = require_run(run_id)
    require_manual_open(row, request.manifest_sha256)

    return launch_manual_job(
        row, "candidates", request.selection_id,
    )


@router.get("/manual/jobs/{job_id}")
def manual_job_status(job_id: str, response: Response):

    response.headers["Cache-Control"] = "no-store"

    import re

    if not re.fullmatch(r"api_manual_[a-f0-9]{64}", job_id):
        raise HTTPException(422, "Invalid manual job ID")

    result = airflow_call(
        lambda dag, run: status(get_airflow_client(), dag, run, "manual"),
        MANUAL_DAG,
        job_id,
    )

    return {
        key: result.get(key)
        for key in ("dag_id", "dag_run_id", "state", "conf")
    }


@router.get("/{run_id}/manual/{selection_id}/candidates")
def manual_candidates(
    run_id: HexID,
    selection_id: HexID,
    response: Response,
    kind: Literal[
        "MEASUREMENT_UNIT_UNMAPPED",
        "MEASUREMENT_RESULT_MISSING",
        "MEASUREMENT_OUTSIDE_RECORDED_RANGE",
        "IQR",
    ] = "IQR",
    cursor: str | None = None,
):

    response.headers["Cache-Control"] = "no-store"
    row = require_run(run_id)

    def query(s3):

        prefix, selection = read_manual_selection(
            s3, row, selection_id,
        )

        root = prefix + "/serving/kind=" + kind + "/"

        if cursor and (
            not cursor.startswith(root)
            or not cursor.endswith(".json")
        ):
            raise ValueError("Invalid page cursor")

        args = {
            "Bucket": "silver",
            "Prefix": root,
        }

        if cursor:
            args["StartAfter"] = cursor

        keys = []

        for page in s3.get_paginator("list_objects_v2").paginate(
            **args,
            PaginationConfig={"PageSize": 16},
        ):
            for item in page.get("Contents", []):
                if item["Key"].endswith(".json"):
                    keys.append(item["Key"])

                if len(keys) == 2:
                    break

            if len(keys) == 2:
                break

        rows = []

        if keys:
            obj = s3.get_object(Bucket="silver", Key=keys[0])

            with obj["Body"] as body:
                payload = body.read(2_097_153)

            if len(payload) > 2_097_152:
                raise ValueError("Candidate page too large")

            rows = [
                {**json.loads(line), "kind": kind}
                for line in payload.splitlines()
                if line.strip()
            ]

            if len(rows) > 500:
                raise ValueError("Candidate page out of bounds")

        return {
            "selection_id": selection_id,
            "summary": selection["summary"],
            "items": rows,
            "next_cursor": keys[0] if len(keys) == 2 else None,
        }

    return storage_call(query)


@router.post("/{run_id}/manual/{selection_id}/contexts", status_code=202)
def start_manual_context(
    run_id: HexID,
    selection_id: HexID,
    request: ManualContextRequest,
):

    row = require_run(run_id)
    require_manual_open(row, request.manifest_sha256)

    storage_call(
        lambda s3: read_manual_selection(s3, row, selection_id)
    )

    return launch_manual_job(
        row,
        "context",
        selection_id,
        issue_id=request.issue_id,
        context_id=request.context_id,
    )


@router.get("/{run_id}/manual/{selection_id}/contexts/{context_id}")
def manual_context(
    run_id: HexID,
    selection_id: HexID,
    context_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"
    row = require_run(run_id)

    def query(s3):

        prefix, selection = read_manual_selection(
            s3, row, selection_id,
        )

        context_prefix = prefix + "/contexts/context_id=" + context_id

        manifest = read_json(
            s3, context_prefix + "/manifest.json",
        )

        if (
            manifest["status"] != "CONTEXT_PREPARED"
            or manifest["context_id"] != context_id
            or manifest["context_prefix"] != context_prefix
            or manifest["selection_manifest_key"]
            != prefix + "/manifest.json"
            or manifest["selection_manifest_sha256"]
            != digest(selection)
        ):
            raise ValueError("Context identity mismatch")

        rows = read_json_rows(s3, context_prefix + "/data/")

        if len(rows) != 1:
            raise ValueError("Invalid context coverage")

        payload = rows[0]["context_json"]

        if (
            hashlib.sha256(payload.encode()).hexdigest()
            != manifest["context_sha256"]
        ):
            raise ValueError("Context checksum mismatch")

        context = json.loads(payload)
        before = context["before_row"]

        return {
            "context_id": context_id,
            "context_sha256": digest(manifest),
            "candidate": context["candidate"],
            "measurement": before["measurement_source_value"],
            "current_value": before["value_as_number"],
            "current_unit": before["unit_source_value"],
            "source_context": context["source_context"],
            "allowed_units": context["unit_options"],
        }

    return storage_call(query)
