import os
import socket
from concurrent.futures import ThreadPoolExecutor
import time
from datetime import datetime, timezone
from threading import Lock

import httpx
import psutil


_CACHE = None
_CACHE_TIME = 0.0
_CACHE_TTL = 10
_LOCK = Lock()

SPARK_MASTER_URL = "http://192.168.1.186:8080/json/"


def read_host_resources():
    memory = psutil.virtual_memory()

    disks = []

    for path in ("/", "/data"):
        if not os.path.ismount(path):
            continue

        disk = psutil.disk_usage(path)

        disks.append({
            "path": path,
            "total_bytes": disk.total,
            "used_bytes": disk.used,
            "usage_percent": disk.percent,
        })

    return {
        "hostname": socket.gethostname(),
        "cpu_cores": psutil.cpu_count(),
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "memory_total_bytes": memory.total,
        "memory_available_bytes": memory.available,
        "memory_percent": memory.percent,
        "disks": disks,
    }


def read_spark_resources():
    try:
        response = httpx.get(
            SPARK_MASTER_URL,
            timeout=3.0,
        )

        response.raise_for_status()
        data = response.json()

        return {
            "status": data["status"],
            "alive_workers": data["aliveworkers"],
            "cores_total": data["cores"],
            "cores_used": data["coresused"],
            "memory_total_mib": data["memory"],
            "memory_used_mib": data["memoryused"],
            "workers": [
                {
                    "host": worker.get("host"),
                    "state": worker.get("state"),
                    "cores_total": worker.get("cores"),
                    "cores_used": worker.get("coresused"),
                    "memory_total_mib": worker.get("memory"),
                    "memory_used_mib": worker.get("memoryused"),
                }
                for worker in data.get("workers", [])
            ],
        }

    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {"status": "unavailable"}



def read_remote_resources():
    try:
        response = httpx.get(
            "http://192.168.1.60:9105/resources",
            timeout=3.0,
            trust_env=False,
        )
        response.raise_for_status()
        data = response.json()

        if not isinstance(data, dict):
            raise ValueError("Invalid monitoring response")

        if data.get("hostname") != "asus":
            raise ValueError("Unexpected monitoring host")

        required = {
            "cpu_cores",
            "cpu_percent",
            "memory_total_bytes",
            "memory_available_bytes",
            "memory_percent",
            "disks",
            "collected_at",
        }

        if not required.issubset(data):
            raise ValueError("Incomplete monitoring response")

        return {
            **data,
            "status": "available",
        }

    except (httpx.HTTPError, ValueError, TypeError):
        return {
            "hostname": "asus",
            "status": "unavailable",
        }


def get_system_resources():
    global _CACHE, _CACHE_TIME

    with _LOCK:
        if (
            _CACHE is not None
            and time.monotonic() - _CACHE_TIME < _CACHE_TTL
        ):
            return _CACHE

        with ThreadPoolExecutor(max_workers=3) as pool:
            host = pool.submit(read_host_resources)
            remote = pool.submit(read_remote_resources)
            spark = pool.submit(read_spark_resources)

            _CACHE = {
                "collected_at": datetime.now(timezone.utc).isoformat(),
                "host": host.result(),
                "remote_host": remote.result(),
                "spark": spark.result(),
            }

        _CACHE_TIME = time.monotonic()

        return _CACHE
