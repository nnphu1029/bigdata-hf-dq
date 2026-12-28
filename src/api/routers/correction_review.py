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
