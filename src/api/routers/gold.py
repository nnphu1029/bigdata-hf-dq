from functools import partial
"""Gold pipeline API."""

import hashlib
import re

from fastapi import APIRouter, HTTPException, Response
from pydantic import (
    BaseModel, ConfigDict, Field, StrictBool,
)
from sqlalchemy import text

from api.routers.data_quality import (
    HexID, Source, storage_call,
)
from api.routers.correction_lifecycle import (
    IdempotencyKey,
    Reviewer,
    Reason,
    database_call,
    table_exists,
)
from api.routers.harmonization import airflow_call
from api.services.airflow_client import get_airflow_client

from lakehouse.silver_publication_v4 import read_json
from lakehouse.validation_contract_v4 import digest
from lakehouse.gold_release_contract_v4 import (
    build_release_plan,
)
from lakehouse.gold_manifest_v4 import read_manifest


DAG_ID = "medharmoniq_gold_pipeline"
PREFIX = "/api/v1/pipelines/gold"
RELEASE = "analytics.lakehouse_gold_release_v4"

router = APIRouter(prefix=PREFIX, tags=["Gold"])


class AssessRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    source: Source
    batch_id: HexID
    threshold: int = Field(
        default=90, ge=1, le=100, strict=True,
    )
    allow_partial: StrictBool = False


class ApproveRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    batch_id: HexID
    assessment_id: HexID
    assessment_sha256: str = Field(
        pattern=r"^[a-f0-9]{64}$",
    )
    reviewer: Reviewer
    reason: Reason
    confirmed: StrictBool

    expected_count: int = Field(gt=0, strict=True)
    expected_threshold: int = Field(
        ge=1, le=100, strict=True,
    )

    accept_partial: StrictBool = False


class ExecuteRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    release_id: HexID


def require(condition, message, status=409):

    if not condition:
        raise HTTPException(status, message)


def build_ids(mode, key):

    sha = hashlib.sha256(
        f"{DAG_ID}:{mode}:{key}".encode()
    ).hexdigest()

    return f"api_gold_{mode}_{sha}", sha[:32]


def assessment_key(batch_id, assessment_id):

    return (
        "gold_preparation_v4/"
        f"batch_id={batch_id}/"
        f"assessment_id={assessment_id}/assessment.json"
    )


def submit(mode, run_id, conf):

    result = airflow_call(
        get_airflow_client().trigger_dag,
        DAG_ID,
        run_id,
        {"mode": mode, **conf},
    )

    return {
        "dag_id": DAG_ID,
        "mode": mode,
        "run_id": run_id,
        "state": result["run"]["state"],
        "reused": result["reused"],
        "status_url": f"{PREFIX}/runs/{run_id}",
    }


def read_release(conn, release_id):

    if not table_exists(conn, RELEASE):
        raise HTTPException(404, "Release not found")

    row = conn.execute(text(f"""
        SELECT release_id, source, batch_id,
               dq_run_id, threshold, person_count,
               reviewer, status,
               manifest_key, manifest_sha256,
               created_at, finished_at
        FROM {RELEASE}
        WHERE release_id = :id
    """), {"id": release_id}).mappings().one_or_none()

    require(row is not None, "Release not found", 404)

    return dict(row)


@router.post("/assess", status_code=202)
def assess(body: AssessRequest, key: IdempotencyKey):

    run_id, assessment_id = build_ids("assess", key)

    result = submit(
        "assess", run_id,
        {
            **body.model_dump(),
            "assessment_id": assessment_id,
        },
    )

    return {
        **result,
        "assessment_id": assessment_id,
        "results_url": (
            f"{PREFIX}/assessments/"
            f"{body.batch_id}/{assessment_id}"
        ),
    }


