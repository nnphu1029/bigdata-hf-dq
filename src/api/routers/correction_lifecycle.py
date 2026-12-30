"""Correction lifecycle orchestration API."""

import hashlib
import re

from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Header,
    HTTPException,
    Response,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
)

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from hf_omop_demo.db import get_engine

from api.services.airflow_client import get_airflow_client
from api.routers.harmonization import airflow_call
from api.routers.data_quality import HexID

from lakehouse.review_control_v4 import RUN, DECISION


DAG_ID = "medharmoniq_correction_lifecycle_pipeline"
from api.services.correction_dispatch import trigger, status, UNIFIED_DAG

EXECUTION = "analytics.lakehouse_execution_v4"
RECHECK = "analytics.lakehouse_recheck_v4"
ROLLBACK = "analytics.lakehouse_rollback_v4"

PREFIX = "/api/v1/correction-lifecycle"

router = APIRouter(
    prefix=PREFIX,
    tags=["Correction Lifecycle"],
)

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=16,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.:-]+$",
    ),
]

Reviewer = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=128,
        pattern=r"^[^\r\n\x00]+$",
    ),
]

Reason = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=8,
        max_length=2000,
        pattern=r"^[^\r\n\x00]+$",
    ),
]


class ExecuteRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    correction_run_id: HexID
    allow_partial: bool = False


class RollbackRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    execution_id: HexID
    reviewer: Reviewer
    reason: Reason
    confirm: Literal[True]


class SuccessorRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    execution_id: HexID
    allow_partial: bool = False


def require(condition, message, status=409):

    if not condition:
        raise HTTPException(status, message)


def database_call(fn):

    engine = get_engine()

    try:

        with engine.connect() as conn:
            return fn(conn)

    except SQLAlchemyError as exc:

        raise HTTPException(
            503,
            "Lifecycle metadata unavailable",
        ) from exc

    finally:

        engine.dispose()


def table_exists(conn, table):

    return conn.execute(text("""
        SELECT to_regclass(:name)
    """), {"name": table}).scalar_one() is not None


def build_run_id(mode, key):

    digest = hashlib.sha256(
        f"{DAG_ID}:{mode}:{key}".encode()
    ).hexdigest()

    return f"api_lifecycle_{mode}_{digest}"


def read_execution(conn, execution_id):

    if not table_exists(conn, EXECUTION):
        return None

    row = conn.execute(text(f"""
        SELECT e.execution_id,
               e.correction_run_id,
               e.proposal_id,
               e.operation_count,
               e.status,
               e.created_at,
               e.started_at,
               e.finished_at,
               e.result_manifest_sha256,
               r.status AS run_status
        FROM {EXECUTION} e
        JOIN {RUN} r USING (correction_run_id)
        WHERE e.execution_id = :id
    """), {"id": execution_id}).mappings().first()

    return dict(row) if row else None


def read_related(conn, table, execution_id):

    if not table_exists(conn, table):
        return None

    columns = {
        RECHECK: (
            "dq_run_id, manifest_sha256, "
            "comparison_sha256, verified_at"
        ),
        ROLLBACK: (
            "rollback_id, status, "
            "manifest_sha256, created_at"
        ),
    }[table]

    row = conn.execute(text(f"""
        SELECT {columns}
        FROM {table}
        WHERE execution_id = :id
    """), {"id": execution_id}).mappings().first()

    return dict(row) if row else None


def execution_details(conn, execution_id):

    execution = read_execution(conn, execution_id)

    require(
        execution is not None,
        "Execution not found",
        404,
    )

    return {
        "execution": execution,
        "recheck": read_related(
            conn, RECHECK, execution_id
        ),
        "rollback": read_related(
            conn, ROLLBACK, execution_id
        ),
    }


def check_execute(conn, run_id):

    row = conn.execute(text(f"""
        SELECT status
        FROM {RUN}
        WHERE correction_run_id = :id
    """), {"id": run_id}).mappings().first()

    require(
        row is not None,
        "Correction run not found",
        404,
    )

    require(
        row["status"] in (
            "OPEN",
            "EXECUTION_PLANNED",
        ),
        "Correction run not executable",
    )

    approved = conn.execute(text(f"""
        SELECT COUNT(*)
        FROM {DECISION}
        WHERE correction_run_id = :id
          AND decision = 'approved_pending_apply'
    """), {"id": run_id}).scalar_one()

    require(
        approved == 1,
        "Exactly one approved proposal required",
    )


def check_rollback(conn, execution_id):

    details = execution_details(conn, execution_id)
    execution = details["execution"]

    require(
        execution["status"] == "APPLIED"
        and execution["run_status"]
        == "APPLIED_RECHECK_REQUIRED",
        "Execution not eligible for rollback",
    )

    require(
        details["recheck"] is not None,
        "Verified recheck required",
    )

    require(
        details["rollback"] is None,
        "Rollback already registered",
    )


