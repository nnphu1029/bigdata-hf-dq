import re

from urllib.parse import quote

from fastapi import HTTPException

from api.services.airflow_client import get_airflow_client
from api.services.system_activity import DAGS


MAX_LINES = 200

SAFE_MESSAGES = {
    "WARN": "Pipeline warning detected",
    "ERROR": "Pipeline error detected",
    "CRITICAL": "Critical pipeline error detected",
    "PASS": "Pipeline validation passed",
    "RESULT": "Pipeline result reported",
}


def validate_run(dag_id, run_id):
    if dag_id not in DAGS:
        raise HTTPException(404, "Unknown pipeline")

    if (
        not run_id
        or len(run_id) > 250
        or any(c in run_id for c in ("/", "\\", "\n", "\r"))
        or run_id in (".", "..")
    ):
        raise HTTPException(400, "Invalid run identifier")

    return (
        f"/api/v2/dags/{dag_id}/dagRuns/"
        f"{quote(run_id, safe='')}"
    )


def fetch_tasks(dag_id, run_id):
    path = validate_run(dag_id, run_id)

    try:
        data = get_airflow_client().get_authenticated(
            f"{path}/taskInstances",
            params={"limit": 100},
        )

        tasks = data["task_instances"]

        return {
            "dag_id": dag_id,
            "run_id": run_id,
            "truncated": data.get(
                "total_entries", len(tasks)
            ) > len(tasks),
            "tasks": [
                {
                    "task_id": task["task_id"],
                    "state": task.get("state"),
                    "try_number": task.get("try_number"),
                    "map_index": task.get("map_index", -1),
                }
                for task in tasks
                if task.get("map_index", -1) == -1
            ],
        }

    except Exception:
        raise HTTPException(
            503, "Task history unavailable"
        ) from None


DIAGNOSTIC_PATTERNS = (
    ("NativeCodeLoader", "Native Hadoop library unavailable"),
    ("OutOfMemoryError", "JVM out of memory"),
    ("MemoryError", "Python process out of memory"),
    ("Connection refused", "Service connection refused"),
    ("Connection reset", "Service connection reset"),
    ("TimeoutException", "Operation timed out"),
    ("TimeoutError", "Operation timed out"),
    ("timed out", "Operation timed out"),
    ("Permission denied", "Permission denied"),
    ("AccessDenied", "Storage access denied"),
    ("FileNotFoundException", "Required file not found"),
    ("FileNotFoundError", "Required file not found"),
    ("AnalysisException", "Spark SQL analysis failed"),
    ("No space left on device", "Storage capacity exhausted"),
    ("ExecutorLostFailure", "Spark executor lost"),
    ("FetchFailedException", "Spark shuffle fetch failed"),
    ("ModuleNotFoundError", "Required Python module missing"),
    ("ValidationError", "Data validation failed"),
    ("Checksum mismatch", "Data integrity check failed"),
    ("HTTP 503", "Upstream service unavailable"),
)

LEVEL_PREFIX = re.compile(
    r"^(?:\[[^\]]{1,80}\]\s*){0,3}"
    r"\s*\[?(INFO|DEBUG|TRACE|WARN(?:ING)?|ERROR|CRITICAL|PASS|RESULT)\b",
    re.IGNORECASE,
)

SPARK_LEVEL = re.compile(
    r"^\d{2,4}[-/]\d{2}[-/]\d{2}\s+"
    r"\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s+"
    r"(INFO|DEBUG|WARN(?:ING)?|ERROR|CRITICAL)\b",
    re.IGNORECASE,
)


def iter_normalized_logs(content):

    for entry in content:
        if not isinstance(entry, dict):
            continue

        event = entry.get("event")

        if not isinstance(event, str):
            continue

        for line in event.splitlines():
            match = (
                SPARK_LEVEL.match(line.strip())
                or LEVEL_PREFIX.match(line.strip())
            )

            structured_level = str(
                entry.get("level", "")
            ).upper()

            level = (
                match.group(1).upper()
                if match else structured_level
            )

            if level == "WARNING":
                level = "WARN"

            if level not in SAFE_MESSAGES:
                continue

            message = SAFE_MESSAGES[level]

            if level in ("WARN", "ERROR", "CRITICAL"):
                lower = line.lower()

                for pattern, diagnostic in DIAGNOSTIC_PATTERNS:
                    if pattern.lower() in lower:
                        message = diagnostic
                        break

            yield {
                "level": level,
                "message": message,
            }


def normalize_logs(content, limit=MAX_LINES):
    from collections import deque

    return list(deque(
        iter_normalized_logs(content),
        maxlen=limit,
    ))


def paginate_events(content, offset=0):
    from itertools import islice

    events = list(islice(
        iter_normalized_logs(content),
        offset,
        offset + MAX_LINES + 1,
    ))

    has_more = len(events) > MAX_LINES

    return (
        events[:MAX_LINES],
        offset + MAX_LINES if has_more else None,
    )


def fetch_logs(
    dag_id, run_id, task_id, attempt,
    token=None, offset=0,
):
    path = validate_run(dag_id, run_id)

    tasks = fetch_tasks(dag_id, run_id)["tasks"]

    task = next(
        (item for item in tasks
         if item["task_id"] == task_id),
        None,
    )

    if task is None:
        raise HTTPException(404, "Unknown task")

    if (
        attempt < 1
        or attempt > (task["try_number"] or 0)
    ):
        raise HTTPException(400, "Invalid task attempt")

    log_path = (
        f"{path}/taskInstances/"
        f"{quote(task_id, safe='')}/logs/{attempt}"
    )

    try:
        params = {
            "full_content": "false",
            "map_index": -1,
        }

        if token:
            params["token"] = token

        data = get_airflow_client().get_authenticated(
            log_path,
            params=params,
        )

        events, next_offset = paginate_events(
            data["content"], offset,
        )

        upstream_token = data.get("continuation_token")

        if next_offset is not None:
            next_token = token
        else:
            next_token = upstream_token
            next_offset = 0

        has_more = (
            next_offset > 0
            or bool(next_token and next_token != token)
        )

        return {
            "dag_id": dag_id,
            "run_id": run_id,
            "task_id": task_id,
            "attempt": attempt,
            "mode": "sanitized",
            "returned_events": len(events),
            "has_more": has_more,
            "next_token": next_token if has_more else None,
            "next_offset": next_offset if has_more else 0,
            "events": events,
        }

    except Exception:
        raise HTTPException(
            503, "Technical logs unavailable"
        ) from None
