import time

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Lock

from api.services.airflow_client import get_airflow_client


DAGS = {

    "medharmoniq_bronze_pipeline": "B1 Bronze",
    "medharmoniq_mapping_pipeline": "B1 Mapping",
    "medharmoniq_ingestion_pipeline": "B1 Ingestion",
    "medharmoniq_harmonization_pipeline": "B2 Harmonization",
    "medharmoniq_data_quality_pipeline": "B3 Data Quality",
    "medharmoniq_correction_pipeline": "B4 Correction",
    "medharmoniq_manual_review_pipeline": "B4 Manual",
    "medharmoniq_correction_proposal_pipeline": "B4 Proposal",
    "medharmoniq_correction_lifecycle_pipeline": "B4 Lifecycle",
    "medharmoniq_gold_pipeline": "B5 Gold",
}

ACTIVE_STATES = {"queued", "running"}

_CACHE = None
_CACHE_TIME = 0.0
_LOCK = Lock()


def fetch_dag_jobs(dag_id):
    try:
        client = get_airflow_client()
        path = f"/api/v2/dags/{dag_id}/dagRuns"

        recent = client.get_authenticated(
            path,
            params={
                "limit": 10,
                "order_by": "-start_date",
            },
        )

        active = client.get_authenticated(
            path,
            params={
                "limit": 100,
                "state": ["queued", "running"],
            },
        )

        active_runs = active.get("dag_runs", [])

        if active.get("total_entries", 0) > len(active_runs):
            raise ValueError("Active job limit exceeded")

        runs = {
            run["dag_run_id"]: run
            for run in recent.get("dag_runs", [])
        }

        runs.update({
            run["dag_run_id"]: run
            for run in active_runs
        })

        jobs = []

        for run in runs.values():
            jobs.append({
                "dag_id": dag_id,
                "run_id": run["dag_run_id"],
                "pipeline": DAGS[dag_id],
                "state": run.get("state"),
                "queued_at": run.get("queued_at"),
                "start_date": run.get("start_date"),
                "end_date": run.get("end_date"),
                "duration_seconds": run.get("duration"),
            })

        return {
            "dag_id": dag_id,
            "status": "available",
            "total_runs": recent.get("total_entries", 0),
            "jobs": jobs,
        }

    except Exception:
        return {
            "dag_id": dag_id,
            "status": "unavailable",
            "total_runs": None,
            "jobs": [],
        }


def job_timestamp(job):
    return (
        job["start_date"]
        or job["queued_at"]
        or job["end_date"]
        or ""
    )


def build_events(jobs):
    events = []

    for job in jobs:
        for field, event in (
            ("queued_at", "queued"),
            ("start_date", "started"),
            ("end_date", "finished"),
        ):
            timestamp = job.get(field)

            if not timestamp:
                continue

            events.append({
                "dag_id": job["dag_id"],
                "run_id": job["run_id"],
                "pipeline": job["pipeline"],
                "event": event,
                "state": (
                    job["state"]
                    if event == "finished"
                    else event
                ),
                "timestamp": timestamp,
            })

    return sorted(
        events,
        key=lambda item: item["timestamp"],
        reverse=True,
    )[:100]


def get_system_activity():
    global _CACHE, _CACHE_TIME

    with _LOCK:
        if _CACHE is not None:
            ttl = (
                5 if _CACHE["active_jobs"]
                or _CACHE["status"] != "available"
                else 30
            )

            if time.monotonic() - _CACHE_TIME < ttl:
                return _CACHE

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(fetch_dag_jobs, DAGS))

        jobs = [
            job
            for result in results
            for job in result["jobs"]
        ]

        jobs.sort(key=job_timestamp, reverse=True)

        active = [
            job for job in jobs
            if job["state"] in ACTIVE_STATES
        ]

        inactive = [
            job for job in jobs
            if job["state"] not in ACTIVE_STATES
        ][:50]

        selected = active + inactive

        available = sum(
            result["status"] == "available"
            for result in results
        )

        _CACHE = {
            "collected_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "status": (
                "available" if available == len(DAGS)
                else "partial" if available
                else "unavailable"
            ),
            "available_dags": available,
            "total_dags": len(DAGS),
            "total_runs": sum(
                result["total_runs"] or 0
                for result in results
            ),
            "active_jobs": len(active),
            "recent_success": sum(
                job["state"] == "success"
                for job in inactive
            ),
            "recent_failed": sum(
                job["state"] == "failed"
                for job in inactive
            ),
            "jobs": selected,
            "events": build_events(selected),
            "dag_status": [
                {
                    key: value
                    for key, value in result.items()
                    if key != "jobs"
                }
                for result in results
            ],
        }

        _CACHE_TIME = time.monotonic()
        return _CACHE