def check_successor(conn, execution_id):

    details = execution_details(conn, execution_id)
    execution = details["execution"]

    applied = (
        execution["status"] == "APPLIED"
        and execution["run_status"]
        == "APPLIED_RECHECK_REQUIRED"
        and details["recheck"] is not None
    )

    rolled_back = (
        execution["status"] == "ROLLED_BACK"
        and execution["run_status"]
        == "ROLLED_BACK_RECHECK_REQUIRED"
        and details["rollback"] is not None
        and details["rollback"]["status"] == "VERIFIED"
    )

    require(
        applied or rolled_back,
        "Verified predecessor required",
    )


def submit(mode, body, key):

    conf = {
        "mode": mode,
        **body.model_dump(),
    }

    run_id = build_run_id(mode, key)

    result = airflow_call(
        lambda dag, run, conf: trigger(get_airflow_client(), dag, run, conf, "lifecycle"),
        DAG_ID,
        run_id,
        conf,
    )

    return {
        "mode": mode,
        "run_id": run_id,
        "dag_id": result.get("run", {}).get("dag_id", UNIFIED_DAG),
        "airflow": result,
        "status_url": f"{PREFIX}/runs/{run_id}",
    }


@router.post("/execute", status_code=202)
def execute(body: ExecuteRequest, key: IdempotencyKey):

    database_call(
        lambda conn: check_execute(
            conn, body.correction_run_id
        )
    )

    return submit("execute", body, key)


@router.post("/rollback", status_code=202)
def rollback(body: RollbackRequest, key: IdempotencyKey):

    database_call(
        lambda conn: check_rollback(
            conn, body.execution_id
        )
    )

    return submit("rollback", body, key)


@router.post("/successor", status_code=202)
def successor(body: SuccessorRequest, key: IdempotencyKey):

    database_call(
        lambda conn: check_successor(
            conn, body.execution_id
        )
    )

    return submit("successor", body, key)


@router.get("/runs/{run_id}")
def run_status(run_id: str, response: Response):

    require(
        re.fullmatch(
            r"api_lifecycle_(execute|rollback|successor)_[a-f0-9]{64}",
            run_id,
        ),
        "Invalid lifecycle run ID",
        422,
    )

    response.headers["Cache-Control"] = "no-store"

    return airflow_call(
        lambda dag, run: status(get_airflow_client(), dag, run, "lifecycle"),
        DAG_ID,
        run_id,
    )


@router.get("/executions/{execution_id}")
def execution_status(
    execution_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    return database_call(
        lambda conn: execution_details(
            conn, execution_id
        )
    )


@router.get("/correction-runs/{run_id}")
def correction_run_execution(run_id: HexID, response: Response):

    from api.services.correction_lifecycle_history_service import (
        list_execution_attempts,
    )

    response.headers["Cache-Control"] = "no-store"

    def query(conn):

        row = conn.execute(text(f"""
            SELECT correction_run_id, source, batch_id,
                   dq_run_id, status
            FROM {RUN}
            WHERE correction_run_id = :id
        """), {"id": run_id}).mappings().first()

        require(
            row is not None,
            "Correction run not found",
            404,
        )

        approved = conn.execute(text(f"""
            SELECT COUNT(*)
            FROM {DECISION}
            WHERE correction_run_id = :id
              AND decision = 'approved_pending_apply'
        """), {"id": run_id}).scalar_one()

        details = {
            "execution": None,
            "recheck": None,
            "rollback": None,
        }

        if table_exists(conn, EXECUTION):

            execution_id = conn.execute(text(f"""
                SELECT execution_id
                FROM {EXECUTION}
                WHERE correction_run_id = :id
            """), {"id": run_id}).scalar_one_or_none()

            if execution_id:

                details = execution_details(
                    conn,
                    execution_id,
                )

        return {
            "correction_run": dict(row),
            "approved_count": approved,
            **details,
        }

    result = database_call(query)

    execution = result["execution"]

    attempts = airflow_call(
        list_execution_attempts,
        get_airflow_client(),
        run_id,
        execution["execution_id"] if execution else None,
    )

    return {
        **result,
        **attempts,
    }


@router.get("/executions/{execution_id}/comparison")
def correction_comparison(
    execution_id: HexID,
    response: Response,
):

    from api.routers.data_quality import storage_call
    from lakehouse.recheck_results_v4 import read_verified_recheck

    response.headers["Cache-Control"] = "no-store"

    def query(conn):

        details = execution_details(conn, execution_id)

        require(
            details["recheck"] is not None,
            "Verified DQ recheck required",
        )

        return storage_call(
            lambda s3: read_verified_recheck(
                conn,
                s3,
                execution_id,
            )
        )

    result = database_call(query)

    return {
        "status": "VERIFIED",
        "execution_id": result["execution_id"],
        "dq_run_id": result["dq_run_id"],
        "manifest_sha256": result["manifest_sha256"],
        "comparison_sha256": result["comparison_sha256"],
        "before_dq_run_id": result["before"]["dq_run_id"],
        "before": result["before"]["summary"],
        "after": result["after"]["summary"],
        "before_detector_counts": result["before"]["detector_counts"],
        "after_detector_counts": result["after"]["detector_counts"],
        "target_rule": result["comparison"]["target_rule"],
        "regressed_rules": result["comparison"]["regressed_rules"],
        "rules": result["comparison"]["rules"],
    }
