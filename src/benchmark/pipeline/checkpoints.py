"""Durable benchmark progress; completed stages must not stand in for an OOM peak."""
from datetime import datetime, timezone
import json
from pathlib import Path
import time


def read_progress(path):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_progress(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def checkpointed_call(path, stage, function, *args, **kwargs):
    progress = read_progress(path)
    row = {"status": "RUNNING", "started_at_utc": datetime.now(timezone.utc).isoformat()}
    progress[stage] = row
    write_progress(path, progress)
    start = time.perf_counter()
    try:
        result = function(*args, **kwargs)
    except BaseException as exc:
        row.update(status="FAILED", error_type=type(exc).__name__)
        raise
    else:
        row["status"] = "COMPLETED"
        return result
    finally:
        # SIGKILL/OOM cannot execute this block. The durable RUNNING record then
        # identifies the interrupted stage; earlier COMPLETED entries survive.
        row.update(wall_s=time.perf_counter()-start, finished_at_utc=datetime.now(timezone.utc).isoformat())
        write_progress(path, progress)


def memory_summary(stages, outcome, sample_path, n, error=None):
    recorded = [float(s["worker_rss_peak_sampled_mb"]) for s in stages if s["stage"] != "source_generation"
                and not s["stage"].startswith(("verify_", "oracle_"))]
    complete = outcome not in ("CRASHED", "FAILED")
    result = {"worker_rss_measurement_complete": complete,
              "worker_recorded_stages_peak_rss_mib": max(recorded) if recorded else None,
              "worker_processing_peak_rss_mib": max(recorded) if recorded and complete else None}
    container = []
    if Path(sample_path).exists():
        for line in Path(sample_path).read_text(encoding="utf-8-sig").splitlines():
            try:
                sample = json.loads(line)
            except json.JSONDecodeError:
                continue  # A live writer may not have finished the last line yet.
            if sample.get("n") == n and sample.get("stats", {}).get("Name", "").startswith("hf-pipeline-worker-"):
                container.append(sample["memory_bytes"])
    if error and error.get("worker_container_peak_sampled_bytes") is not None:
        container.append(error["worker_container_peak_sampled_bytes"])
    result["worker_container_peak_sampled_mib"] = max(container) / (1024**2) if container else None
    return result


def completed_dq_metrics(progress):
    completed = {k: v["wall_s"] for k, v in progress.items() if v.get("status") == "COMPLETED"}
    metrics = {}
    if "sql_rules" in completed:
        metrics["sql_rules_s"] = completed["sql_rules"]
    if "anomaly_models" in completed:
        metrics["anomaly_models_s"] = completed["anomaly_models"]
    if "feature_preparation" in completed and "anomaly_models" in completed:
        metrics["anomaly_with_preparation_s"] = completed["feature_preparation"] + completed["anomaly_models"]
    return metrics
