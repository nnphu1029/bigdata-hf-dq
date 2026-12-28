"""Read-only API for synchronized DQ results."""

from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from hf_omop_demo.db import get_engine


router = APIRouter(
    prefix="/api/v1/serving",
    tags=["DQ Serving"],
)

HexID = Annotated[
    str,
    Path(pattern=r"^[0-9a-f]{32}$"),
]


@lru_cache(maxsize=1)
def serving_engine():
    return get_engine()


def read(sql, params):
    try:
        with serving_engine().connect() as conn:
            rows = conn.execute(
                text(sql), params
            ).mappings().all()

            return [dict(row) for row in rows]

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "SERVING_UNAVAILABLE",
                "message": "DQ serving database unavailable",
            },
        ) from None


def require_run(dq_run_id):
    rows = read(
        """
        SELECT dq_run_id, source, batch_id,
               approval_id, attempt_id,
               publication_sha256, manifest_sha256,
               partial, summary, detector_counts,
               synchronized_at
        FROM dq_serving.runs
        WHERE dq_run_id = :run
        """,
        {"run": dq_run_id},
    )

    if not rows:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "DQ_NOT_SYNCHRONIZED",
                "message": "DQ serving results not available",
            },
        )

    return rows[0]


@router.get("/{dq_run_id}/summary")
def summary(dq_run_id: HexID):
    return require_run(dq_run_id)


@router.get("/{dq_run_id}/findings")
def findings(
    dq_run_id: HexID,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100000),
    engine: str | None = Query(None, max_length=64),
    severity: str | None = Query(None, max_length=32),
    table_name: str | None = Query(None, max_length=64),
    group_id: str | None = Query(
        None, pattern=r"^[0-9a-f]{32}$"
    ),
    rule_id: str | None = Query(None, max_length=128),
    scope: str | None = Query(None, max_length=32),
):
    require_run(dq_run_id)

    params = {
        "run": dq_run_id,
        "limit": limit,
        "offset": offset,
    }

    clauses = ["dq_run_id = :run"]

    filters = {
        "engine": engine,
        "severity": severity,
        "table_name": table_name,
        "group_id": group_id,
        "rule_id": rule_id,
        "scope": scope,
    }

    for name, value in filters.items():
        if value is not None:
            clauses.append(f"{name} = :{name}")
            params[name] = value

    where = " AND ".join(clauses)

    total = read(
        f"""
        SELECT COUNT(*) AS total
        FROM dq_serving.findings
        WHERE {where}
        """,
        params,
    )[0]["total"]

    items = read(
        f"""
        SELECT issue_id, group_id, engine,
               category, issue_type, rule_id,
               severity, scope, table_name,
               record_id, person_id,
               event_timestamp, detected_at
        FROM dq_serving.findings
        WHERE {where}
        ORDER BY issue_id
        LIMIT :limit OFFSET :offset
        """,
        params,
    )

    return {
        "dq_run_id": dq_run_id,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


@router.get("/{dq_run_id}/findings/{issue_id}")
def finding_detail(dq_run_id: HexID, issue_id: HexID):
    rows = read(
        """
        SELECT *
        FROM dq_serving.findings
        WHERE dq_run_id = :run AND issue_id = :issue
        """,
        {"run": dq_run_id, "issue": issue_id},
    )

    if not rows:
        raise HTTPException(
            status_code=404,
            detail="DQ finding not found",
        )

    return rows[0]


@router.get("/{dq_run_id}/groups")
def groups(
    dq_run_id: HexID,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100000),
):
    require_run(dq_run_id)

    params = {
        "run": dq_run_id,
        "limit": limit,
        "offset": offset,
    }

    total = read(
        """
        SELECT COUNT(*) AS total
        FROM dq_serving.issue_groups
        WHERE dq_run_id = :run
        """,
        params,
    )[0]["total"]

    items = read(
        """
        SELECT group_id, engine, category,
               issue_type, rule_id, severity,
               table_name, issue_count,
               person_count, sample_issue_id
        FROM dq_serving.issue_groups
        WHERE dq_run_id = :run
        ORDER BY issue_count DESC, group_id
        LIMIT :limit OFFSET :offset
        """,
        params,
    )

    return {
        "dq_run_id": dq_run_id,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


@router.get("/{dq_run_id}/table-metrics")
def table_metrics(dq_run_id: HexID):
    require_run(dq_run_id)

    return {
        "dq_run_id": dq_run_id,
        "items": read(
            """
            SELECT table_name, total_records,
                   affected_records, clean_records,
                   affected_rate_pct
            FROM dq_serving.table_metrics
            WHERE dq_run_id = :run
            ORDER BY table_name
            """,
            {"run": dq_run_id},
        ),
    }
