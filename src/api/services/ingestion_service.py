import hashlib
import os
from threading import Lock
from api.services.airflow_errors import (
    AirflowNotFoundError, AirflowConflictError,
)

from api.schemas import (
    IngestionRequest,
    IngestionResponse,
)

from api.services.airflow_client import (
    get_airflow_client,
    validate_identifier,
)

from api.services.idempotency import (
    build_ingestion_run_id,
)

from lakehouse import landing, bronze


DAG_ID = "medharmoniq_ingestion_pipeline"
BRONZE_DAG_ID = "medharmoniq_bronze_pipeline"
MAPPING_DAG_ID = "medharmoniq_mapping_pipeline"

# Bronze belongs to B1; mapping belongs to B2.
PIPELINE_BY_PHASE = {
    "bronze": DAG_ID,
    "mapping": MAPPING_DAG_ID,
}

_ROUTE_LOCK = Lock()

# Preserve historical pipeline status compatibility.
SUPPORTED_DAGS = frozenset({
    DAG_ID,
    BRONZE_DAG_ID,
    MAPPING_DAG_ID,
})



class IngestionBatchNotFoundError(RuntimeError):
    pass


class IngestionPhaseError(RuntimeError):
    pass


class IngestionPolicyError(RuntimeError):
    pass


def digest_id(value: str) -> str:
    return hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()[:32]


def resolve_identity(
    request: IngestionRequest,
    run_id: str,
) -> dict:
    validate_identifier(run_id)

    conf = request.to_airflow_conf()

    if request.uploaded:
        source = conf["source"]
        batch_id = conf["batch_id"]

    else:
        source = conf["preset"]
        batch_id = digest_id(
            f"ingestion:{run_id}"
        )

    proposal_id = None

    if request.phase != "bronze":
        proposal_id = digest_id(
            f"{DAG_ID}:{run_id}:{source}:{batch_id}"
        )

    return {
        "source": source,
        "batch_id": batch_id,
        "proposal_id": proposal_id,
    }


def validate_ai_policy(
    request: IngestionRequest,
) -> None:
    if request.phase == "bronze":
        return

    if request.mode == "heuristic":
        return

    if os.getenv(
        "MEDHARMONIQ_ALLOW_REMOTE_AI", "0"
    ) != "1":
        raise IngestionPolicyError(
            "Non-heuristic mapping is disabled "
            "by server policy"
        )


def validate_batch(
    request: IngestionRequest,
) -> None:
    if not request.uploaded:
        return

    s3 = landing.get_s3_client()

    try:
        source = request.source
        batch_id = request.batch_id

        if request.phase == "mapping":
            if not bronze.batch_ready(
                s3, source, batch_id
            ):
                raise IngestionBatchNotFoundError(
                    "Ready Bronze batch not found"
                )

            bronze.read_manifest(
                s3, source, batch_id
            )

        else:
            if not landing.batch_ready(
                s3, source, batch_id
            ):
                raise IngestionBatchNotFoundError(
                    "Ready Landing batch not found"
                )

            landing.read_manifest(
                s3, source, batch_id
            )

    finally:
        s3.close()


def trigger_ingestion(
    request: IngestionRequest,
    run_id: str,
) -> IngestionResponse:
    if request.phase == "all":
        raise IngestionPhaseError(
            "Submit Bronze and Mapping separately"
        )

    identity = resolve_identity(request, run_id)

    validate_ai_policy(request)
    validate_batch(request)

    dag_id = PIPELINE_BY_PHASE[request.phase]
    client = get_airflow_client()

    conf = request.to_airflow_conf()
    other_dag = (
        DAG_ID if request.phase == "mapping"
        else MAPPING_DAG_ID
    )

    with _ROUTE_LOCK:
        try:
            previous = client.get_dag_run(other_dag, run_id)
        except AirflowNotFoundError:
            result = client.trigger_dag(dag_id, run_id, conf)
        else:
            if (
                previous.get("dag_id") != other_dag
                or previous.get("dag_run_id") != run_id
                or previous.get("conf") != conf
            ):
                raise AirflowConflictError(
                    "Idempotency-Key already used"
                )

            dag_id = other_dag
            result = {"run": previous, "reused": True}

    run = result["run"]

    return IngestionResponse(
        dag_id=dag_id,
        run_id=run_id,
        source=identity["source"],
        batch_id=identity["batch_id"],
        proposal_id=identity["proposal_id"],
        phase=request.phase,
        mode=request.mode,
        state=run["state"],
        reused=result["reused"],
        status_url=(
            f"/api/v1/pipelines/{dag_id}/{run_id}"
        ),
    )


def submit_ingestion(
    request: IngestionRequest,
    idempotency_key: str,
) -> IngestionResponse:
    run_id = build_ingestion_run_id(
        idempotency_key
    )

    return trigger_ingestion(
        request,
        run_id,
    )
