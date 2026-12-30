import base64
import binascii
import json
from dataclasses import dataclass

from pydantic import ValidationError

from api.schemas import IngestionRequest

from api.services.airflow_client import (
    get_airflow_client,
    validate_identifier,
)

from api.services.airflow_errors import (
    AirflowResponseError,
)

from api.services.ingestion_service import (
    DAG_ID,
    BRONZE_DAG_ID,
    MAPPING_DAG_ID,
    SUPPORTED_DAGS,
    resolve_identity,
)


TASK_ORDER = (
    "prepare_landing",
    "bronze_ingestion",
    "propose_mapping",
)

REQUIRED_TASKS = {
    "all": frozenset(TASK_ORDER),
    "bronze": frozenset({
        "prepare_landing",
        "bronze_ingestion",
    }),
    "mapping": frozenset({
        "propose_mapping",
    }),
}

CONF_FIELDS = frozenset({
    "uploaded",
    "phase",
    "mode",
    "source",
    "batch_id",
    "preset",
    "n",
    "seed",
})


class UnsupportedPipelineError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PipelineSnapshot:
    dag_id: str
    run_id: str

    request: IngestionRequest

    source: str
    batch_id: str
    proposal_id: str | None

    run: dict
    tasks: dict[str, dict]


def validate_pipeline(
    dag_id: str,
    run_id: str,
) -> None:
    if dag_id not in SUPPORTED_DAGS:
        raise UnsupportedPipelineError(
            "Unsupported pipeline"
        )

    validate_identifier(run_id)


def restore_request(conf: dict) -> IngestionRequest:
    if not isinstance(conf, dict):
        raise AirflowResponseError(
            "Invalid pipeline configuration"
        )

    # Only extract fields understood by this API.
    data = {
        key: value
        for key, value in conf.items()
        if key in CONF_FIELDS
    }

    data.setdefault("uploaded", False)
    data.setdefault("phase", "all")
    data.setdefault("mode", "heuristic")

    # Mapping-only always uses an existing batch.
    if data["phase"] == "mapping":
        data["uploaded"] = True

    # Match the current DAG's handling of parameters.
    if data["uploaded"] is True:
        for key in ("preset", "n", "seed"):
            data.pop(key, None)

    elif data["uploaded"] is False:
        data.pop("source", None)
        data.pop("batch_id", None)

    try:
        if not data["uploaded"] and "rates64" in conf:
            data["rates"] = json.loads(
                base64.b64decode(
                    conf["rates64"],
                    validate=True,
                )
            )

        return IngestionRequest.model_validate(data)

    except (ValidationError, ValueError, TypeError, binascii.Error):
        raise AirflowResponseError(
            "Unsupported pipeline configuration"
        ) from None


def fetch_task_instances(
    client,
    dag_id: str,
    run_id: str,
) -> dict[str, dict]:
    result = client.get_authenticated(
        f"/api/v2/dags/{dag_id}/dagRuns/"
        f"{run_id}/taskInstances",
        params={"limit": 100},
    )

    items = result.get("task_instances")
    total = result.get("total_entries")

    if not isinstance(items, list):
        raise AirflowResponseError(
            "Invalid task instance response"
        )

    if (
        type(total) is not int
        or total != len(items)
        or result.get("next_cursor")
    ):
        raise AirflowResponseError(
            "Incomplete task instance response"
        )

    allowed = set(TASK_ORDER)
    if dag_id == DAG_ID:
        allowed.add("run_ingestion")
    if len(items) > len(allowed):
        raise AirflowResponseError(
            "Unexpected pipeline task count"
        )

    tasks = {}

    for task in items:
        if not isinstance(task, dict):
            raise AirflowResponseError(
                "Invalid task instance"
            )

        task_id = task.get("task_id")

        if (
            not isinstance(task_id, str)
            or task_id not in allowed
            or task_id in tasks
        ):
            raise AirflowResponseError(
                "Unexpected or duplicate task"
            )

        if (
            task.get("dag_id") != dag_id
            or task.get("dag_run_id") != run_id
            or task.get("map_index") != -1
        ):
            raise AirflowResponseError(
                "Task identity mismatch"
            )

        tasks[task_id] = task

    if "run_ingestion" in tasks and len(tasks) > 1:
        if tasks["run_ingestion"].get("state") == "removed":
            del tasks["run_ingestion"]
        elif all(
            task.get("state") == "removed"
            for key, task in tasks.items()
            if key != "run_ingestion"
        ):
            tasks = {"run_ingestion": tasks["run_ingestion"]}
        else:
            raise AirflowResponseError("Ambiguous task topology")

    return tasks


def fetch_pipeline_snapshot(
    dag_id: str,
    run_id: str,
) -> PipelineSnapshot:
    validate_pipeline(dag_id, run_id)

    client = get_airflow_client()

    run = client.get_dag_run(
        dag_id,
        run_id,
    )

    if (
        run.get("dag_id") != dag_id
        or run.get("dag_run_id") != run_id
    ):
        raise AirflowResponseError(
            "Pipeline identity mismatch"
        )

    request = restore_request(
        run.get("conf")
    )

    expected_phase = {
        BRONZE_DAG_ID: "bronze",
        MAPPING_DAG_ID: "mapping",
    }.get(dag_id)

    if expected_phase and request.phase != expected_phase:
        raise AirflowResponseError("Pipeline phase mismatch")

    identity = resolve_identity(
        request,
        run_id,
    )

    tasks = fetch_task_instances(
        client,
        dag_id,
        run_id,
    )

    return PipelineSnapshot(
        dag_id=dag_id,
        run_id=run_id,
        request=request,
        source=identity["source"],
        batch_id=identity["batch_id"],
        proposal_id=identity["proposal_id"],
        run=run,
        tasks=tasks,
    )