@router.post("/approve", status_code=202)
def approve(body: ApproveRequest, key: IdempotencyKey):

    require(
        body.confirmed is True,
        "Explicit Gold confirmation required",
        422,
    )

    run_id, release_id = build_ids("approve", key)

    conf = body.model_dump()

    def preflight(s3):

        a = read_json(
            s3,
            assessment_key(
                body.batch_id,
                body.assessment_id,
            ),
            body.assessment_sha256,
        )

        require(
            a["batch_id"] == body.batch_id
            and a["assessment_id"] == body.assessment_id,
            "Assessment identity mismatch",
        )

        build_release_plan(
            a,
            release_id=release_id,
            **{
                k: v for k, v in conf.items()
                if k not in (
                    "batch_id", "assessment_id",
                )
            },
        )

    storage_call(preflight)

    return {
        **submit(
            "approve", run_id,
            {**conf, "release_id": release_id},
        ),
        "release_id": release_id,
        "release_url": f"{PREFIX}/releases/{release_id}",
    }


@router.post("/execute", status_code=202)
def execute(body: ExecuteRequest, key: IdempotencyKey):

    row = database_call(
        lambda conn: read_release(conn, body.release_id)
    )

    require(
        row["status"] in ("PLANNED", "PUBLISHED"),
        "Release not executable",
    )

    run_id, _ = build_ids("execute", key)

    return {
        **submit("execute", run_id, body.model_dump()),
        "release_id": body.release_id,
    }


@router.get("/runs/{run_id}")
def run_status(run_id: str, response: Response):

    require(
        bool(re.fullmatch(
            r"api_gold_(assess|approve|execute)_[a-f0-9]{64}",
            run_id,
        )),
        "Invalid Gold run ID",
        422,
    )

    response.headers["Cache-Control"] = "no-store"

    result = airflow_call(
        get_airflow_client().get_dag_run,
        DAG_ID,
        run_id,
    )

    return {
        key: result.get(key)
        for key in (
            "dag_id", "dag_run_id", "state",
            "start_date", "end_date",
        )
    }


@router.get("/assessments/{batch_id}/{assessment_id}")
def assessment(
    batch_id: HexID,
    assessment_id: HexID,
    response: Response,
):

    response.headers["Cache-Control"] = "no-store"

    def read(s3):

        a = read_json(
            s3, assessment_key(batch_id, assessment_id),
        )

        require(
            a["batch_id"] == batch_id
            and a["assessment_id"] == assessment_id,
            "Assessment identity mismatch",
        )

        return {
            "assessment": a,
            "assessment_sha256": digest(a),
        }

    return storage_call(read)


@router.get("/releases/{release_id}")
def release_status(release_id: HexID, response: Response):

    response.headers["Cache-Control"] = "no-store"

    return database_call(
        lambda conn: read_release(conn, release_id)
    )


@router.get("/releases/{release_id}/manifest")
def published(release_id: HexID, response: Response):

    response.headers["Cache-Control"] = "no-store"

    row = database_call(
        lambda conn: read_release(conn, release_id)
    )

    require(
        row["status"] == "PUBLISHED",
        "Release not published",
    )

    def read(s3):

        manifest = read_manifest(
            s3,
            row["manifest_key"],
            row["manifest_sha256"],
        )

        require(
            manifest["release_id"] == release_id
            and manifest["batch_id"] == row["batch_id"]
            and manifest["source"] == row["source"]
            and manifest["dq_run_id"] == row["dq_run_id"]
            and manifest["eligible_people"] == row["person_count"],
            "Release manifest mismatch",
        )

        return manifest

    return storage_call(read)


@router.get("/history/{source}/{batch_id}")
def release_history(
    source: Source,
    batch_id: HexID,
    response: Response,
    limit: int = 50,
    offset: int = 0,
):

    require(
        1 <= limit <= 100 and offset >= 0,
        "Invalid pagination",
        422,
    )

    response.headers["Cache-Control"] = "no-store"

    def read(conn):

        if not table_exists(conn, RELEASE):
            return {
                "source": source,
                "batch_id": batch_id,
                "releases": [],
                "has_more": False,
            }

        rows = conn.execute(text(f"""
            SELECT release_id, source, batch_id,
                   correction_run_id, dq_run_id,
                   threshold, person_count,
                   reviewer, status,
                   manifest_key, manifest_sha256,
                   created_at, finished_at
            FROM {RELEASE}
            WHERE source = :source
              AND batch_id = :batch_id
            ORDER BY created_at DESC, release_id DESC
            LIMIT :limit OFFSET :offset
        """), {
            "source": source,
            "batch_id": batch_id,
            "limit": limit + 1,
            "offset": offset,
        }).mappings().all()

        return {
            "source": source,
            "batch_id": batch_id,
            "releases": [
                dict(row) for row in rows[:limit]
            ],
            "has_more": len(rows) > limit,
        }

    return database_call(read)


