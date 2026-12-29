import os
import time

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Lock

import httpx
import psycopg2

from api.services.airflow_client import get_airflow_client
from api.services.system_resources import get_system_resources


_CACHE = None
_CACHE_TIME = 0.0
_CACHE_TTL = 30
_LOCK = Lock()


def check_service(name, probe):
    start = time.perf_counter()

    try:
        status = probe()

    except Exception:
        status = "unavailable"

    return {
        "name": name,
        "status": status,
        "latency_ms": round(
            (time.perf_counter() - start) * 1000, 2
        ),
    }


def check_postgres():
    conn = psycopg2.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        user=os.environ["POSTGRES_USER"],
        dbname=os.environ["POSTGRES_DB"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=3,
        options="-c statement_timeout=3000",
    )

    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1")
            return (
                "healthy"
                if cursor.fetchone() == (1,)
                else "degraded"
            )
    finally:
        conn.close()


def check_minio():
    endpoint = os.environ["S3_ENDPOINT_URL"].rstrip("/")

    response = httpx.get(
        endpoint + "/minio/health/live",
        timeout=3.0,
        trust_env=False,
    )

    return (
        "healthy"
        if response.status_code == 200
        else "degraded"
    )


def check_airflow():
    data = get_airflow_client().get_health()

    components = (
        "metadatabase",
        "scheduler",
    )

    states = [
        data.get(name, {}).get("status")
        for name in components
    ]

    return (
        "healthy"
        if all(state == "healthy" for state in states)
        else "degraded"
    )


def check_cluster():
    resources = get_system_resources()
    spark = resources["spark"]

    services = [{
        "name": "spark_master",
        "status": (
            "healthy"
            if spark.get("status") == "ALIVE"
            else "unavailable"
        ),
        "latency_ms": None,
    }]

    workers = {
        worker.get("host"): worker
        for worker in spark.get("workers", [])
    }

    for name, host in (
        ("spark_worker_1", "192.168.1.186"),
        ("spark_worker_2", "192.168.1.60"),
    ):
        worker = workers.get(host, {})

        services.append({
            "name": name,
            "status": (
                "healthy"
                if worker.get("state") == "ALIVE"
                else "unavailable"
            ),
            "latency_ms": None,
        })

    services.append({
        "name": "asus_monitor",
        "status": (
            "healthy"
            if resources["remote_host"].get("status")
            == "available"
            else "unavailable"
        ),
        "latency_ms": None,
    })

    return services


def get_system_health():
    global _CACHE, _CACHE_TIME

    with _LOCK:
        if (
            _CACHE is not None
            and time.monotonic() - _CACHE_TIME < _CACHE_TTL
        ):
            return _CACHE

        with ThreadPoolExecutor(max_workers=4) as pool:
            postgres = pool.submit(
                check_service, "postgresql", check_postgres
            )
            minio = pool.submit(
                check_service, "minio", check_minio
            )
            airflow = pool.submit(
                check_service, "airflow", check_airflow
            )
            cluster = pool.submit(check_cluster)

            services = [
                {
                    "name": "fastapi",
                    "status": "healthy",
                    "latency_ms": None,
                },
                postgres.result(),
                minio.result(),
                airflow.result(),
                *cluster.result(),
            ]

        healthy = sum(
            item["status"] == "healthy"
            for item in services
        )

        _CACHE = {
            "collected_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "status": (
                "healthy"
                if healthy == len(services)
                else "degraded"
            ),
            "healthy_services": healthy,
            "total_services": len(services),
            "services": services,
        }

        _CACHE_TIME = time.monotonic()
        return _CACHE
