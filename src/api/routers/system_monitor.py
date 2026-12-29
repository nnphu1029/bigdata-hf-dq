from fastapi import APIRouter, Query

from api.services.system_resources import (
    get_system_resources,
)


router = APIRouter(
    prefix="/api/v1/system",
    tags=["System Monitoring"],
)


@router.get("/resources")
def resources():
    return get_system_resources()


@router.get("/health")
def health():
    from api.services.system_health import get_system_health
    return get_system_health()


@router.get("/activity")
def activity():
    from api.services.system_activity import get_system_activity
    return get_system_activity()


@router.get("/jobs")
def jobs():
    from api.services.system_activity import get_system_activity
    data = get_system_activity()
    return {
        key: value
        for key, value in data.items()
        if key != "events"
    }


@router.get("/tasks")
def tasks(dag_id: str, run_id: str):
    from api.services.system_logs import fetch_tasks
    return fetch_tasks(dag_id, run_id)


@router.get("/logs")
def logs(
    dag_id: str,
    run_id: str,
    task_id: str,
    attempt: int = Query(default=1, ge=1),
    token: str | None = Query(
        default=None, max_length=16384,
    ),
    offset: int = Query(
        default=0, ge=0, le=1000000,
    ),
):
    from api.services.system_logs import fetch_logs
    return fetch_logs(
        dag_id, run_id, task_id, attempt,
        token=token, offset=offset,
    )