@router.get("/recovery/{source}/{batch_id}")
def recover_gold(
    source: Source,
    batch_id: HexID,
    response: Response,
):
    """Discover Gold state without mutating the pipeline."""

    response.headers["Cache-Control"] = "no-store"

    history = release_history(
        source, batch_id, response,
        limit=100, offset=0,
    )

    releases = history["releases"]

    require(
        not history["has_more"],
        "Gold release history requires reconciliation",
    )

    release_ids = {
        row["release_id"] for row in releases
    }

    client = get_airflow_client()
    active = []
    latest_assessment = None
    seen = set()

    page_size = 100
    max_pages = 10
    offset = 0
    complete = False

    for _ in range(max_pages):
        result = airflow_call(
            partial(
                client.get_authenticated,
                f"/api/v2/dags/{DAG_ID}/dagRuns",
                params={
                    "limit": page_size,
                    "offset": offset,
                    "order_by": "-run_after",
                },
            )
        )

        rows = result.get("dag_runs")
        total = result.get("total_entries")

        require(
            isinstance(rows, list)
            and type(total) is int
            and total >= 0,
            "Invalid Gold execution history",
            502,
        )

        for row in rows:
            if row.get("dag_id") != DAG_ID:
                continue

            conf = row.get("conf")

            if not isinstance(conf, dict):
                continue

            mode = conf.get("mode")
            run_id = row.get("dag_run_id")

            if mode not in ("assess", "approve", "execute"):
                continue

            if (
                not isinstance(run_id, str)
                or not re.fullmatch(
                    rf"api_gold_{mode}_[a-f0-9]{{64}}",
                    run_id,
                )
                or run_id in seen
            ):
                continue

            if mode == "assess":
                if (
                    conf.get("source") != source
                    or conf.get("batch_id") != batch_id
                ):
                    continue

            elif mode == "approve":
                if conf.get("batch_id") != batch_id:
                    continue

            elif conf.get("release_id") not in release_ids:
                continue

            seen.add(run_id)

            state = row.get("state")

            require(
                state in (
                    "queued", "running",
                    "success", "failed",
                ),
                "Unknown Gold execution state",
                502,
            )

            item = {
                "dag_id": DAG_ID,
                "run_id": run_id,
                "mode": mode,
                "state": state,
                "reused": True,
            }

            for field in ("assessment_id", "release_id"):
                value = conf.get(field)

                if value is not None:
                    require(
                        isinstance(value, str)
                        and bool(re.fullmatch(
                            r"[a-f0-9]{32}", value,
                        )),
                        "Invalid Gold recovery identity",
                        502,
                    )
                    item[field] = value

            required_id = (
                "assessment_id"
                if mode == "assess"
                else "release_id"
            )

            require(
                required_id in item,
                "Missing Gold recovery identity",
                502,
            )

            if state not in ("success", "failed"):
                active.append(item)

            if (
                mode == "assess"
                and state == "success"
                and latest_assessment is None
            ):
                latest_assessment = item

        offset += len(rows)

        if offset >= total:
            complete = True
            break

        require(
            bool(rows),
            "Incomplete Gold execution history",
            502,
        )

    return {
        "source": source,
        "batch_id": batch_id,
        "complete": complete,
        "active": active,
        "latest_assessment": latest_assessment,
        "latest_release": releases[0] if releases else None,
    }
