import json
import re

from api.services.airflow_client import (
    AirflowClient,
    validate_identifier,
)

DAG_ID = "medharmoniq_harmonization_pipeline"
TASK_ID = "harmonize_validate_publish"
PREFIX = "HARMONIZATION_RESULT_JSON="

ID_PATTERN = re.compile(r"[a-f0-9]{32}")
SOURCE_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


class HarmonizationResultError(RuntimeError):
    pass


def parse_result(value: str, conf: dict) -> dict:
    if not isinstance(value, str) or not value.startswith(PREFIX):
        raise HarmonizationResultError("Invalid result format")

    try:
        result = json.loads(value[len(PREFIX):])
        manifest = result["manifest"]

        source = manifest["source"]
        batch_id = manifest["batch_id"]
        approval_id = manifest["approval_id"]
        attempt_id = manifest["attempt_id"]
        partial = manifest["partial"]

        if not SOURCE_PATTERN.fullmatch(source):
            raise ValueError

        for identifier in (batch_id, approval_id, attempt_id):
            if not ID_PATTERN.fullmatch(identifier):
                raise ValueError

        if type(partial) is not bool:
            raise ValueError

        if manifest["status"] != "PUBLISHED":
            raise ValueError

    except (KeyError, TypeError, ValueError):
        raise HarmonizationResultError(
            "Invalid publication metadata"
        ) from None

    for key in ("source", "batch_id", "approval_id"):
        if manifest[key] != conf.get(key):
            raise HarmonizationResultError(
                "Publication identity mismatch"
            )

    if conf.get("attempt_id") not in (None, "", attempt_id):
        raise HarmonizationResultError("Attempt identity mismatch")

    if partial and conf.get("allow_partial") is not True:
        raise HarmonizationResultError(
            "Partial publication not authorized"
        )

    return {
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
        "attempt_id": attempt_id,
        "status": "PUBLISHED",
        "partial": partial,
    }


def get_harmonization_result(
    client: AirflowClient,
    run_id: str,
) -> dict:
    run_id = validate_identifier(run_id)

    run = client.get_dag_run(DAG_ID, run_id)

    if (
        run.get("dag_id") != DAG_ID
        or run.get("dag_run_id") != run_id
        or run.get("state") != "success"
        or not isinstance(run.get("conf"), dict)
    ):
        raise HarmonizationResultError(
            "Successful execution required"
        )

    entry = client.get_authenticated(
        f"/api/v2/dags/{DAG_ID}/dagRuns/{run_id}"
        f"/taskInstances/{TASK_ID}/xcomEntries/return_value"
    )

    if (
        entry.get("dag_id") != DAG_ID
        or entry.get("run_id") != run_id
        or entry.get("task_id") != TASK_ID
        or entry.get("key") != "return_value"
    ):
        raise HarmonizationResultError("XCom identity mismatch")

    return {
        "run_id": run_id,
        **parse_result(entry.get("value"), run["conf"]),
    }
